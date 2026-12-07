"""Стоимость сохранения настроек общежития — один снимок и батч справочников (#310).

Прогон идёт только на стенде: `pytest -q -m dbtest tests/test_dormitory_settings_perf.py -s`
внутри контейнера `api`, где `DATABASE_URL` указывает на живой PostgreSQL. В
юнит-прогоне теста нет: на SQLite времена ничего не показывают, а слушатель
`before_cursor_execute` считал бы запросы той же формы, но стенд здесь не нужен.

Форма замера — «тяжёлая» настройка: 6 пользовательских вкладок по 16 столбцов и
все стандартные таблицы. Раньше `write_settings` строил полный снимок трижды, а
`column_dependencies` на каждый столбец ходил в базу ~10 раз. Критерий #310:
сохранение укладывается в 100 SQL и 1 с, а ответ и `revision` не меняются.

Счётчик — слушатель `before_cursor_execute` на движке: он видит всё, что уходит
в базу, независимо от `sql_diagnostics` и промежуточных коммитов.
"""

from __future__ import annotations

import time
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, event, select
from sqlalchemy.orm import Session

from app import db as db_module
from app.api.dormitory_settings import SaveSettings, settings_snapshot, write_settings
from app.models.custom_tab import CustomTab
from app.models.dormitory import Dormitory
from app.models.organization import Organization, OrganizationMember
from app.models.report import ReportRow
from app.models.table_column import TableColumn
from app.models.user import User

TABS = 6
COLUMNS_PER_TAB = 16
# Предел из постановки: было 1087 SQL, должно стать не больше 100.
SQL_LIMIT = 100
READ_SQL_LIMIT = 60
DURATION_LIMIT_MS = 1000


class SqlCounter:
    """Считать SQL на движке, не полагаясь на `sql_diagnostics` запроса."""

    def __init__(self) -> None:
        self.count = 0

    def __call__(self, _conn: Any, _cursor: Any, _statement: str, *_args: Any) -> None:
        self.count += 1


def _settings_payload(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Тело `PUT /settings` по снимку: все таблицы и вкладки без изменений."""
    tables = [
        {
            "key": key,
            "columns": [
                {
                    "id": column["id"],
                    "name": column["name"],
                    "kind": column["kind"],
                    "options": column["options"],
                    "archived": column["archived"],
                    "fill": column["fill"],
                }
                for column in columns
            ],
        }
        for key, columns in snapshot["tables"].items()
    ]
    tabs = [
        {
            "key": tab["table_key"],
            "name": tab["name"],
            "parent_key": (
                f"custom_{tab['parent_id']}" if tab["parent_id"] else tab["parent_section"]
            ),
            "is_active": tab["is_active"],
            "options": tab["options"],
            "date_column_name": None,
        }
        for tab in snapshot["tabs"]
    ]
    return {"revision": snapshot["revision"], "tables": tables, "tabs": tabs}


def _build_stand(db: Session) -> tuple[int, int, int]:
    """Организация, пользователь и общежитие с 6 вкладками по 16 столбцов."""
    marker = uuid4().hex[:8]
    organization = Organization(name=f"Настройки нагрузка {marker}")
    db.add(organization)
    db.flush()
    user = User(
        email=f"settings-perf-{marker}@example.com",
        full_name="Настройки Нагрузка",
        password_hash="x",
    )
    db.add(user)
    db.flush()
    db.add(OrganizationMember(organization_id=organization.id, user_id=user.id, role="owner"))
    user.active_organization_id = organization.id
    dormitory = Dormitory(
        organization_id=organization.id,
        created_by_id=user.id,
        name=f"Общежитие настроек {marker}",
        client_name="Нагрузка",
    )
    db.add(dormitory)
    db.flush()
    for index in range(TABS):
        section = "movement" if index < TABS // 2 else None
        tab = CustomTab(
            dormitory_id=dormitory.id,
            name=f"Вкладка {index + 1}",
            parent_section=section,
            table_created=True,
            options={},
        )
        db.add(tab)
        db.flush()
        for position in range(COLUMNS_PER_TAB):
            db.add(
                TableColumn(
                    dormitory_id=dormitory.id,
                    table_key=tab.table_key,
                    name=f"Поле {position + 1}",
                    kind="text",
                    position=position,
                    options=[],
                    archived=False,
                )
            )
        db.flush()
    db.commit()
    return user.id, organization.id, dormitory.id


def _clean_stand(db: Session, user_id: int, organization_id: int) -> None:
    dormitory_ids = select(Dormitory.id).where(Dormitory.organization_id == organization_id)
    db.execute(delete(TableColumn).where(TableColumn.dormitory_id.in_(dormitory_ids)))
    db.execute(delete(ReportRow).where(ReportRow.dormitory_id.in_(dormitory_ids)))
    db.execute(delete(CustomTab).where(CustomTab.dormitory_id.in_(dormitory_ids)))
    db.execute(delete(Dormitory).where(Dormitory.organization_id == organization_id))
    db.execute(
        delete(OrganizationMember).where(OrganizationMember.organization_id == organization_id)
    )
    db.execute(delete(User).where(User.id == user_id))
    db.execute(delete(Organization).where(Organization.id == organization_id))
    db.commit()


def _measure(db: Session, user_id: int, organization_id: int, dormitory_id: int) -> dict[str, Any]:
    dormitory = db.get(Dormitory, dormitory_id)
    user = db.get(User, user_id)
    assert dormitory is not None and user is not None

    before = settings_snapshot(db, dormitory_id)
    payload = SaveSettings.model_validate(_settings_payload(before))
    db.commit()

    counter = SqlCounter()
    event.listen(db_module.engine, "before_cursor_execute", counter)
    started = time.perf_counter()
    try:
        after = write_settings(dormitory_id, payload, user, db, dormitory)
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        event.remove(db_module.engine, "before_cursor_execute", counter)

    assert after == before, "ответ сохранения отличается от снимка до записи"
    assert after["revision"] == before["revision"], "revision изменился при сохранении без правок"

    read_counter = SqlCounter()
    event.listen(db_module.engine, "before_cursor_execute", read_counter)
    try:
        read = settings_snapshot(db, dormitory_id, lock=False)
    finally:
        event.remove(db_module.engine, "before_cursor_execute", read_counter)
    assert read == before, "ответ GET отличается от снимка до записи"
    return {
        "sql": counter.count,
        "duration_ms": elapsed_ms,
        "read_sql": read_counter.count,
        "revision": after["revision"],
    }


@pytest.mark.dbtest
def test_settings_save_counts_sql_and_keeps_response() -> None:
    with db_module.SessionLocal() as db:
        user_id, organization_id, dormitory_id = _build_stand(db)
    try:
        with db_module.SessionLocal() as db:
            measured = _measure(db, user_id, organization_id, dormitory_id)
        print(
            f"\n  настройки: PUT SQL {measured['sql']} | GET SQL {measured['read_sql']} | "
            f"duration {measured['duration_ms']:.0f} мс | revision {measured['revision'][:12]}…"
        )
        assert measured["sql"] <= SQL_LIMIT, f"SQL: {measured['sql']}, предел: {SQL_LIMIT}"
        assert measured["read_sql"] <= READ_SQL_LIMIT, (
            f"GET SQL: {measured['read_sql']}, предел: {READ_SQL_LIMIT}"
        )
        assert measured["duration_ms"] < DURATION_LIMIT_MS, (
            f"duration: {measured['duration_ms']:.0f} мс, предел: {DURATION_LIMIT_MS}"
        )
    finally:
        with db_module.SessionLocal() as db:
            _clean_stand(db, user_id, organization_id)
