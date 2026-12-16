"""Чтение настроек не берёт блокировку организации, запись — берёт (#293).

`builder_dependencies` раньше всегда выполнял `SELECT organizations ... FOR UPDATE`.
На GET это превращало чтение в точку сериализации: ручка ждала запись, а запись —
её. Здесь проверяется разделение: `lock=False` на чтении, `lock=True` по умолчанию
на записи.

Слушатель `before_execute` смотрит на `Select._for_update_arg`, а не на текст SQL:
диалект SQLite выбрасывает `FOR UPDATE` из запроса, поэтому по `before_cursor_execute`
на юнит-прогоне отличить блокировку от обычного чтения нельзя.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, event, select, text
from sqlalchemy.orm import Session

from tests.conftest import sign_in
from tests.test_reports import create_dormitory

ORGANIZATIONS = "organizations"


@contextmanager
def organization_locks(engine: Engine) -> Iterator[list[str]]:
    """Собирать `FOR UPDATE`-выборки по `organizations` за время блока."""
    found: list[str] = []

    def before_execute(
        _connection: Any,
        clauseelement: Any,
        _multiparams: Any,
        _params: Any,
        _execution_options: Any,
    ) -> None:
        if getattr(clauseelement, "_for_update_arg", None) is None:
            return
        for source in clauseelement.get_final_froms():
            if getattr(source, "name", None) == ORGANIZATIONS:
                found.append(ORGANIZATIONS)

    event.listen(engine, "before_execute", before_execute)
    try:
        yield found
    finally:
        event.remove(engine, "before_execute", before_execute)


def residents_with_number_column(client: TestClient, db_session: Session) -> tuple[int, str, int]:
    """Общежитие и пользовательский числовой столбец в таблице проживающих.

    Стандартные столбцы пропускают проверку зависимостей (`builtin_key`), поэтому
    именно пользовательский числовой столбец раньше тянул `FOR UPDATE` в
    `GET /bindings` и `GET .../columns`.
    """
    sign_in(client, db_session)
    dormitory_id = create_dormitory(client)
    base = f"/api/dormitories/{dormitory_id}/tables/residents"
    created = client.post(f"{base}/columns", json={"name": "Количество", "kind": "number"})
    assert created.status_code == 201, created.text
    return dormitory_id, base, created.json()["id"]


def test_get_binding_does_not_lock_organization(client: TestClient, db_session: Session) -> None:
    dormitory_id, _base, _column_id = residents_with_number_column(client, db_session)
    engine = db_session.get_bind()
    assert isinstance(engine, Engine)

    with organization_locks(engine) as found:
        response = client.get(f"/api/personnel/bindings/{dormitory_id}/residents")

    assert response.status_code == 200, response.text
    assert found == []


def test_get_columns_does_not_lock_organization(client: TestClient, db_session: Session) -> None:
    _dormitory_id, base, _column_id = residents_with_number_column(client, db_session)
    engine = db_session.get_bind()
    assert isinstance(engine, Engine)

    with organization_locks(engine) as found:
        response = client.get(f"{base}/columns")

    assert response.status_code == 200, response.text
    assert found == []


def test_get_settings_does_not_lock_organization(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    dormitory_id = create_dormitory(client)
    engine = db_session.get_bind()
    assert isinstance(engine, Engine)

    with organization_locks(engine) as found:
        response = client.get(f"/api/dormitories/{dormitory_id}/settings")

    assert response.status_code == 200, response.text
    assert found == []


def test_column_type_change_on_write_still_locks_organization(
    client: TestClient, db_session: Session
) -> None:
    """Запись, меняющая тип столбца, по-прежнему закрывает гонку блокировкой."""
    _dormitory_id, base, column_id = residents_with_number_column(client, db_session)
    engine = db_session.get_bind()
    assert isinstance(engine, Engine)

    with organization_locks(engine) as found:
        response = client.patch(
            f"{base}/columns/{column_id}",
            json={"name": "Количество", "kind": "text"},
        )

    assert response.status_code == 200, response.text
    assert found == [ORGANIZATIONS]


def test_write_settings_still_locks_organization(client: TestClient, db_session: Session) -> None:
    """Запись настроек держит `organizations FOR UPDATE`: проверка удаления идёт под блокировкой.

    Иначе параллельное сохранение конструктора успело бы сослаться на удаляемую вкладку/раздел.
    """
    sign_in(client, db_session)
    dormitory_id = create_dormitory(client)
    revision = client.get(f"/api/dormitories/{dormitory_id}/settings").json()["revision"]
    engine = db_session.get_bind()
    assert isinstance(engine, Engine)

    with organization_locks(engine) as found:
        response = client.put(
            f"/api/dormitories/{dormitory_id}/settings",
            json={"revision": revision, "standard_add_row": {"residents": True}},
        )

    assert response.status_code == 200, response.text
    assert found, "запись настроек не взяла organizations FOR UPDATE"
    assert set(found) == {ORGANIZATIONS}


@pytest.mark.dbtest
def test_get_settings_reads_while_organization_is_locked() -> None:
    """Чтение настроек не ждёт, пока другая сессия держит блокировку организации.

    На SQLite `FOR UPDATE` — no-op, поэтому конкурентность проверяется на живой
    PostgreSQL (`pytest -m dbtest`). Если чтение снова начнёт брать блокировку,
    оно упрётся в чужую транзакцию и `lock_timeout` оборвёт его ошибкой.
    """
    import time

    from app import db as db_module
    from app.api.dormitory_settings import settings_snapshot
    from app.models.dormitory import Dormitory
    from app.models.organization import Organization

    marker = uuid4().hex[:8]
    with db_module.SessionLocal() as setup:
        organization = Organization(name=f"read-lock-{marker}")
        setup.add(organization)
        setup.flush()
        dormitory = Dormitory(
            organization_id=organization.id,
            name=f"Чтение без блокировки {marker}",
            client_name="Тест",
        )
        setup.add(dormitory)
        setup.commit()
        organization_id, dormitory_id = organization.id, dormitory.id

    holder = db_module.SessionLocal()
    try:
        # Держим строку организации, как это делает сохранение конструктора.
        holder.execute(
            select(Organization).where(Organization.id == organization_id).with_for_update()
        )
        reader = db_module.SessionLocal()
        try:
            reader.execute(text("SET lock_timeout = '500ms'"))
            started = time.perf_counter()
            settings_snapshot(reader, dormitory_id, lock=False)
            elapsed = time.perf_counter() - started
        finally:
            reader.rollback()
            reader.close()
    finally:
        holder.rollback()
        holder.close()

    assert elapsed < 5
    with db_module.SessionLocal() as cleanup:
        cleanup.execute(delete(Dormitory).where(Dormitory.id == dormitory_id))
        cleanup.execute(delete(Organization).where(Organization.id == organization_id))
        cleanup.commit()
