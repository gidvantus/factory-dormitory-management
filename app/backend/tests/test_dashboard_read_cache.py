"""Кэш чтения дашборда (issue #242).

Обработчик `GET /api/dashboard` читает один и тот же отчёт, строки таблиц и
размещение персонала по нескольку раз — на каждое общежитие и каждый блок.
Поэтому здесь три проверки: ответ на общей фикстуре совпадает с замороженным
эталоном, число SQL на этой фикстуре не превышает закреплённый потолок, а
`commit` делает кэш невидимым для следующих чтений.

Замер идёт на SQLite юнит-прогона, поэтому потолок — число из этого прогона, а
не из события стенда. Сравнивать его с продакшеном нельзя: там другой драйвер и
другой объём данных.
"""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import (
    hostel_occupancy,
    hostel_stays,
    personnel,
    read_cache,
    report_readiness,
    sql_diagnostics,
    table_data,
)
from app.api import reports as reports_api
from app.api.dashboard import read_dashboard
from app.hostel_rows import DEFAULT_ROWS
from app.models.custom_tab import CustomTab, CustomTabEntry
from app.models.dashboard_block import DashboardBlock
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel, HostelCell
from app.models.organization import OrganizationMember
from app.models.personnel import Employee
from app.models.report import ReportCell, ReportRow
from app.models.table_column import TableColumn
from app.schemas.hostel import HostelRow
from app.table_data import ensure_columns
from tests.conftest import sign_in

# Часы заморожены: эталон не должен меняться от дня прогона.
TODAY = date(2026, 10, 9)
DAYS = [date(2026, 10, day) for day in (1, 2, 3)]
DASHBOARD_URL = "/api/dashboard?from=2026-10-01&to=2026-10-03"

# Потолок числа SQL на фикстуре `build_fixture`. Числа — из прогона этой же
# фикстуры на SQLite: до кэша чтения было 45 SQL, после #242 стало 25, после
# #281 (один отчёт на общежитие и список столбцов на пару «общежитие, таблица»)
# — 23, после #283 (строки отчёта всех общежитий одним `SELECT`) — 22. Остаток —
# чтения, которые в фикстуре не повторяются между блоками, плюс служебные
# запросы обработчика. Потолок оставлен с запасом в три запроса, чтобы тест не
# падал от безобидного нового чтения в соседнем шаге дашборда, но и не
# пропускал возврат к прежнему числу.
SQL_BEFORE = 45
SQL_AFTER = 22
SQL_CEILING = 25

# Ответ `GET /api/dashboard` на фикстуре `build_fixture`, снятый с прогона после
# перевода чтений на кэш. Эталон заморожен целиком: смена любого поля, значения
# или порядка обязана падать здесь, а не проходить незамеченной. Отдельный файл,
# а не литерал, — чтобы правку данных было видно в диффе как правку данных.
REFERENCE = json.loads(
    (Path(__file__).parent / "fixtures" / "dashboard_read_cache.json").read_text(encoding="utf-8")
)


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(report_readiness, "today_moscow", lambda: TODAY)


def build_fixture(db: Session, organization_id: int) -> list[dict[str, Any]]:
    """Два общежития, три дня и все четыре вида блоков.

    В отчёт каждого общежития входят строки со связями: одна считается по
    размещению персонала, другая — по пользовательской таблице. Так фикстура
    проходит и через сами блоки, и через вложенные чтения `read_report`.
    """
    result: list[dict[str, Any]] = []
    for index, name in enumerate(("Северное", "Южное"), start=1):
        dorm = Dormitory(name=name, client_name="Клиент", organization_id=organization_id)
        db.add(dorm)
        db.flush()

        for position, (metric_key, label) in enumerate(
            [
                ("attendance", "Выход Итого"),
                ("residents", "Проживает Итого"),
                ("turnover", "Текучка Итого"),
            ],
            start=1,
        ):
            row = ReportRow(
                dormitory_id=dorm.id, name=label, metric_key=metric_key, position=position
            )
            db.add(row)
            db.flush()
            for day in DAYS:
                db.add(
                    ReportCell(
                        row_id=row.id,
                        report_date=day,
                        value=str(index * 10 + day.day),
                    )
                )

        tab = CustomTab(
            dormitory_id=dorm.id, name="Статистика", table_created=True, is_active=False
        )
        db.add(tab)
        db.flush()
        columns = [
            TableColumn(
                dormitory_id=dorm.id,
                table_key=tab.table_key,
                name=label,
                kind=kind,
                position=position,
                options=[{"id": "option", "label": "Причина", "archived": False}]
                if kind == "select"
                else [],
            )
            for position, (label, kind) in enumerate(
                [("Причина", "select"), ("Сумма", "number"), ("Дата", "date")]
            )
        ]
        db.add_all(columns)
        db.flush()
        for offset, day in enumerate(DAYS, start=1):
            db.add(
                CustomTabEntry(
                    dormitory_id=dorm.id,
                    tab_id=tab.id,
                    created_at=datetime(2026, 10, 1, tzinfo=UTC),
                    custom_values={
                        str(columns[0].id): "option",
                        str(columns[1].id): str(index + offset),
                        str(columns[2].id): day.isoformat(),
                    },
                )
            )

        hostel = Hostel(
            dormitory_id=dorm.id,
            name="Корпус",
            active_from_month=date(2026, 10, 1),
            # Ручные значения хостела действуют до начала учёта: без явной даты
            # эталон зависел бы от дня прогона.
            occupancy_since=date(2027, 1, 1),
        )
        db.add(hostel)
        db.flush()
        for day in DAYS:
            for field, value in [
                ("paid_m", 10 + day.day),
                ("paid_f", 20 + day.day),
                ("residents_m", index),
                ("residents_f", index + 1),
            ]:
                db.add(HostelCell(hostel_id=hostel.id, report_date=day, field=field, value=value))

        place_row = ReportRow(
            dormitory_id=dorm.id,
            name="Свободных мест",
            position=10,
            link={"table_key": "places", "metric": "free_total"},
        )
        table_row = ReportRow(
            dormitory_id=dorm.id,
            name="Из таблицы",
            position=11,
            link={
                "table_key": tab.table_key,
                "column_id": columns[1].id,
                "operator": "not_empty",
                "date_column_id": columns[2].id,
            },
        )
        db.add_all([place_row, table_row])
        db.flush()
        result.append(
            {
                "dormitory_id": dorm.id,
                "row_id": place_row.id,
                "table_key": tab.table_key,
                "value_column_id": columns[1].id,
                "date_column_id": columns[2].id,
            }
        )
    db.commit()
    return result


def block(sources: list[dict[str, Any]], name: str, **changes: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "name": name,
        "display": "number",
        "source_kind": sources[0]["kind"],
        "operation": "sum",
        "period": "range",
        "grouping": "dormitory",
        "all_dormitories": False,
        "sources": sources,
    }
    config.update(changes)
    return config


def add_blocks(db: Session, organization_id: int, fixture: list[dict[str, Any]]) -> None:
    report_sources = [
        {"kind": "report", "dormitory_id": item["dormitory_id"], "row_id": item["row_id"]}
        for item in fixture
    ]
    table_sources = [
        {
            "kind": "table",
            "dormitory_id": item["dormitory_id"],
            "table_key": item["table_key"],
            "value_column_id": item["value_column_id"],
            "date_column_id": item["date_column_id"],
        }
        for item in fixture
    ]
    place_sources = [
        {"kind": "places", "dormitory_id": item["dormitory_id"], "metric": "free_total"}
        for item in fixture
    ]
    db.add_all(
        [
            DashboardBlock(
                organization_id=organization_id,
                config=block(report_sources, "Отчёт числом"),
            ),
            DashboardBlock(
                organization_id=organization_id,
                config=block(report_sources, "Отчёт графиком", display="chart"),
            ),
            DashboardBlock(
                organization_id=organization_id,
                config=block(table_sources, "Таблица"),
            ),
            DashboardBlock(
                organization_id=organization_id,
                config=block(place_sources, "Размещение"),
            ),
        ]
    )
    db.commit()


def prepare(client: TestClient, db_session: Session) -> list[dict[str, Any]]:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    fixture = build_fixture(db_session, user.active_organization_id)
    add_blocks(db_session, user.active_organization_id, fixture)
    return fixture


def add_stay_row(db: Session, fixture: list[dict[str, Any]]) -> None:
    """Сделать «Проживает М» связанной со сроком строкой, чтобы читался `StayData`.

    Ключ и название строки остаются прежними, поэтому формулы и ответ не меняются.
    Метрика размещения `residents_m` теперь зависит от связи «срок»: только так
    замыкание запрошенных метрик включает `StayData`, а путь
    `read_place_days -> read_cache.stay_data -> root_map` действительно
    исполняется внутри запроса (#376). Замороженный эталон эту строку не заводит.
    """
    for item in fixture:
        dormitory_id = item["dormitory_id"]
        residents = {
            column.builtin_key: column for column in ensure_columns(db, dormitory_id, "residents")
        }
        inflow = {
            column.builtin_key: column for column in ensure_columns(db, dormitory_id, "inflow")
        }
        outflow = {
            column.builtin_key: column for column in ensure_columns(db, dormitory_id, "outflow")
        }
        hostel = db.scalar(select(Hostel).where(Hostel.dormitory_id == dormitory_id))
        assert hostel is not None
        stay = HostelRow(
            key="residents_m",
            name="Проживает М",
            link={
                "table_key": "residents",
                "column_id": residents["gender"].id,
                "value": "М",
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
        )
        hostel.layouts = {
            "2026-10-01": [row.model_dump() for row in DEFAULT_ROWS if row.key != "residents_m"]
            + [stay.model_dump()]
        }
        hostel.layout_version = (hostel.layout_version or 0) + 1
    db.commit()


def count_sql(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> int:
    """Сколько SQL выполнил один `GET /api/dashboard`.

    Считает сам `sql_diagnostics`: его middleware уже висит на приложении и
    учитывает SQL только внутри запроса. Слушатель на движке здесь не годится:
    движок в юнит-прогоне общий, и в счётчик попадали бы запросы фоновых задач
    соседних тестов, а `ContextVar`, выставленный в тесте, не виден потоку
    TestClient.
    """
    counted: list[int] = []
    original = sql_diagnostics.report

    def capture(*args: Any, **kwargs: Any) -> None:
        request_sql = args[1]
        counted.append(request_sql.count)
        original(*args, **kwargs)

    monkeypatch.setattr(sql_diagnostics, "report", capture)
    response = client.get(DASHBOARD_URL)
    assert response.status_code == 200, response.text
    assert len(counted) == 1, "диагностика должна увидеть ровно один запрос"
    return counted[0]


def test_dashboard_response_matches_the_frozen_reference(
    client: TestClient, db_session: Session
) -> None:
    prepare(client, db_session)
    result = client.get(DASHBOARD_URL)
    assert result.status_code == 200, result.text
    assert result.json() == REFERENCE, json.dumps(result.json(), ensure_ascii=False, indent=2)


def test_dashboard_sql_count_stays_under_the_ceiling(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepare(client, db_session)
    count = count_sql(client, monkeypatch)
    assert count <= SQL_CEILING, (
        f"SQL: {count}, потолок: {SQL_CEILING} (до: {SQL_BEFORE}, после: {SQL_AFTER})"
    )
    assert SQL_CEILING < SQL_BEFORE


def test_commit_clears_the_cache_and_shows_the_new_value(
    client: TestClient, db_session: Session
) -> None:
    prepare(client, db_session)
    before = client.get(DASHBOARD_URL).json()
    assert read_cache.INFO_KEY in db_session.info

    row = db_session.scalar(
        select(ReportRow).where(
            ReportRow.dormitory_id == int(before["dormitories"][0]["id"]),
            ReportRow.metric_key == "attendance",
        )
    )
    assert row is not None
    cell = db_session.scalar(
        select(ReportCell).where(
            ReportCell.row_id == row.id,
            ReportCell.report_date == DAYS[-1],
        )
    )
    assert cell is not None
    assert cell.value == "13"
    cell.value = "99"
    db_session.commit()

    # Сброс висит на `after_commit`: сессия юнит-прогона живёт дольше запроса.
    assert read_cache.INFO_KEY not in db_session.info
    after = client.get(DASHBOARD_URL).json()
    assert after["totals"]["attendance"] == before["totals"]["attendance"] + 86
    assert after["widgets"] == before["widgets"]


def test_dashboard_route_marks_read_stages(client: TestClient, db_session: Session) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    fixture = build_fixture(db_session, user.active_organization_id)
    add_blocks(db_session, user.active_organization_id, fixture)
    membership = db_session.scalars(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == user.active_organization_id
        )
    ).first()
    assert membership is not None

    token = sql_diagnostics.start_request("probe")
    try:
        read_dashboard(user, membership, db_session, DAYS[0], DAYS[-1])
    finally:
        request_sql = sql_diagnostics.current()
        sql_diagnostics.finish_request(token)

    assert request_sql is not None
    assert {"readiness", "reports", "layout", "widgets"} <= set(request_sql.stages_ms)
    # Подэтапы отчёта и расчёта блока: по ним видно, где именно ушло время.
    assert {"report_load", "report_links", "report_days"} <= set(request_sql.stages_ms)
    # Внутри `link_places` размещение разложено на свои подэтапы (#376).
    assert {"places_data", "places_layout", "places_values", "places_formula"} <= set(
        request_sql.stages_ms
    )
    assert {"widget_report", "widget_table", "widget_place", "widget_series"} <= set(
        request_sql.stages_ms
    )


def add_summary_block(db: Session, organization_id: int) -> None:
    """Сводный блок, который читает отчёт за `from..to_date`, а не за снимок."""
    rows = db.scalars(select(ReportRow).where(ReportRow.metric_key == "attendance")).all()
    config: dict[str, Any] = {
        "name": "Сводка",
        "display": "summary",
        "source_kind": "report",
        "period": "range",
        "sources": [],
        "all_dormitories": True,
        "summary": {
            "view": "daily",
            "label": "dormitory",
            "dormitory_ids": [],
            "metrics": [
                {
                    "name": "Выход",
                    "aggregate": "sum",
                    "sources": [
                        {"kind": "report", "dormitory_id": row.dormitory_id, "row_id": row.id}
                        for row in rows
                    ],
                }
            ],
        },
    }
    db.add(DashboardBlock(organization_id=organization_id, config=config))
    db.commit()


def test_one_report_calculation_per_dormitory_even_with_a_summary_block(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Снимок и сводка с `to_date` в будущем — один расчёт формул на общежитие.

    Сводный блок читает `from..to_date`, а обычные блоки — `from..snapshot_date`.
    Пока ключ кэша был точным, эти периоды считались отдельно; теперь отчёт за
    широкий период покрывает снимок.
    """
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    fixture = build_fixture(db_session, user.active_organization_id)
    add_blocks(db_session, user.active_organization_id, fixture)
    add_summary_block(db_session, user.active_organization_id)

    calls: list[int] = []
    original = reports_api.read_report

    def counting(*args: Any, **kwargs: Any) -> Any:
        calls.append(args[0])
        return original(*args, **kwargs)

    # `read_cache.report` импортирует `read_report` из модуля при вызове, поэтому
    # подмена видит именно расчёты, а не попадания в кэш.
    monkeypatch.setattr(reports_api, "read_report", counting)
    response = client.get("/api/dashboard?from=2026-10-01&to=2026-10-20")
    assert response.status_code == 200, response.text
    assert sorted(calls) == sorted(item["dormitory_id"] for item in fixture)


def test_report_rows_are_read_in_one_query_for_all_dormitories(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Строки отчёта читаются одним `SELECT` на все общежития, а не по одному.

    Иначе каждая итерация дашборда даёт отдельный `get_rows`, и задержка
    планировщика на любом из них попадает в `slow_sql` отдельной строкой (#283).
    """
    fixture = prepare(client, db_session)
    calls: list[list[int]] = []
    original = read_cache.prefetch_report_rows

    def counting(db: Session, dormitory_ids: Any) -> None:
        ids = list(dormitory_ids)
        calls.append(ids)
        original(db, ids)

    monkeypatch.setattr(read_cache, "prefetch_report_rows", counting)
    response = client.get(DASHBOARD_URL)
    assert response.status_code == 200, response.text
    assert len(calls) == 1, f"ожидалось одно чтение, было {len(calls)}"
    assert sorted(calls[0]) == sorted(item["dormitory_id"] for item in fixture)


def test_report_rows_are_cached_for_the_request(client: TestClient, db_session: Session) -> None:
    """Повторное чтение строк отчёта за запрос не возвращается в базу."""
    fixture = prepare(client, db_session)
    dormitory_id = fixture[0]["dormitory_id"]
    first = read_cache.report_rows(db_session, dormitory_id)
    second = read_cache.report_rows(db_session, dormitory_id)
    assert first is second
    assert first
    positions = [(row.position, row.id) for row in first]
    assert positions == sorted(positions)


def test_dashboard_uses_light_roots_without_root_map(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Дашборд читает лёгкие корни и не вызывает `personnel.root_map`.

    В фикстуру добавлена строка хостела со связью «проживание»: только она
    доводит запрос до `read_cache.stay_data`, а значит и до корней. Полный
    `root_map` читал бы все объекты `employees`; здесь он обязан остаться
    нетронутым, а проекция `root_links` — прочитаться один раз (#291).
    """
    fixture = prepare(client, db_session)
    add_stay_row(db_session, fixture)
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: TODAY)
    root_map_calls: list[int] = []
    root_links_calls: list[int] = []

    def unexpected_root_map(db: Session) -> Any:
        root_map_calls.append(1)
        raise AssertionError("дашборд не должен читать полный root_map")

    original_links = personnel.root_links

    def counting_links(db: Session) -> dict[str, str]:
        root_links_calls.append(1)
        return original_links(db)

    # `read_cache.roots` импортирует `root_links` из модуля при вызове.
    monkeypatch.setattr(personnel, "root_map", unexpected_root_map)
    monkeypatch.setattr(personnel, "root_links", counting_links)
    response = client.get(DASHBOARD_URL)
    assert response.status_code == 200, response.text
    assert root_map_calls == []
    assert len(root_links_calls) == 1


@pytest.mark.parametrize(
    ("broken_kind", "detail"),
    [
        ("cycle", "Обнаружена некорректная связь карточек"),
        ("missing", "Связанная карточка не найдена"),
    ],
)
def test_light_roots_reject_broken_merge_links(
    client: TestClient,
    db_session: Session,
    broken_kind: str,
    detail: str,
) -> None:
    """Лёгкие корни дают тот же 409 на цикл и битую ссылку, что и полный `root_map`.

    `StayData` читает корни слияния через `read_cache.roots` → `root_links`, а не
    полный `root_map`. Задача #291 требовала сохранить отказы лёгкого пути: при
    цикле `merged_into_id` или ссылке на отсутствующую карточку запрос обязан
    вернуть 409, а не зациклиться или упасть 500.

    Дашборд ловит отказ строки размещения и отдаёт его как ошибку строки, поэтому
    проверяется сам источник корней, который строит `StayData`.
    """
    prepare(client, db_session)
    if broken_kind == "cycle":
        left = Employee(full_name="Цикл левый")
        right = Employee(full_name="Цикл правый")
        db_session.add_all([left, right])
        db_session.flush()
        left.merged_into_id = right.id
        right.merged_into_id = left.id
    else:
        db_session.add(Employee(full_name="Битая ссылка", merged_into_id="no-such-employee"))
    db_session.commit()

    with pytest.raises(HTTPException) as refused:
        read_cache.roots(db_session)
    assert refused.value.status_code == 409
    assert refused.value.detail == detail


def test_residence_events_are_read_once_for_all_dormitories(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """События проживания читаются одним `SELECT` на все общежития дашборда.

    Строка «stay» есть в каждом хостеле фикстуры, поэтому `StayData` строится
    для всех общежитий. До батча это был отдельный `employee_events` на каждое
    общежитие (#291).
    """
    fixture = prepare(client, db_session)
    add_stay_row(db_session, fixture)
    monkeypatch.setattr(hostel_occupancy, "occupancy_today", lambda: TODAY)
    calls: list[list[int]] = []
    original = hostel_stays.read_residence_events

    def counting(db: Session, dormitory_ids: Any) -> Any:
        ids = list(dormitory_ids)
        calls.append(ids)
        return original(db, ids)

    monkeypatch.setattr(hostel_stays, "read_residence_events", counting)
    response = client.get(DASHBOARD_URL)
    assert response.status_code == 200, response.text
    assert len(calls) == 1, f"ожидалось одно чтение событий, было {len(calls)}"
    assert sorted(calls[0]) == sorted(item["dormitory_id"] for item in fixture)


def test_columns_are_read_once_for_all_dormitories(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Столбцы всех общежитий читаются одним `SELECT` на дашборд.

    Раньше `columns_for` давал отдельный запрос на пару (общежитие, таблица):
    12 общежитий × 3 таблицы = 36 запросов `table_columns` (#291).
    """
    fixture = prepare(client, db_session)
    calls: list[list[int]] = []
    original = table_data.columns_for_dormitories

    def counting(db: Session, dormitory_ids: Any) -> Any:
        ids = list(dormitory_ids)
        calls.append(ids)
        return original(db, ids)

    monkeypatch.setattr(table_data, "columns_for_dormitories", counting)
    response = client.get(DASHBOARD_URL)
    assert response.status_code == 200, response.text
    assert len(calls) == 1, f"ожидалось одно чтение столбцов, было {len(calls)}"
    assert sorted(calls[0]) == sorted(item["dormitory_id"] for item in fixture)


def test_future_to_date_does_not_change_snapshot_blocks(
    client: TestClient, db_session: Session
) -> None:
    """Будущий `to_date` не подмешивает дни в снимок и обычные блоки.

    Отчёт теперь считается за `from..to_date`, а не за `from..snapshot_date`.
    Значения привязаны к датам, поэтому ответ на дашборд с будущим концом
    периода обязан совпасть с ответом, где конец — сегодня. Сводного блока в
    фикстуре нет, поэтому `average`/`last` здесь не проверяются: их период
    задаёт сам сводный блок, и это отдельный тест ниже.
    """
    prepare(client, db_session)
    up_to_today = client.get("/api/dashboard?from=2026-10-01&to=2026-10-09")
    with_future = client.get("/api/dashboard?from=2026-10-01&to=2026-10-20")
    assert up_to_today.status_code == 200, up_to_today.text
    assert with_future.status_code == 200, with_future.text
    assert with_future.json() == up_to_today.json()
