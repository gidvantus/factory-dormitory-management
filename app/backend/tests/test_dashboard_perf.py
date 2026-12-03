"""Стоимость `GET /api/dashboard` на объёме прода — с разбивкой по этапам (#281).

Прогон идёт только на стенде: `python -m pytest -q -m dbtest -s` внутри контейнера
`api`, где `DATABASE_URL` указывает на живой PostgreSQL. В юнит-прогоне теста нет
(`addopts` в `pyproject.toml` снимает метку `dbtest`): на SQLite времена не
показывают ничего, а объём в сотни тысяч ячеек только замедлил бы прогон.

Объём по умолчанию повторяет форму прода на 03.12.2026: 9 действующих
общежитий, по 39 строк отчёта (каждая третья — формула) и 365 дней, 3 блока.
Тест печатает разбивку по этапам и SQL-время, поэтому запускается с `-s`.
Утверждения касаются состава ответа и наличия подэтапов, а не миллисекунд: время
в CI плавает.

Строки, которые тест заводит, он же и уносит: стенд — настоящая база. Объём
задаётся переменными окружения `PERF_DORMITORIES`, `PERF_ROWS`, `PERF_DAYS`,
чтобы прогон можно было повторить на меньшем объёме.
"""

import os
import time
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from app import db as db_module
from app import sql_diagnostics
from app.api.dashboard import read_dashboard
from app.models.dashboard_block import DashboardBlock, DashboardLayout
from app.models.dormitory import Dormitory
from app.models.organization import Organization, OrganizationMember
from app.models.report import ReportCell, ReportRow
from app.models.user import User

DORMITORIES = int(os.environ.get("PERF_DORMITORIES", "9"))
ROWS = int(os.environ.get("PERF_ROWS", "39"))
DAYS = int(os.environ.get("PERF_DAYS", "365"))
FROM_DATE = date(2025, 1, 1)
TO_DATE = FROM_DATE + timedelta(days=DAYS - 1)
# Каждая третья строка — формула: на проде 134 формульные строки из 472.
FORMULA_EVERY = 3
CHUNK = 500


def _block_config(sources: list[dict[str, Any]], name: str, display: str) -> dict[str, Any]:
    return {
        "name": name,
        "display": display,
        "source_kind": "report",
        "operation": "sum",
        "period": "range",
        "grouping": "dormitory",
        "all_dormitories": False,
        "sources": sources,
    }


def build_stand(db: Session) -> tuple[int, int, str]:
    """Завести организацию, 9 общежитий с отчётами и 3 блока. Вернуть ключи уборки."""
    marker = uuid4().hex[:8]
    organization = Organization(name=f"Дашборд нагрузка {marker}")
    db.add(organization)
    db.flush()
    user = User(
        email=f"dashboard-perf-{marker}@example.com",
        full_name="Нагрузка Дашборд",
        password_hash="x",
    )
    db.add(user)
    db.flush()
    db.add(
        OrganizationMember(
            organization_id=organization.id,
            user_id=user.id,
            role="owner",
        )
    )
    user.active_organization_id = organization.id
    db.flush()

    source_rows: list[dict[str, Any]] = []
    metric_keys = ("attendance", "residents", "turnover")
    for dormitory_index in range(DORMITORIES):
        dormitory = Dormitory(
            organization_id=organization.id,
            created_by_id=user.id,
            name=f"Общежитие {dormitory_index + 1}",
            client_name="Нагрузка",
        )
        db.add(dormitory)
        db.flush()
        rows: list[ReportRow] = []
        for position in range(1, ROWS + 1):
            formula = (
                "=[Показатель 1]+1" if position > 1 and position % FORMULA_EVERY == 0 else None
            )
            row = ReportRow(
                dormitory_id=dormitory.id,
                name=f"Показатель {position}",
                position=position,
                formula=formula,
                metric_key=metric_keys[position - 1] if position <= len(metric_keys) else None,
            )
            db.add(row)
            rows.append(row)
        db.flush()
        source_rows.append({"kind": "report", "dormitory_id": dormitory.id, "row_id": rows[0].id})
        plain_cells = [
            {
                "row_id": row.id,
                "report_date": FROM_DATE + timedelta(days=day_index),
                "value": str((dormitory_index + 1) * 10 + day_index % 7),
            }
            for row in rows
            if not row.formula
            for day_index in range(DAYS)
        ]
        for start in range(0, len(plain_cells), CHUNK):
            db.execute(insert(ReportCell), plain_cells[start : start + CHUNK])

    db.add_all(
        [
            DashboardBlock(
                organization_id=organization.id,
                config=_block_config(source_rows, "Отчёт числом", "number"),
            ),
            DashboardBlock(
                organization_id=organization.id,
                config=_block_config(source_rows, "Отчёт графиком", "chart"),
            ),
            DashboardBlock(
                organization_id=organization.id,
                config=_block_config(source_rows, "Отчёт списком", "list"),
            ),
        ]
    )
    db.commit()
    return user.id, organization.id, marker


def clean_stand(db: Session, user_id: int, organization_id: int) -> None:
    """Убрать ровно то, что завёл тест: по своим ключам, не по всей таблице."""
    dormitory_ids = select(Dormitory.id).where(Dormitory.organization_id == organization_id)
    row_ids = select(ReportRow.id).where(ReportRow.dormitory_id.in_(dormitory_ids))
    db.execute(delete(ReportCell).where(ReportCell.row_id.in_(row_ids)))
    db.execute(delete(ReportRow).where(ReportRow.dormitory_id.in_(dormitory_ids)))
    db.execute(delete(DashboardBlock).where(DashboardBlock.organization_id == organization_id))
    db.execute(delete(DashboardLayout).where(DashboardLayout.organization_id == organization_id))
    db.execute(delete(Dormitory).where(Dormitory.organization_id == organization_id))
    db.execute(
        delete(OrganizationMember).where(OrganizationMember.organization_id == organization_id)
    )
    db.execute(delete(User).where(User.id == user_id))
    db.execute(delete(Organization).where(Organization.id == organization_id))
    db.commit()


def report(title: str, elapsed_ms: float, request_sql: sql_diagnostics.RequestSql) -> None:
    """Печатать разбивку — это и есть результат замера, а не побочный эффект."""
    print(f"\n{title}: {elapsed_ms:.0f} мс")
    print(f"  SQL: {request_sql.total_ms:.0f} мс в {request_sql.count} выполнениях")
    print(f"  доля SQL: {request_sql.total_ms / elapsed_ms:.1%}")
    for name, duration_ms in sql_diagnostics.stages_breakdown(request_sql).items():
        print(f"  этап {name}: {duration_ms:.0f} мс")


@pytest.mark.dbtest
def test_dashboard_cost_is_accounted_for_by_stages() -> None:
    """Дашборд на форме прода укладывает работу в размеченные этапы."""
    with db_module.SessionLocal() as db:
        user_id, organization_id, marker = build_stand(db)
        user = db.scalar(select(User).where(User.email == f"dashboard-perf-{marker}@example.com"))
        membership = db.scalar(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == user_id,
            )
        )
        assert user is not None and membership is not None
        try:
            token = sql_diagnostics.start_request("perf-dashboard")
            started = time.perf_counter()
            try:
                data = read_dashboard(user, membership, db, FROM_DATE, TO_DATE)
            finally:
                elapsed_ms = (time.perf_counter() - started) * 1000
                request_sql = sql_diagnostics.current()
                sql_diagnostics.finish_request(token)
            assert request_sql is not None
            report("dashboard", elapsed_ms, request_sql)

            assert len(data.dormitories) == DORMITORIES
            assert len(data.widgets) == 3
            assert set(request_sql.stages_ms) >= {
                "readiness",
                "reports",
                "layout",
                "widgets",
                "report_load",
                "report_links",
                "report_days",
                "widget_report",
                "widget_series",
            }
            # Подэтапы отчёта/блока вложены в `reports`/`widgets` и считаются
            # дважды, поэтому суммируются только верхние этапы.
            top_level = ("readiness", "reports", "layout", "widgets")
            assert sum(request_sql.stages_ms[name] for name in top_level) <= elapsed_ms
        finally:
            clean_stand(db, user_id, organization_id)
