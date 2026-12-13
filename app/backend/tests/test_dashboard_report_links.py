"""Подэтапы `report_links` и кэши связей (#320).

Замер на форме прода показывает, какая часть `report_links` сколько стоит;
здесь закреплены сами кэши и объединённая агрегация размещения, чтобы
оптимизация не меняла значения связей.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app import hostel_rows, read_cache
from app.hostel_rows import (
    DEFAULT_ROWS,
    PlaceDay,
    aggregate_place_metric,
    aggregate_place_metrics,
    read_place_days,
)
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel, HostelCell
from app.models.organization import Organization
from app.schemas.hostel import HostelRow
from app.schemas.table_column import PlaceReportLink, ReportLink
from app.table_data import ensure_columns, linked_place_values_bulk, validate_link


def test_aggregate_place_metrics_matches_single_metric_calls() -> None:
    entries = {
        (1, date(2026, 1, 1)): PlaceDay(
            values={"a": Decimal(2), "b": Decimal(3)},
            percent_rows=frozenset({"a"}),
        ),
        (1, date(2026, 1, 2)): PlaceDay(values={"a": Decimal(5)}),
        (2, date(2026, 1, 1)): PlaceDay(values={"b": Decimal(7)}, errors={"a": "нет"}),
        (2, date(2026, 1, 2)): PlaceDay(errors={"b": "нет"}),
    }
    combined = aggregate_place_metrics(entries, ("a", "b"))
    assert combined["a"] == aggregate_place_metric(entries, "a")
    assert combined["b"] == aggregate_place_metric(entries, "b")
    # Порядок метрик в наборе не меняет суммы и проценты.
    assert aggregate_place_metrics(entries, {"b", "a"}) == combined


def _place_hostel(db: Session, day: date, *, stay_row: bool = True) -> Hostel:
    organization = Organization(name="Размещение: замыкание")
    db.add(organization)
    db.flush()
    dormitory = Dormitory(organization_id=organization.id, name="Общежитие", client_name="Клиент")
    db.add(dormitory)
    db.flush()
    layout = [row.model_dump() for row in DEFAULT_ROWS]
    if stay_row:
        stay = HostelRow(
            key="stay_total",
            name="Проживает по датам",
            link={
                "table_key": "residents",
                "column_id": 1,
                "operator": "not_empty",
                "scope": "hostel",
                "count_mode": "stay",
                "stay_start": {"table_key": "inflow", "column_id": 1},
                "stay_end": {"table_key": "outflow", "column_id": 1},
            },
        )
        layout.append(stay.model_dump())
    hostel = Hostel(
        dormitory_id=dormitory.id,
        name="Корпус",
        active_from_month=day.replace(day=1),
        occupancy_since=date(2027, 1, 1),
        resident_fields_since=date(2027, 1, 1),
        layouts={day.replace(day=1).isoformat(): layout},
    )
    db.add(hostel)
    db.flush()
    db.add_all(
        [
            HostelCell(hostel_id=hostel.id, report_date=day, field="residents_m", value=3),
            HostelCell(hostel_id=hostel.id, report_date=day, field="residents_f", value=2),
            HostelCell(hostel_id=hostel.id, report_date=day, field="paid_m", value=10),
            HostelCell(hostel_id=hostel.id, report_date=day, field="paid_f", value=12),
        ]
    )
    db.commit()
    return hostel


def test_read_place_days_computes_only_the_requested_formula_closure(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Для одной метрики считается замыкание формул, а не вся раскладка (#376).

    В раскладке есть строка со связью «срок». Запрошена только `residents_total`,
    поэтому `StayData` не должен строиться вовсе: подменённый `stay_data` падает,
    если его всё-таки вызвали.
    """
    day = date(2026, 1, 1)
    hostel = _place_hostel(db_session, day)

    def unexpected_stay_data(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("StayData не нужен для метрики без связи «срок»")

    monkeypatch.setattr(read_cache, "stay_data", unexpected_stay_data)
    result = read_place_days(db_session, [hostel], day, day, metrics={"residents_total"})
    entry = result[(hostel.id, day)]
    # Замыкание: residents_total -> residents_m, residents_f. Остальные строки
    # раскладки (paid_*, free_*, stay_total) не вычисляются.
    assert entry.values == {
        "residents_m": Decimal(3),
        "residents_f": Decimal(2),
        "residents_total": Decimal(5),
    }
    assert entry.errors == {}


def test_place_days_merges_metrics_without_reloading_layout(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Дополнение набора метрик не перечитывает раскладку и не теряет прежнее (#376).

    Отчёт просит `free_total`, блок той же организации и периода — `residents_total`:
    ключ кэша `place_days` один, а метрики разные. Раскладка (ячейки, `layouts`,
    фильтры, загрузка) должна читаться один раз, а значения первой метрики —
    сохраниться после слияния.
    """
    day = date(2026, 1, 1)
    hostel = _place_hostel(db_session, day, stay_row=False)
    builds: list[int] = []
    original = hostel_rows.build_place_layout

    def counted(*args: Any, **kwargs: Any) -> Any:
        builds.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(hostel_rows, "build_place_layout", counted)
    first = read_cache.place_days(db_session, [hostel], day, day, {"free_total"})
    assert first[(hostel.id, day)].values["free_total"] == Decimal(22 - 5)

    merged = read_cache.place_days(db_session, [hostel], day, day, {"residents_total"})
    entry = merged[(hostel.id, day)]
    # Прежняя метрика сохранена, новая дописана, ошибок нет.
    assert entry.values["free_total"] == Decimal(22 - 5)
    assert entry.values["residents_total"] == Decimal(5)
    assert entry.errors == {}
    # Полная раскладка поверх частичного результата тоже остаётся корректной.
    everything = read_cache.place_days(db_session, [hostel], day, day)
    assert everything[(hostel.id, day)].values["residents_total"] == Decimal(5)
    assert everything[(hostel.id, day)].values["free_total"] == Decimal(22 - 5)
    # Раскладка прочитана один раз на три вызова с разными метриками.
    assert len(builds) == 1


def test_read_place_days_computes_all_rows_without_metrics(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Без `metrics` (экран хостела, блок) раскладка считается целиком."""
    day = date(2026, 1, 1)
    hostel = _place_hostel(db_session, day, stay_row=False)
    monkeypatch.setattr(
        read_cache,
        "stay_data",
        lambda *_args, **_kwargs: SimpleNamespace(
            counts=lambda link, days: {(hostel.id, item): 7 for item in days}
        ),
    )
    result = read_place_days(db_session, [hostel], day, day)
    entry = result[(hostel.id, day)]
    assert entry.values["residents_total"] == Decimal(5)
    assert entry.values["free_total"] == Decimal(22 - 5)


def test_broken_place_group_keeps_healthy_group(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ошибка одной группы размещения не обнуляет строки здоровой группы (#320)."""
    hostels = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
    monkeypatch.setattr("app.read_cache.hostels", lambda *_args: hostels)
    start = date(2026, 1, 1)
    end = date(2026, 1, 2)

    def place_days(
        db: Session,
        group: Any,
        from_date: date,
        to_date: date,
        metrics: Any = None,
    ) -> Any:
        if any(hostel.id == 2 for hostel in group):
            raise ValueError("Хостел не проходит схему")
        return {
            (1, from_date): PlaceDay(
                values={"residents_m": Decimal(3)},
                percent_rows=frozenset({"residents_m"}),
            )
        }

    monkeypatch.setattr("app.read_cache.place_days", place_days)
    links = {
        1: PlaceReportLink(table_key="places", hostel_id=1, metric="residents_m"),
        2: PlaceReportLink(table_key="places", hostel_id=2, metric="residents_m"),
        3: PlaceReportLink(table_key="places", metric="residents_m"),
    }
    values = linked_place_values_bulk(db_session, 1, links, start, end)
    # Здоровая группа считается, даже если соседняя сломана.
    assert values[1] == ({start: Decimal(3)}, {}, {start})
    # Сломанная группа даёт ошибку своих строк на каждый день, а не пустоту.
    assert values[2][0] == {}
    assert values[2][1] == {
        start: "Проверьте связь: Хостел не проходит схему",
        end: "Проверьте связь: Хостел не проходит схему",
    }
    # Группа «все хостелы» включает сломанный, поэтому тоже деградирует.
    assert values[3][0] == {}
    assert set(values[3][1]) == {start, end}


def test_arrival_counts_queries_once_per_dormitory_and_period(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[int, date, date]] = []

    def fake(db: Session, dormitory_id: int, start: date, end: date) -> dict[date, int]:
        calls.append((dormitory_id, start, end))
        return {start: 1}

    monkeypatch.setattr("app.arrival_plans.report_arrivals", fake)
    start = date(2026, 1, 1)
    end = date(2026, 1, 31)
    assert read_cache.arrival_counts(db_session, 1, start, end) == {start: 1}
    assert read_cache.arrival_counts(db_session, 1, start, end) == {start: 1}
    assert len(calls) == 1
    read_cache.arrival_counts(db_session, 1, start, end.replace(day=30))
    assert len(calls) == 2


def test_validate_link_is_checked_once_per_rule(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    organization = Organization(name="Связи")
    db_session.add(organization)
    db_session.flush()
    dormitory = Dormitory(name="Связи", client_name="Клиент", organization_id=organization.id)
    db_session.add(dormitory)
    db_session.flush()
    columns = {
        column.builtin_key: column
        for column in ensure_columns(db_session, dormitory.id, "residents")
    }
    link = ReportLink(
        table_key="residents",
        column_id=columns["gender"].id,
        operator="equals",
        value="М",
    )
    calls: list[str] = []

    def counting(db: Session, dormitory_id: int, item: Any) -> Any:
        calls.append(item.model_dump_json())
        return item

    monkeypatch.setattr("app.table_data._validate_link", counting)
    validate_link(db_session, dormitory.id, link)
    validate_link(db_session, dormitory.id, link)
    assert len(calls) == 1
