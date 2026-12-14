"""Стоимость `GET /api/dashboard` — на форме прода и на синтетическом стрессе (#281).

Прогон идёт только на стенде: `python -m pytest -q -m dbtest -s` внутри контейнера
`api`, где `DATABASE_URL` указывает на живой PostgreSQL. В юнит-прогоне теста нет
(`addopts` в `pyproject.toml` снимает метку `dbtest`): на SQLite времена не
показывают ничего, а объём в десятки тысяч ячеек только замедлил бы прогон.

Два замера:

* **форма прода** — 12 общежитий, 472 строки отчёта (134 с формулами), 480 ячеек
  отчёта, 365 дней, 3 блока. Связанные строки отчёта покрывают все части
  `report_links`: подсчёты по таблице, размещение персонала и заезды (#320).
* **синтетический стресс** — 9 общежитий, 39 строк на общежитие (каждая третья —
  формула), ячейка на каждую простую строку и каждый день (~85 тыс. ячеек).
  Это на два порядка больше прода по ячейкам, поэтому подписан отдельно.

Третий замер — размещение на форме прода (#384): 23 общежития, 31 день, у
раскладки «Проживает М»/«Проживает Ж» — связи «срок» (`count_mode="stay"`), а
отчёт просит только `residents_total`. Он печатает «до/после» подэтапов
`places_*` и события дашборда.

Перед каждым прогоном таблицы замера вакуумируются: тест вставляет и удаляет
десятки тысяч строк, и без `VACUUM` мёртвые кортежи искажают время. Время
печатается по каждому прогону и медианой: один прогон на стенде шумит.

Утверждения касаются состава ответа и наличия подэтапов, а не миллисекунд:
время в CI плавает. Строки, которые тест заводит, он же и уносит.
"""

import json
import os
import statistics
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import db as db_module
from app import hostel_stays, read_cache, sql_diagnostics
from app.api.dashboard import read_dashboard
from app.hostel_resident_fields import BUILTIN_FIELDS
from app.hostel_rows import DEFAULT_ROWS, read_place_days
from app.models.arrival_plan import ArrivalPlan
from app.models.dashboard_block import DashboardBlock, DashboardLayout
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel
from app.models.inflow import PersonnelInflow
from app.models.organization import Organization, OrganizationMember
from app.models.personnel import Employee, EmployeeEvent
from app.models.report import ReportCell, ReportRow
from app.models.resident import Resident
from app.models.user import User
from app.schemas.hostel import HostelRow
from app.table_data import ensure_columns

DORMITORIES = int(os.environ.get("PERF_DORMITORIES", "9"))
DAYS = int(os.environ.get("PERF_DAYS", "365"))
RUNS = int(os.environ.get("PERF_RUNS", "5"))
FROM_DATE = date(2025, 1, 1)
TO_DATE = FROM_DATE + timedelta(days=DAYS - 1)
CHUNK = 500
# Проживающие для связанных строк отчёта: 16 связей на общежитие смотрят в
# одну таблицу, а индекс должен строиться по тем же записям.
RESIDENTS_PER_DORMITORY = 120

# Синтетический стресс: 39 строк на общежитие, каждая третья — формула.
STRESS_ROWS = int(os.environ.get("PERF_ROWS", "39"))
STRESS_FORMULA_EVERY = 3

# Форма прода на 08.12.2026: 12 общежитий, 472 строки, 134 из них с формулами,
# 480 ячеек.
PROD_ROWS = (40, 40, 40, 40, 39, 39, 39, 39, 39, 39, 39, 39)
PROD_FORMULAS = (12, 12, 11, 11, 11, 11, 11, 11, 11, 11, 11, 11)
PROD_CELLS = (40,) * 12
# Связанные строки формы прода: 16 на общежитие. Первые — подсчёт по таблице,
# затем размещение (в том числе с фильтром хостела) и заезды, чтобы замер видел
# все четыре части `report_links` (#320).
LINK_ROWS = 16
COUNT_LINKS = 12
PLACE_LINKS = 2
PROD_HOSTELS = 2
PLACE_METRICS = ("residents_m", "residents_total")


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


def _build_stand(
    db: Session,
    *,
    rows_per_dormitory: list[int],
    formulas_per_dormitory: list[int],
    cells_per_dormitory: list[int] | None,
    production_links: bool = False,
) -> tuple[int, int]:
    """Завести организацию, общежития с отчётами и 3 блока.

    `cells_per_dormitory=None` — ячейка на каждую простую строку и каждый день
    (синтетический стресс); иначе — ровно столько ячеек, разложенных по простым
    строкам и дням. `production_links=True` добавляет хостелы и планы заездов и
    раскладывает 16 связей общежития по всем четырём частям `report_links`
    (#320).
    """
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
    for dormitory_index, row_count in enumerate(rows_per_dormitory):
        dormitory = Dormitory(
            organization_id=organization.id,
            created_by_id=user.id,
            name=f"Общежитие {dormitory_index + 1}",
            client_name="Нагрузка",
        )
        db.add(dormitory)
        db.flush()
        formula_count = formulas_per_dormitory[dormitory_index]
        first_formula = row_count - formula_count + 1
        rows: list[ReportRow] = []
        for position in range(1, row_count + 1):
            formula = "=[Показатель 1]+1" if position >= first_formula else None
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
        # Связанные строки отчёта — главная стоимость дашборда (#291): 16 строк
        # на общежитие считаются по одной таблице. Записи заводим сами, чтобы
        # связь не была пустой и проходила через индекс, а не по нулю строк.
        residents_columns = {
            column.builtin_key: column for column in ensure_columns(db, dormitory.id, "residents")
        }
        gender_column = residents_columns["gender"]
        db.add_all(
            [
                Resident(
                    dormitory_id=dormitory.id,
                    gender="М" if resident_index % 2 else "Ж",
                    created_at=datetime.combine(
                        FROM_DATE + timedelta(days=resident_index % DAYS),
                        datetime.min.time().replace(hour=12),
                        tzinfo=UTC,
                    ),
                )
                for resident_index in range(RESIDENTS_PER_DORMITORY)
            ]
        )
        db.flush()
        linked_rows = [row for row in rows if not row.formula and row.metric_key is None]
        linked_rows = linked_rows[:LINK_ROWS]
        if production_links:
            hostels = [
                Hostel(
                    dormitory_id=dormitory.id,
                    name=f"Корпус {hostel_index + 1}",
                    active_from_month=FROM_DATE.replace(day=1),
                    occupancy_since=FROM_DATE,
                    resident_fields_since=FROM_DATE,
                )
                for hostel_index in range(PROD_HOSTELS)
            ]
            db.add_all(hostels)
            db.add_all(
                [
                    ArrivalPlan(
                        dormitory_id=dormitory.id,
                        date=FROM_DATE + timedelta(days=plan_index),
                        count=plan_index + 1,
                        names=[],
                    )
                    for plan_index in range(0, DAYS, 30)
                ]
            )
            db.flush()
            for link_index, row in enumerate(linked_rows):
                if link_index < COUNT_LINKS:
                    row.link = {
                        "table_key": "residents",
                        "column_id": gender_column.id,
                        "operator": "not_empty" if link_index % 3 == 2 else "equals",
                        "value": "М" if link_index % 2 else "Ж",
                    }
                elif link_index < COUNT_LINKS + PLACE_LINKS:
                    place_index = link_index - COUNT_LINKS
                    row.link = {
                        "table_key": "places",
                        "hostel_id": None,
                        "metric": PLACE_METRICS[place_index],
                    }
                else:
                    row.link = {"table_key": "arrival_plan"}
        else:
            for link_index, row in enumerate(linked_rows):
                row.link = {
                    "table_key": "residents",
                    "column_id": gender_column.id,
                    "operator": "not_empty" if link_index % 3 == 2 else "equals",
                    "value": "М" if link_index % 2 else "Ж",
                }
        source_rows.append({"kind": "report", "dormitory_id": dormitory.id, "row_id": rows[0].id})

        plain_rows = [row for row in rows if not row.formula]
        if cells_per_dormitory is None:
            cells = [
                {
                    "row_id": row.id,
                    "report_date": FROM_DATE + timedelta(days=day_index),
                    "value": str((dormitory_index + 1) * 10 + day_index % 7),
                }
                for row in plain_rows
                for day_index in range(DAYS)
            ]
        else:
            cells = [
                {
                    "row_id": plain_rows[cell_index % len(plain_rows)].id,
                    "report_date": FROM_DATE + timedelta(days=(cell_index * 7) % DAYS),
                    "value": str((dormitory_index + 1) * 10 + cell_index % 7),
                }
                for cell_index in range(cells_per_dormitory[dormitory_index])
            ]
        for start in range(0, len(cells), CHUNK):
            db.execute(insert(ReportCell), cells[start : start + CHUNK])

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
    return user.id, organization.id


def build_production_stand(db: Session) -> tuple[int, int]:
    """Форма прода: 472 строки, 134 формулы, 480 ячеек, 12 общежитий, 3 блока."""
    user_id, organization_id = _build_stand(
        db,
        rows_per_dormitory=list(PROD_ROWS),
        formulas_per_dormitory=list(PROD_FORMULAS),
        cells_per_dormitory=list(PROD_CELLS),
        production_links=True,
    )
    # Форма замера должна быть фактом базы, а не константой: фильтр по дате или
    # общежитию не должен незаметно отсечь ячейки и «ускорить» замер.
    dormitory_ids = select(Dormitory.id).where(Dormitory.organization_id == organization_id)
    row_ids = select(ReportRow.id).where(ReportRow.dormitory_id.in_(dormitory_ids))
    rows = db.scalar(
        select(func.count()).select_from(ReportRow).where(ReportRow.dormitory_id.in_(dormitory_ids))
    )
    cells = db.scalar(
        select(func.count()).select_from(ReportCell).where(ReportCell.row_id.in_(row_ids))
    )
    assert (rows, cells) == (sum(PROD_ROWS), sum(PROD_CELLS)), (
        f"форма замера съехала: строк {rows}, ячеек {cells}; "
        f"ожидалось {sum(PROD_ROWS)} и {sum(PROD_CELLS)}"
    )
    return user_id, organization_id


def build_stress_stand(db: Session) -> tuple[int, int]:
    """Синтетический стресс: по 39 строк на общежитие и ячейка на каждый день."""
    formulas = sum(
        1 for position in range(1, STRESS_ROWS + 1) if position % STRESS_FORMULA_EVERY == 0
    )
    return _build_stand(
        db,
        rows_per_dormitory=[STRESS_ROWS] * DORMITORIES,
        formulas_per_dormitory=[formulas] * DORMITORIES,
        cells_per_dormitory=None,
    )


def clean_stand(db: Session, user_id: int, organization_id: int) -> None:
    """Убрать ровно то, что завёл тест: по своим ключам, не по всей таблице."""
    dormitory_ids = select(Dormitory.id).where(Dormitory.organization_id == organization_id)
    row_ids = select(ReportRow.id).where(ReportRow.dormitory_id.in_(dormitory_ids))
    db.execute(delete(ReportCell).where(ReportCell.row_id.in_(row_ids)))
    db.execute(delete(ReportRow).where(ReportRow.dormitory_id.in_(dormitory_ids)))
    db.execute(delete(Resident).where(Resident.dormitory_id.in_(dormitory_ids)))
    db.execute(delete(DashboardBlock).where(DashboardBlock.organization_id == organization_id))
    db.execute(delete(DashboardLayout).where(DashboardLayout.organization_id == organization_id))
    db.execute(delete(Dormitory).where(Dormitory.organization_id == organization_id))
    db.execute(
        delete(OrganizationMember).where(OrganizationMember.organization_id == organization_id)
    )
    db.execute(delete(User).where(User.id == user_id))
    db.execute(delete(Organization).where(Organization.id == organization_id))
    db.commit()


def vacuum_tables(engine: Engine) -> bool:
    """Вакуумировать таблицы замера отдельным autocommit-соединением.

    `VACUUM` нельзя запускать внутри транзакции, а сессия теста её уже открыла.
    Возвращает `False` на не-PostgreSQL, чтобы прогон не падал на SQLite.
    """
    if engine.dialect.name != "postgresql":
        return False
    with engine.connect() as connection:
        connection = connection.execution_options(isolation_level="AUTOCOMMIT")
        connection.execute(text("VACUUM (ANALYZE) report_cells"))
        connection.execute(text("VACUUM (ANALYZE) report_rows"))
    return True


def analyze_tables(engine: Engine, tables: tuple[str, ...]) -> None:
    """Собрать статистику планировщика после массовой вставки.

    Без `ANALYZE` PostgreSQL выбирает план по устаревшей статистике, и замер
    показывает не запрос, а случайный план (#375).
    """
    if engine.dialect.name != "postgresql":
        return
    with engine.connect() as connection:
        connection = connection.execution_options(isolation_level="AUTOCOMMIT")
        for table in tables:
            connection.execute(text(f"ANALYZE {table}"))


def _measure(
    engine: Engine,
    user_id: int,
    organization_id: int,
    *,
    title: str,
    cells: int,
    dormitories: int,
    expect_link_stages: bool,
) -> list[tuple[float, sql_diagnostics.RequestSql]]:
    """Сделать `RUNS` замеров, вакуумируя таблицы перед каждым.

    Первый запрос прогревает ленивые импорты и кэши процесса, поэтому он
    выполняется до счётчика: критерий — тёплый запрос, а холодный выброс
    (`SQL/IO/конкуренция`) в замер не входит и фиксируется отдельно.
    """
    with db_module.SessionLocal() as db:
        user = db.get(User, user_id)
        membership = db.scalar(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == user_id,
            )
        )
        assert user is not None and membership is not None
        read_dashboard(user, membership, db, FROM_DATE, TO_DATE)
    measured: list[tuple[float, sql_diagnostics.RequestSql]] = []
    for index in range(1, RUNS + 1):
        vacuumed = vacuum_tables(engine)
        with db_module.SessionLocal() as db:
            user = db.get(User, user_id)
            membership = db.scalar(
                select(OrganizationMember).where(
                    OrganizationMember.organization_id == organization_id,
                    OrganizationMember.user_id == user_id,
                )
            )
            assert user is not None and membership is not None
            token = sql_diagnostics.start_request("perf-dashboard")
            started = time.perf_counter()
            try:
                data = read_dashboard(user, membership, db, FROM_DATE, TO_DATE)
            finally:
                elapsed_ms = (time.perf_counter() - started) * 1000
                request_sql = sql_diagnostics.current()
                sql_diagnostics.finish_request(token)
            assert request_sql is not None
            measured.append((elapsed_ms, request_sql))
            state = "VACUUM" if vacuumed else "без VACUUM"
            stages = request_sql.stages_ms
            print(
                f"  {title} прогон {index}/{RUNS} | БД: {state} | ячеек: {cells} | "
                f"duration: {elapsed_ms:.0f} мс | reports: "
                f"{stages.get('reports', 0):.0f} мс | "
                f"load: {stages.get('report_load', 0):.0f} мс | "
                f"links: {stages.get('report_links', 0):.0f} мс "
                f"(validate {stages.get('link_validate', 0):.0f}, "
                f"arrivals {stages.get('link_arrivals', 0):.0f}, "
                f"places {stages.get('link_places', 0):.0f}"
                f" [data {stages.get('places_data', 0):.0f}, "
                f"layout {stages.get('places_layout', 0):.0f}, "
                f"values {stages.get('places_values', 0):.0f}, "
                f"formula {stages.get('places_formula', 0):.0f}], "
                f"counts {stages.get('link_counts', 0):.0f}, "
                f"convert {stages.get('link_convert', 0):.0f}) | "
                f"days: {stages.get('report_days', 0):.0f} мс | "
                f"widgets: {stages.get('widgets', 0):.0f} мс | "
                f"SQL: {request_sql.total_ms:.0f} мс / {request_sql.count}"
            )
            # Критерий #320: на форме прода SQL не больше 58 запросов, на
            # синтетическом стрессе — не больше прежних 40 (штатно там 17).
            if os.environ.get("PERF_LEGACY_CODE") != "1":
                sql_limit = 58 if expect_link_stages else 40
                assert request_sql.count <= sql_limit, (
                    f"SQL: {request_sql.count}, предел: {sql_limit}"
                )
            assert len(data.dormitories) == dormitories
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
            if expect_link_stages and os.environ.get("PERF_LEGACY_CODE") != "1":
                # Критерий #320 — про событие, а не про сырой накопитель: в
                # событие попадает не больше `STAGES_LIMIT` самых долгих этапов,
                # поэтому проверяем то, что реально уйдёт в лог.
                event_stages = sql_diagnostics.stages_breakdown(request_sql)
                assert set(event_stages) >= {
                    "link_validate",
                    "link_arrivals",
                    "link_places",
                    "link_counts",
                    "link_convert",
                }
                # Критерий #376: размещение разложено на подэтапы внутри
                # `link_places`, и все четыре обязаны попасть в событие.
                assert set(event_stages) >= {
                    "places_data",
                    "places_layout",
                    "places_values",
                    "places_formula",
                }
            # Подэтапы отчёта/блока вложены в `reports`/`widgets` и считаются
            # дважды, поэтому суммируются только верхние этапы.
            top_level = ("readiness", "reports", "layout", "widgets")
            assert sum(request_sql.stages_ms[name] for name in top_level) <= elapsed_ms
    return measured


def _print_median(title: str, measured: list[tuple[float, sql_diagnostics.RequestSql]]) -> None:
    elapsed = statistics.median(item[0] for item in measured)
    reports = statistics.median(item[1].stages_ms.get("reports", 0) for item in measured)
    load = statistics.median(item[1].stages_ms.get("report_load", 0) for item in measured)
    days = statistics.median(item[1].stages_ms.get("report_days", 0) for item in measured)
    widgets = statistics.median(item[1].stages_ms.get("widgets", 0) for item in measured)
    links = statistics.median(item[1].stages_ms.get("report_links", 0) for item in measured)
    link_parts = {
        name: statistics.median(item[1].stages_ms.get(name, 0) for item in measured)
        for name in (
            "link_validate",
            "link_arrivals",
            "link_places",
            "link_counts",
            "link_convert",
            "places_data",
            "places_layout",
            "places_values",
            "places_formula",
        )
    }
    sql_count = statistics.median(item[1].count for item in measured)
    print(f"\n{title}: медиана из {len(measured)} прогонов")
    print(
        f"  duration: {elapsed:.0f} мс | reports: {reports:.0f} мс "
        f"(load {load:.0f}, links {links:.0f}, days {days:.0f}) | widgets: {widgets:.0f} мс"
    )
    print(
        "  link_*: "
        + ", ".join(f"{name} {value:.0f}" for name, value in link_parts.items())
        + f" | SQL {sql_count:.0f}"
    )


def stand_shape(db: Session, organization_id: int) -> dict[str, int]:
    """Форма данных замера: без неё нельзя отличить оптимизацию от роста данных."""
    dormitory_ids = select(Dormitory.id).where(Dormitory.organization_id == organization_id)
    row_ids = select(ReportRow.id).where(ReportRow.dormitory_id.in_(dormitory_ids))
    return {
        "dormitories": db.scalar(
            select(func.count())
            .select_from(Dormitory)
            .where(Dormitory.organization_id == organization_id)
        )
        or 0,
        "blocks": db.scalar(
            select(func.count())
            .select_from(DashboardBlock)
            .where(DashboardBlock.organization_id == organization_id)
        )
        or 0,
        "report_rows": db.scalar(
            select(func.count())
            .select_from(ReportRow)
            .where(ReportRow.dormitory_id.in_(dormitory_ids))
        )
        or 0,
        "report_links": db.scalar(
            select(func.count())
            .select_from(ReportRow)
            .where(ReportRow.dormitory_id.in_(dormitory_ids), ReportRow.link.is_not(None))
        )
        or 0,
        "cells": db.scalar(
            select(func.count()).select_from(ReportCell).where(ReportCell.row_id.in_(row_ids))
        )
        or 0,
        "residents": db.scalar(
            select(func.count())
            .select_from(Resident)
            .where(Resident.dormitory_id.in_(dormitory_ids))
        )
        or 0,
        "hostels": db.scalar(
            select(func.count()).select_from(Hostel).where(Hostel.dormitory_id.in_(dormitory_ids))
        )
        or 0,
        "arrival_plans": db.scalar(
            select(func.count())
            .select_from(ArrivalPlan)
            .where(ArrivalPlan.dormitory_id.in_(dormitory_ids))
        )
        or 0,
    }


def _run(
    *,
    title: str,
    build: Any,
    cells: int,
    dormitories: int,
    expect_link_stages: bool,
) -> None:
    with db_module.SessionLocal() as db:
        user_id, organization_id = build(db)
        shape = stand_shape(db, organization_id)
    print(f"  форма данных: {json.dumps(shape, ensure_ascii=False, sort_keys=True)}")
    try:
        measured = _measure(
            db_module.engine,
            user_id,
            organization_id,
            title=title,
            cells=cells,
            dormitories=dormitories,
            expect_link_stages=expect_link_stages,
        )
    finally:
        with db_module.SessionLocal() as db:
            clean_stand(db, user_id, organization_id)
    _print_median(title, measured)


@pytest.mark.dbtest
def test_dashboard_cost_on_production_shape() -> None:
    """Критерий #281: 472 строки, 134 формулы, 480 ячеек, 365 дней, 3 блока."""
    _run(
        title="форма прода",
        build=build_production_stand,
        cells=sum(PROD_CELLS),
        dormitories=len(PROD_ROWS),
        expect_link_stages=True,
    )


@pytest.mark.dbtest
def test_dashboard_cost_on_synthetic_stress() -> None:
    """Синтетический стресс: ~85 тыс. ячеек — на два порядка больше прода."""
    _run(
        title="синтетический стресс",
        build=build_stress_stand,
        cells=DORMITORIES * (STRESS_ROWS - STRESS_ROWS // STRESS_FORMULA_EVERY) * DAYS,
        dormitories=DORMITORIES,
        expect_link_stages=False,
    )


# Форма размещения на проде после #376: 23 общежития, 31 день. Раскладка — как
# на бою: «Проживает М» и «Проживает Ж» это `HostelTableLink` со
# `count_mode="stay"`, отчётная строка одна — `residents_total`. Замыкание
# `residents_total` тянет `residents_m`/`residents_f`, те — `StayData`, поэтому
# без батча событий и общего прохода по проживаниям замыкание остаётся дорогим
# (#384). Прежняя форма #376 повторяла не боевую раскладку и этого не ловила.
PLACE_DORMITORIES = 23
PLACE_DAYS = 31
PLACE_FROM = date(2025, 12, 1)
PLACE_TO = PLACE_FROM + timedelta(days=PLACE_DAYS - 1)
PLACE_RESIDENTS = 220
PLACE_STAY_METRICS = frozenset({"residents_total"})


def _stay_rule(
    residents_columns: dict[Any, Any],
    inflow: dict[Any, Any],
    outflow: dict[Any, Any],
    value: str,
) -> dict[str, Any]:
    """Связь «срок» по полу: как у боевых «Проживает М»/«Проживает Ж»."""
    return {
        "table_key": "residents",
        "column_id": residents_columns["gender"].id,
        "operator": "equals",
        "value": value,
        "scope": "hostel",
        "count_mode": "stay",
        "stay_start": {"table_key": "inflow", "column_id": inflow["settlement_date"].id},
        "stay_end": {"table_key": "outflow", "column_id": outflow["departure_date"].id},
    }


def build_place_stand(db: Session) -> tuple[int, int, list[int], list[str]]:
    """23 общежития в боевой раскладке: «Проживает М/Ж» — связи «срок».

    Возвращает `id` организации, хостелов и заведённых сотрудников: сотрудники
    не уходят каскадом вместе с общежитием, их убирает тест.
    """
    marker = uuid4().hex[:8]
    organization = Organization(name=f"Дашборд размещение {marker}")
    db.add(organization)
    db.flush()
    user = User(
        email=f"dashboard-place-{marker}@example.com",
        full_name="Нагрузка Размещение",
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

    hostel_ids: list[int] = []
    employee_ids: list[str] = []
    month = PLACE_FROM.replace(day=1)
    occupancy_since = PLACE_TO + timedelta(days=1)
    for index in range(PLACE_DORMITORIES):
        dormitory = Dormitory(
            organization_id=organization.id,
            created_by_id=user.id,
            name=f"Общежитие {index + 1}",
            client_name="Размещение",
        )
        db.add(dormitory)
        db.flush()
        db.add(
            ReportRow(
                dormitory_id=dormitory.id,
                name="Итого проживает",
                position=1,
                link={"table_key": "places", "metric": "residents_total"},
            )
        )
        residents_columns = {
            column.builtin_key: column for column in ensure_columns(db, dormitory.id, "residents")
        }
        inflow = {
            column.builtin_key: column for column in ensure_columns(db, dormitory.id, "inflow")
        }
        outflow = {
            column.builtin_key: column for column in ensure_columns(db, dormitory.id, "outflow")
        }
        layout = [
            HostelRow(
                key=row.key,
                name=row.name,
                formula=row.formula,
                link=_stay_rule(
                    residents_columns, inflow, outflow, "М" if row.key == "residents_m" else "Ж"
                ),
            ).model_dump()
            if row.key in ("residents_m", "residents_f")
            else row.model_dump()
            for row in DEFAULT_ROWS
        ]
        hostel = Hostel(
            dormitory_id=dormitory.id,
            name="Корпус",
            active_from_month=month,
            occupancy_since=occupancy_since,
            resident_fields_since=occupancy_since,
            layouts={month.isoformat(): layout},
        )
        db.add(hostel)
        db.flush()
        hostel_ids.append(hostel.id)
        employees = [
            Employee(full_name=f"Проживает {marker}-{index}-{resident_index}")
            for resident_index in range(PLACE_RESIDENTS)
        ]
        db.add_all(employees)
        db.flush()
        residents = [
            Resident(
                dormitory_id=dormitory.id,
                hostel_id=hostel.id,
                employee_id=employee.id,
                gender="М" if resident_index % 2 else "Ж",
                created_at=datetime.combine(
                    month, datetime.min.time().replace(hour=12), tzinfo=UTC
                ),
            )
            for resident_index, employee in enumerate(employees)
        ]
        db.add_all(residents)
        db.flush()
        db.add_all(
            [
                EmployeeEvent(
                    employee_id=employee.id,
                    dormitory_id=dormitory.id,
                    kind="created",
                    source_table="residents",
                    source_id=residents[resident_index].id,
                    title="Заселение",
                    happened_on=PLACE_FROM + timedelta(days=resident_index % PLACE_DAYS),
                    actor_id=user.id,
                    # Снимок как у настоящего заселения: из него `StayData`
                    # строит вахту, а запись проживания его уже не переписывает.
                    snapshot={
                        "hostel_id": hostel.id,
                        "custom_values": {},
                        **{key: getattr(residents[resident_index], key) for key in BUILTIN_FIELDS},
                    },
                )
                for resident_index, employee in enumerate(employees)
            ]
        )
        db.add_all(
            [
                PersonnelInflow(
                    dormitory_id=dormitory.id,
                    employee_id=employee.id,
                    settlement_date=PLACE_FROM + timedelta(days=resident_index % PLACE_DAYS),
                    processed_as="residents",
                    processed_row_id=residents[resident_index].id,
                )
                for resident_index, employee in enumerate(employees)
            ]
        )
        employee_ids.extend(employee.id for employee in employees)
    db.commit()
    return user.id, organization.id, hostel_ids, employee_ids


def _time_place_read(hostel_ids: list[int], metrics: frozenset[str] | None) -> float:
    """Время одного `read_place_days` на чистой сессии — без кэша прошлых прогонов."""
    with db_module.SessionLocal() as db:
        read_cache.clear(db)
        hostels = list(
            db.scalars(select(Hostel).where(Hostel.id.in_(hostel_ids)).order_by(Hostel.id))
        )
        started = time.perf_counter()
        read_place_days(db, hostels, PLACE_FROM, PLACE_TO, metrics)
        return (time.perf_counter() - started) * 1000


def _time_per_dormitory_reads(dormitory_ids: list[int]) -> float:
    """Схема вызовов отчёта до #384: размещение по одному общежитию.

    У каждого общежития свой кэш запроса, поэтому `employee_events` и
    `table_columns` читаются заново. Так отчёт и вызывал `read_place_days`, пока
    не появился общий проход на весь отчёт.
    """
    total = 0.0
    for dormitory_id in dormitory_ids:
        with db_module.SessionLocal() as db:
            read_cache.clear(db)
            hostels = list(db.scalars(select(Hostel).where(Hostel.dormitory_id == dormitory_id)))
            started = time.perf_counter()
            read_place_days(db, hostels, PLACE_FROM, PLACE_TO, PLACE_STAY_METRICS)
            total += (time.perf_counter() - started) * 1000
    return total


@pytest.mark.dbtest
def test_dashboard_place_link_cost_production_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    """Стоимость размещения на боевой раскладке со stay-связями (#384).

    `до` — `read_place_days` по одному общежитию со своим кэшем (схема вызовов
    отчёта до задачи). `после` — один запрос дашборда: события проживания
    читаются одним набором на отчёт, все stay-связи общежития считаются одним
    проходом. Время печатается, а не утверждается — оно плавает по машинам;
    утверждения касаются состава ответа и того, что значения М и Ж не смешаны.
    """
    with db_module.SessionLocal() as db:
        user_id, organization_id, hostel_ids, employee_ids = build_place_stand(db)
        dormitory_ids = list(
            db.scalars(
                select(Dormitory.id)
                .where(Dormitory.organization_id == organization_id)
                .order_by(Dormitory.id)
            )
        )
        events = db.scalar(
            select(func.count())
            .select_from(EmployeeEvent)
            .where(EmployeeEvent.employee_id.in_(employee_ids))
        )
        inflows = db.scalar(
            select(func.count())
            .select_from(PersonnelInflow)
            .where(PersonnelInflow.employee_id.in_(employee_ids))
        )
    analyze_tables(
        db_module.engine,
        ("employee_events", "personnel_inflow", "residents", "employees", "hostels"),
    )
    try:
        runs = max(1, int(os.environ.get("PERF_RUNS", "3")))
        per_dormitory = [_time_per_dormitory_reads(dormitory_ids) for _ in range(runs)]
        one_set = [_time_place_read(hostel_ids, PLACE_STAY_METRICS) for _ in range(runs)]
        print(
            f"\n  форма: {PLACE_DORMITORIES} общежитий × {PLACE_DAYS} дней, "
            f"проживаний {PLACE_DORMITORIES * PLACE_RESIDENTS}, "
            f"событий проживания {events}, строк притока {inflows}"
        )
        print(
            f"  замыкание по общежитию: медиана {statistics.median(per_dormitory):.0f} мс, "
            f"макс {max(per_dormitory):.0f} мс ({runs} прогона)"
        )
        print(
            f"  замыкание одним набором: медиана {statistics.median(one_set):.0f} мс, "
            f"макс {max(one_set):.0f} мс ({runs} прогона)"
        )
        # Значения замыкания: «Проживает М» и «Проживает Ж» считаются одним
        # проходом и не смешиваются, а `residents_total` — их сумма.
        with db_module.SessionLocal() as db:
            hostels = list(
                db.scalars(select(Hostel).where(Hostel.dormitory_id == dormitory_ids[0]))
            )
            values = read_place_days(db, hostels, PLACE_FROM, PLACE_TO, PLACE_STAY_METRICS)
            last_day = values[(hostels[0].id, PLACE_TO)]
            assert last_day.values["residents_m"] == PLACE_RESIDENTS // 2
            assert last_day.values["residents_f"] == PLACE_RESIDENTS // 2
            assert last_day.values["residents_total"] == PLACE_RESIDENTS
        # События проживания — один набор на весь отчёт. Обёртка стоит вокруг
        # источника чтения, чтобы увидеть именно вызовы в запросе.
        original = hostel_stays.read_residence_events
        durations: list[float] = []
        link_places: list[float] = []
        places_data: list[float] = []
        sql_counts: list[int] = []
        for index in range(1, runs + 1):
            with db_module.SessionLocal() as db:
                user = db.get(User, user_id)
                membership = db.scalar(
                    select(OrganizationMember).where(
                        OrganizationMember.organization_id == organization_id,
                        OrganizationMember.user_id == user_id,
                    )
                )
                assert user is not None and membership is not None
                reads: list[list[int]] = []

                def counting(
                    db: Session, ids: Any, _original: Any = original, _reads: Any = reads
                ) -> Any:
                    dormitories_read = list(ids)
                    _reads.append(dormitories_read)
                    return _original(db, dormitories_read)

                monkeypatch.setattr(hostel_stays, "read_residence_events", counting)
                token = sql_diagnostics.start_request("perf-places")
                started = time.perf_counter()
                try:
                    data = read_dashboard(user, membership, db, PLACE_FROM, PLACE_TO)
                finally:
                    elapsed_ms = (time.perf_counter() - started) * 1000
                    request_sql = sql_diagnostics.current()
                    sql_diagnostics.finish_request(token)
                assert request_sql is not None
                stages = request_sql.stages_ms
                durations.append(elapsed_ms)
                link_places.append(stages.get("link_places", 0))
                places_data.append(stages.get("places_data", 0))
                sql_counts.append(request_sql.count)
                print(
                    f"  дашборд {index}/{runs}: duration {elapsed_ms:.0f} мс | "
                    f"reports {stages.get('reports', 0):.0f} | "
                    f"link_places {stages.get('link_places', 0):.0f} "
                    f"[data {stages.get('places_data', 0):.0f}, "
                    f"layout {stages.get('places_layout', 0):.0f}, "
                    f"values {stages.get('places_values', 0):.0f}, "
                    f"formula {stages.get('places_formula', 0):.0f}] | "
                    f"SQL {request_sql.total_ms:.0f} мс / {request_sql.count}"
                )
                event_stages = sql_diagnostics.stages_breakdown(request_sql)
                assert set(event_stages) >= {
                    "places_data",
                    "places_layout",
                    "places_values",
                    "places_formula",
                }
                assert len(data.dormitories) == PLACE_DORMITORIES
                # Критерий #384: события проживания читаются одним набором на
                # отчёт, а не по общежитию.
                assert len(reads) == 1, f"ожидалось одно чтение событий, было {len(reads)}"
                assert sorted(reads[0]) == sorted(dormitory_ids)
        print(
            f"  дашборд ({runs} прогона): duration медиана {statistics.median(durations):.0f} мс, "
            f"макс {max(durations):.0f} мс | "
            f"link_places медиана {statistics.median(link_places):.0f} мс, "
            f"макс {max(link_places):.0f} мс | "
            f"places_data медиана {statistics.median(places_data):.0f} мс, "
            f"макс {max(places_data):.0f} мс | SQL {statistics.median(sql_counts):.0f}"
        )
    finally:
        with db_module.SessionLocal() as db:
            clean_stand(db, user_id, organization_id)
            # Сотрудники и их события не уходят каскадом с общежитием: у
            # события `dormitory_id` обнуляется, у сотрудника каскада нет.
            db.execute(delete(EmployeeEvent).where(EmployeeEvent.employee_id.in_(employee_ids)))
            db.execute(delete(Employee).where(Employee.id.in_(employee_ids)))
            db.commit()
