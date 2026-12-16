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

Третий замер — размещение на форме прода (#376): 23 общежития, 31 день, у
раскладки есть строка со связью «срок», а отчёт просит только `residents_total`.
Он печатает «до/после» подэтапов `places_*` и события дашборда.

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
from app import read_cache, sql_diagnostics
from app.api.dashboard import read_dashboard
from app.hostel_rows import DEFAULT_ROWS, read_place_days
from app.hostel_stays import StayData, outflow_links, read_residence_events
from app.models.arrival_plan import ArrivalPlan
from app.models.dashboard_block import DashboardBlock, DashboardLayout
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel, HostelCell
from app.models.organization import Organization, OrganizationMember
from app.models.personnel import Employee, EmployeeEvent
from app.models.report import ReportCell, ReportRow
from app.models.resident import Resident
from app.models.user import User
from app.personnel import RESIDENT_OUTFLOW_TITLE
from app.schemas.hostel import HostelRow, HostelTableLink, StayDateSource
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


def _measure(
    engine: Engine,
    user_id: int,
    organization_id: int,
    *,
    title: str,
    cells: int,
    dormitories: int,
    expect_link_stages: bool,
) -> list[tuple[float, float, sql_diagnostics.RequestSql]]:
    """Сделать `RUNS` замеров, вакуумируя таблицы перед каждым.

    Первый запрос прогревает ленивые импорты и кэши процесса, поэтому он
    выполняется до счётчика: критерий — тёплый запрос, а холодный выброс
    (`SQL/IO/конкуренция`) в замер не входит и фиксируется отдельно.

    Рядом со стенными часами (`perf_counter`) считается CPU текущего потока
    (`thread_time`): дашборд CPU-bound, и под конкуренцией за процессор стена
    растёт, хотя работа запроса та же (#394).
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
    measured: list[tuple[float, float, sql_diagnostics.RequestSql]] = []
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
            cpu_started = time.thread_time()
            try:
                data = read_dashboard(user, membership, db, FROM_DATE, TO_DATE)
            finally:
                elapsed_ms = (time.perf_counter() - started) * 1000
                cpu_ms = (time.thread_time() - cpu_started) * 1000
                request_sql = sql_diagnostics.current()
                sql_diagnostics.finish_request(token)
            assert request_sql is not None
            measured.append((elapsed_ms, cpu_ms, request_sql))
            state = "VACUUM" if vacuumed else "без VACUUM"
            stages = request_sql.stages_ms
            print(
                f"  {title} прогон {index}/{RUNS} | БД: {state} | ячеек: {cells} | "
                f"wall: {elapsed_ms:.0f} мс | thread_cpu: {cpu_ms:.0f} мс | reports: "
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


def _print_median(
    title: str, measured: list[tuple[float, float, sql_diagnostics.RequestSql]]
) -> None:
    elapsed = statistics.median(item[0] for item in measured)
    cpu = statistics.median(item[1] for item in measured)
    reports = statistics.median(item[2].stages_ms.get("reports", 0) for item in measured)
    load = statistics.median(item[2].stages_ms.get("report_load", 0) for item in measured)
    days = statistics.median(item[2].stages_ms.get("report_days", 0) for item in measured)
    widgets = statistics.median(item[2].stages_ms.get("widgets", 0) for item in measured)
    links = statistics.median(item[2].stages_ms.get("report_links", 0) for item in measured)
    link_parts = {
        name: statistics.median(item[2].stages_ms.get(name, 0) for item in measured)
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
    sql_count = statistics.median(item[2].count for item in measured)
    print(f"\n{title}: медиана из {len(measured)} прогонов")
    print(
        f"  wall: {elapsed:.0f} мс | thread_cpu: {cpu:.0f} мс | reports: {reports:.0f} мс "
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


# Форма размещения на проде 11.12.2026: 23 общежития, 31 день, у раскладки есть
# строка со связью «срок», отчёт просит только `residents_total`. Строка «срок»
# в замыкание этой метрики не входит, поэтому после оптимизации `StayData` не
# строится вовсе (#376).
PLACE_DORMITORIES = 23
PLACE_DAYS = 31
PLACE_FROM = date(2025, 12, 1)
PLACE_TO = PLACE_FROM + timedelta(days=PLACE_DAYS - 1)
PLACE_RESIDENTS = 200


def build_place_stand(db: Session) -> tuple[int, int, list[int]]:
    """23 общежития с раскладкой размещения и строкой «срок» в каждом."""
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
        hostel = Hostel(
            dormitory_id=dormitory.id,
            name="Корпус",
            active_from_month=month,
            occupancy_since=occupancy_since,
            resident_fields_since=occupancy_since,
            layouts={
                month.isoformat(): [row.model_dump() for row in DEFAULT_ROWS]
                + [
                    HostelRow(
                        key="stay_total",
                        name="Проживает по датам",
                        link={
                            "table_key": "residents",
                            "column_id": residents_columns["gender"].id,
                            "operator": "not_empty",
                            "scope": "hostel",
                            "count_mode": "stay",
                            "stay_start": {
                                "table_key": "inflow",
                                "column_id": inflow["settlement_date"].id,
                            },
                            "stay_end": {
                                "table_key": "outflow",
                                "column_id": outflow["departure_date"].id,
                            },
                        },
                    ).model_dump()
                ]
            },
        )
        db.add(hostel)
        db.flush()
        hostel_ids.append(hostel.id)
        db.add_all(
            [
                Resident(
                    dormitory_id=dormitory.id,
                    hostel_id=hostel.id,
                    gender="М" if resident_index % 2 else "Ж",
                    created_at=datetime.combine(
                        month, datetime.min.time().replace(hour=12), tzinfo=UTC
                    ),
                )
                for resident_index in range(PLACE_RESIDENTS)
            ]
        )
        for day_index in range(PLACE_DAYS):
            day = PLACE_FROM + timedelta(days=day_index)
            db.add_all(
                [
                    HostelCell(
                        hostel_id=hostel.id,
                        report_date=day,
                        field="residents_m",
                        value=50 + day_index % 7,
                    ),
                    HostelCell(
                        hostel_id=hostel.id,
                        report_date=day,
                        field="residents_f",
                        value=40 + day_index % 5,
                    ),
                ]
            )
    db.commit()
    return user.id, organization.id, hostel_ids


def _time_place_read(hostel_ids: list[int], metrics: frozenset[str] | None) -> tuple[float, float]:
    """Время одного `read_place_days` на чистой сессии — без кэша прошлых прогонов."""
    with db_module.SessionLocal() as db:
        read_cache.clear(db)
        hostels = list(
            db.scalars(select(Hostel).where(Hostel.id.in_(hostel_ids)).order_by(Hostel.id))
        )
        started = time.perf_counter()
        cpu_started = time.thread_time()
        read_place_days(db, hostels, PLACE_FROM, PLACE_TO, metrics)
        return (
            (time.perf_counter() - started) * 1000,
            (time.thread_time() - cpu_started) * 1000,
        )


@pytest.mark.dbtest
def test_dashboard_place_link_cost_production_shape() -> None:
    """Стоимость размещения на форме прода: 23 общежития, 31 день (#376).

    `до` — раскладка целиком (`metrics=None`), как считал прежний `link_places`;
    `после` — замыкание запрошенной метрики `residents_total`. Отдельно печатается
    событие дашборда с подэтапами `places_*`.
    """
    with db_module.SessionLocal() as db:
        user_id, organization_id, hostel_ids = build_place_stand(db)
    try:
        before, before_cpu = _time_place_read(hostel_ids, None)
        after, after_cpu = _time_place_read(hostel_ids, frozenset({"residents_total"}))
        print(
            f"\n  размещение 23 общежития × 31 день: "
            f"до {before:.0f} мс (cpu {before_cpu:.0f} мс), "
            f"после {after:.0f} мс (cpu {after_cpu:.0f} мс)"
        )
        runs = max(1, int(os.environ.get("PERF_RUNS", "3")))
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
                token = sql_diagnostics.start_request("perf-places")
                started = time.perf_counter()
                cpu_started = time.thread_time()
                try:
                    data = read_dashboard(user, membership, db, PLACE_FROM, PLACE_TO)
                finally:
                    elapsed_ms = (time.perf_counter() - started) * 1000
                    cpu_ms = (time.thread_time() - cpu_started) * 1000
                    request_sql = sql_diagnostics.current()
                    sql_diagnostics.finish_request(token)
                assert request_sql is not None
                stages = request_sql.stages_ms
                print(
                    f"  дашборд {index}/{runs}: wall {elapsed_ms:.0f} мс | "
                    f"thread_cpu {cpu_ms:.0f} мс | "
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
                assert after < before, (
                    f"замыкание метрики не быстрее полной раскладки: "
                    f"до {before:.0f} мс, после {after:.0f} мс"
                )
    finally:
        with db_module.SessionLocal() as db:
            clean_stand(db, user_id, organization_id)


# Форма проживания для #394: 17 и 23 общежития, в каждом ~360 проживающих и
# по три события на каждого. Раньше дашборд поднимал ORM-объекты на события и
# проживающих и моделировал вахты в Python — запрос был CPU-bound на ~1,1 с.
STAY_RESIDENTS = int(os.environ.get("PERF_STAY_RESIDENTS", "360"))
STAY_EVENTS = int(os.environ.get("PERF_STAY_EVENTS", "3"))
STAY_CPU_LIMITS = {17: 400.0, 23: 600.0}
# Стена одиночного запроса постановкой ограничена 600 мс; на 23 общежитиях
# порог не ставим — там форма больше, а критерий задан для 17 (#394).
STAY_WALL_LIMITS = {17: 600.0}


def build_stay_stand(db: Session, dormitories: int) -> tuple[int, int]:
    """Форма проживания: отчёты со связью «срок», проживающие и события."""
    marker = uuid4().hex[:8]
    organization = Organization(name=f"Дашборд проживание {marker}")
    db.add(organization)
    db.flush()
    user = User(
        email=f"dashboard-stay-{marker}@example.com",
        full_name="Нагрузка Проживание",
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
    month = PLACE_FROM.replace(day=1)
    created_at = datetime(2025, 12, 1, 12, tzinfo=UTC)
    for dormitory_index in range(dormitories):
        dormitory = Dormitory(
            organization_id=organization.id,
            created_by_id=user.id,
            name=f"Общежитие {dormitory_index + 1}",
            client_name="Проживание",
        )
        db.add(dormitory)
        db.flush()
        columns = {
            column.builtin_key: column for column in ensure_columns(db, dormitory.id, "residents")
        }
        stay_row = HostelRow(
            key="residents_m",
            name="Проживает М",
            link={
                "table_key": "residents",
                "column_id": columns["gender"].id,
                "value": "М",
                "scope": "hostel",
                "count_mode": "stay",
                "stay_start": {
                    "table_key": "residents",
                    "column_id": columns["shift_start"].id,
                },
                "stay_end": {
                    "table_key": "residents",
                    "column_id": columns["shift_end"].id,
                },
            },
        )
        layouts = [row.model_dump() for row in DEFAULT_ROWS if row.key != "residents_m"]
        layouts.append(stay_row.model_dump())
        hostel = Hostel(
            dormitory_id=dormitory.id,
            name="Корпус",
            active_from_month=month,
            occupancy_since=PLACE_TO + timedelta(days=1),
            resident_fields_since=PLACE_TO + timedelta(days=1),
            layouts={month.isoformat(): layouts},
        )
        db.add(hostel)
        db.flush()
        report_row = ReportRow(
            dormitory_id=dormitory.id,
            name="Итого проживает",
            position=1,
            link={"table_key": "places", "metric": "residents_total"},
        )
        db.add(report_row)
        db.flush()
        source_rows.append(
            {"kind": "report", "dormitory_id": dormitory.id, "row_id": report_row.id}
        )

        employees: list[dict[str, Any]] = []
        residents: list[dict[str, Any]] = []
        specs: list[tuple[str, date, date, str, str]] = []
        for resident_index in range(STAY_RESIDENTS):
            employee_id = str(uuid4())
            start = PLACE_FROM + timedelta(
                days=(dormitory_index * 13 + resident_index) % PLACE_DAYS
            )
            end = start + timedelta(days=10 + resident_index % 7)
            gender = "М" if resident_index % 2 == 0 else "Ж"
            full_name = f"Сотрудник {dormitory_index + 1}-{resident_index + 1}"
            employees.append(
                {
                    "id": employee_id,
                    "full_name": full_name,
                    "organization_id": organization.id,
                }
            )
            residents.append(
                {
                    "dormitory_id": dormitory.id,
                    "employee_id": employee_id,
                    "hostel_id": hostel.id,
                    "gender": gender,
                    "full_name": full_name,
                    "shift_start": start,
                    "shift_end": end,
                    "notes": None,
                    "custom_values": {},
                    "created_at": created_at,
                }
            )
            specs.append((employee_id, start, end, gender, full_name))
        for start_at in range(0, len(employees), CHUNK):
            db.execute(insert(Employee), employees[start_at : start_at + CHUNK])
            db.execute(insert(Resident), residents[start_at : start_at + CHUNK])
        db.flush()
        resident_ids = dict(
            db.execute(
                select(Resident.employee_id, Resident.id).where(
                    Resident.dormitory_id == dormitory.id
                )
            ).all()
        )
        events: list[dict[str, Any]] = []
        for employee_id, start, end, gender, full_name in specs:
            resident_id = resident_ids[employee_id]
            for event_index in range(STAY_EVENTS):
                snapshot = {
                    "id": resident_id,
                    "employee_id": employee_id,
                    "dormitory_id": dormitory.id,
                    "hostel_id": hostel.id,
                    "gender": gender,
                    "personnel_number": None,
                    "full_name": full_name,
                    "shift_start": start.isoformat(),
                    "shift_count": None,
                    "shift_end": end.isoformat(),
                    "phone": None,
                    "medical_book": None,
                    "notes": None if event_index == 0 else f"заметка {event_index}",
                    "custom_values": {},
                }
                events.append(
                    {
                        "employee_id": employee_id,
                        "dormitory_id": dormitory.id,
                        "kind": "source",
                        "source_table": "residents",
                        "source_id": resident_id,
                        "title": "Проживающие · обновлены данные",
                        "happened_on": start + timedelta(days=event_index * 3),
                        "snapshot": snapshot,
                    }
                )
        for start_at in range(0, len(events), CHUNK):
            db.execute(insert(EmployeeEvent), events[start_at : start_at + CHUNK])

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


def clean_stay_stand(db: Session, user_id: int, organization_id: int) -> None:
    dormitory_ids = select(Dormitory.id).where(Dormitory.organization_id == organization_id)
    row_ids = select(ReportRow.id).where(ReportRow.dormitory_id.in_(dormitory_ids))
    hostel_ids = select(Hostel.id).where(Hostel.dormitory_id.in_(dormitory_ids))
    db.execute(delete(EmployeeEvent).where(EmployeeEvent.dormitory_id.in_(dormitory_ids)))
    db.execute(delete(ReportCell).where(ReportCell.row_id.in_(row_ids)))
    db.execute(delete(ReportRow).where(ReportRow.dormitory_id.in_(dormitory_ids)))
    db.execute(delete(HostelCell).where(HostelCell.hostel_id.in_(hostel_ids)))
    db.execute(delete(Hostel).where(Hostel.dormitory_id.in_(dormitory_ids)))
    db.execute(delete(Resident).where(Resident.dormitory_id.in_(dormitory_ids)))
    db.execute(delete(DashboardBlock).where(DashboardBlock.organization_id == organization_id))
    db.execute(delete(DashboardLayout).where(DashboardLayout.organization_id == organization_id))
    db.execute(delete(Dormitory).where(Dormitory.organization_id == organization_id))
    db.execute(
        delete(OrganizationMember).where(OrganizationMember.organization_id == organization_id)
    )
    db.execute(delete(Employee).where(Employee.organization_id == organization_id))
    db.execute(delete(User).where(User.id == user_id))
    db.execute(delete(Organization).where(Organization.id == organization_id))
    db.commit()


@pytest.mark.dbtest
def test_read_residence_events_postgres_columns_and_outflow_links() -> None:
    """PostgreSQL-ветка колоночного чтения: компактные и полные события (#394).

    Проверяет то, чего не видят SQLite-тесты: `json_to_record` для массивных
    событий проживания, `title`/`actor_id`/`created_at` у событий оттока,
    связь переноса и удалённый отток через `StayData`.
    """
    marker = uuid4().hex[:8]
    created = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    day1, day2, day9, day10 = (
        date(2026, 1, 1),
        date(2026, 1, 2),
        date(2026, 1, 9),
        date(2026, 1, 10),
    )
    with db_module.SessionLocal() as db:
        organization = Organization(name=f"События PG {marker}")
        db.add(organization)
        db.flush()
        user = User(
            email=f"events-pg-{marker}@example.com",
            full_name="Автор событий",
            password_hash="x",
        )
        db.add(user)
        db.flush()
        dormitory = Dormitory(
            organization_id=organization.id,
            name="Общежитие",
            client_name="Клиент",
        )
        db.add(dormitory)
        db.flush()
        columns = {
            column.builtin_key: column
            for column in ensure_columns(db, dormitory.id, "residents")
            if column.builtin_key
        }
        hostel = Hostel(
            dormitory_id=dormitory.id,
            name="Корпус",
            active_from_month=day1.replace(day=1),
            occupancy_since=day10,
            resident_fields_since=day10,
            layouts={},
        )
        db.add(hostel)
        db.flush()
        hostel_id = hostel.id
        employee = Employee(full_name="Сотрудник", organization_id=organization.id)
        db.add(employee)
        db.flush()
        resident = Resident(
            dormitory_id=dormitory.id,
            employee_id=employee.id,
            hostel_id=hostel_id,
            gender="М",
            shift_start=day1,
            shift_end=day10,
        )
        db.add(resident)
        db.flush()
        snapshot = {
            "id": resident.id,
            "employee_id": employee.id,
            "dormitory_id": dormitory.id,
            "hostel_id": hostel_id,
            "gender": "М",
            "personnel_number": None,
            "full_name": "Сотрудник",
            "shift_start": day1.isoformat(),
            "shift_count": None,
            "shift_end": day10.isoformat(),
            "phone": None,
            "medical_book": None,
            "notes": None,
            "custom_values": {},
        }
        arrival = EmployeeEvent(
            employee_id=employee.id,
            dormitory_id=dormitory.id,
            kind="arrival",
            source_table="residents",
            source_id=resident.id,
            title="Проживающие · добавлена запись",
            actor_id=user.id,
            happened_on=day1,
            snapshot={**snapshot, "transfer_settlement": True},
        )
        source = EmployeeEvent(
            employee_id=employee.id,
            dormitory_id=dormitory.id,
            kind="source",
            source_table="residents",
            source_id=resident.id,
            title="Проживающие · обновлены данные",
            actor_id=user.id,
            happened_on=day2,
            snapshot=snapshot,
        )
        resident_outflow = EmployeeEvent(
            employee_id=employee.id,
            dormitory_id=dormitory.id,
            kind="outflow",
            source_table="residents",
            source_id=resident.id,
            title=RESIDENT_OUTFLOW_TITLE,
            actor_id=user.id,
            happened_on=day9,
            snapshot={**snapshot, "departure_inclusive": True, "resident_record": snapshot},
        )
        outflow = EmployeeEvent(
            employee_id=employee.id,
            dormitory_id=dormitory.id,
            kind="outflow",
            source_table="outflow",
            source_id=777,
            title="Отток · добавлена запись",
            actor_id=user.id,
            happened_on=day9,
            created_at=created,
            snapshot={"source_resident_id": resident.id, "departure_date": day9.isoformat()},
        )
        deleted = EmployeeEvent(
            employee_id=employee.id,
            dormitory_id=dormitory.id,
            kind="deleted",
            source_table="outflow",
            source_id=777,
            title="Отток · удалена запись",
            actor_id=user.id,
            happened_on=day9,
            created_at=created,
            snapshot={"source_resident_id": resident.id, "departure_date": day9.isoformat()},
        )
        db.add_all([arrival, source, resident_outflow, outflow, deleted])
        db.commit()
        dormitory_id, resident_id, hostel_id = dormitory.id, resident.id, hostel.id
        expected_ids = [arrival.id, source.id, resident_outflow.id, outflow.id, deleted.id]
        user_id = user.id
        shift_start_id, shift_end_id, gender_id = (
            columns["shift_start"].id,
            columns["shift_end"].id,
            columns["gender"].id,
        )
        organization_id = organization.id
    try:
        with db_module.SessionLocal() as db:
            events = read_residence_events(db, [dormitory_id])[dormitory_id]
            assert [event.id for event in events] == expected_ids
            by_id = {event.id: event for event in events}
            compact = [by_id[expected_ids[0]], by_id[expected_ids[1]]]
            assert all(event.compact is not None for event in compact)
            assert all(event.hostel_id_value() == hostel_id for event in compact)
            assert compact[0].compact is not None and compact[0].compact[4] is True
            assert by_id[expected_ids[2]].compact is None
            assert by_id[expected_ids[2]].title == RESIDENT_OUTFLOW_TITLE
            outflow_event = by_id[expected_ids[3]]
            assert outflow_event.compact is None
            assert outflow_event.title == "Отток · добавлена запись"
            assert outflow_event.actor_id == user_id
            assert isinstance(outflow_event.created_at, datetime)
            assert outflow_event.created_at.astimezone(UTC) == created
            assert outflow_links(events) == {777: resident_id}

            stay = StayData(db, dormitory_id, day10)
            assert stay.deleted_outflows[resident_id]["source_resident_id"] == resident_id
            link = HostelTableLink(
                table_key="residents",
                column_id=gender_id,
                operator="equals",
                value="М",
                scope="hostel",
                count_mode="stay",
                stay_start=StayDateSource(table_key="residents", column_id=shift_start_id),
                stay_end=StayDateSource(table_key="residents", column_id=shift_end_id),
            )
            assert stay.counts(link, [day2, day9]) == {
                (hostel_id, day2): 1,
                (hostel_id, day9): 1,
            }
    finally:
        with db_module.SessionLocal() as db:
            db.execute(delete(EmployeeEvent).where(EmployeeEvent.dormitory_id == dormitory_id))
            db.execute(delete(Resident).where(Resident.dormitory_id == dormitory_id))
            db.execute(delete(Hostel).where(Hostel.id == hostel_id))
            db.execute(delete(Dormitory).where(Dormitory.id == dormitory_id))
            db.execute(delete(Employee).where(Employee.organization_id == organization_id))
            db.execute(delete(User).where(User.id == user_id))
            db.execute(delete(Organization).where(Organization.id == organization_id))
            db.commit()


@pytest.mark.dbtest
@pytest.mark.parametrize("dormitories", [17, 23])
def test_dashboard_stay_cost_production_shape(dormitories: int) -> None:
    """Критерий #394: CPU дашборда на форме проживания — 17 и 23 общежития.

    Порог ставится по `thread_cpu`: на общем хосте стенные часы шумят из-за
    конкуренции за процессор, а процессорное время запроса от этого не зависит.
    """
    with db_module.SessionLocal() as db:
        user_id, organization_id = build_stay_stand(db, dormitories)
        events = db.scalar(
            select(func.count())
            .select_from(EmployeeEvent)
            .where(
                EmployeeEvent.dormitory_id.in_(
                    select(Dormitory.id).where(Dormitory.organization_id == organization_id)
                )
            )
        )
        print(f"  событий проживания: {events}")
    try:
        with db_module.SessionLocal() as db:
            user = db.get(User, user_id)
            membership = db.scalar(
                select(OrganizationMember).where(
                    OrganizationMember.organization_id == organization_id,
                    OrganizationMember.user_id == user_id,
                )
            )
            assert user is not None and membership is not None
            read_dashboard(user, membership, db, PLACE_FROM, PLACE_TO)
        runs = max(1, int(os.environ.get("PERF_RUNS", "3")))
        measured: list[tuple[float, float, sql_diagnostics.RequestSql]] = []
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
                token = sql_diagnostics.start_request("perf-dashboard-stay")
                started = time.perf_counter()
                cpu_started = time.thread_time()
                try:
                    data = read_dashboard(user, membership, db, PLACE_FROM, PLACE_TO)
                finally:
                    elapsed_ms = (time.perf_counter() - started) * 1000
                    cpu_ms = (time.thread_time() - cpu_started) * 1000
                    request_sql = sql_diagnostics.current()
                    sql_diagnostics.finish_request(token)
                assert request_sql is not None
                measured.append((elapsed_ms, cpu_ms, request_sql))
                stages = request_sql.stages_ms
                print(
                    f"  проживание {dormitories} общежитий, прогон {index}/{runs}: "
                    f"wall {elapsed_ms:.0f} мс | thread_cpu {cpu_ms:.0f} мс | "
                    f"reports {stages.get('reports', 0):.0f} мс | "
                    f"link_places {stages.get('link_places', 0):.0f} мс "
                    f"[data {stages.get('places_data', 0):.0f}, "
                    f"layout {stages.get('places_layout', 0):.0f}, "
                    f"values {stages.get('places_values', 0):.0f}, "
                    f"formula {stages.get('places_formula', 0):.0f}] | "
                    f"SQL {request_sql.total_ms:.0f} мс / {request_sql.count}"
                )
                assert len(data.dormitories) == dormitories
                assert len(data.widgets) == 3
                event_stages = sql_diagnostics.stages_breakdown(request_sql)
                assert set(event_stages) >= {
                    "places_data",
                    "places_layout",
                    "places_values",
                    "places_formula",
                }
                assert request_sql.count <= 58, f"SQL: {request_sql.count}, предел: 58"
        median_wall = statistics.median(item[0] for item in measured)
        median_cpu = statistics.median(item[1] for item in measured)
        sql_count = statistics.median(item[2].count for item in measured)
        print(
            f"\n  проживание {dormitories} общежитий: медиана wall {median_wall:.0f} мс, "
            f"thread_cpu {median_cpu:.0f} мс, SQL {sql_count:.0f}"
        )
        cpu_limit = STAY_CPU_LIMITS[dormitories]
        assert median_cpu < cpu_limit, (
            f"thread_cpu {median_cpu:.0f} мс при пределе {cpu_limit:.0f} мс "
            f"({dormitories} общежитий)"
        )
        wall_limit = STAY_WALL_LIMITS.get(dormitories)
        if wall_limit is not None:
            assert median_wall < wall_limit, (
                f"wall {median_wall:.0f} мс при пределе {wall_limit:.0f} мс "
                f"({dormitories} общежитий)"
            )
    finally:
        with db_module.SessionLocal() as db:
            clean_stay_stand(db, user_id, organization_id)
