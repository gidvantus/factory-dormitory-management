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

from app import read_cache
from app.hostel_rows import PlaceDay, aggregate_place_metric, aggregate_place_metrics
from app.models.dormitory import Dormitory
from app.models.organization import Organization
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


def test_broken_place_group_keeps_healthy_group(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ошибка одной группы размещения не обнуляет строки здоровой группы (#320)."""
    hostels = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
    monkeypatch.setattr("app.read_cache.hostels", lambda *_args: hostels)
    start = date(2026, 1, 1)
    end = date(2026, 1, 2)

    def place_days(db: Session, group: Any, from_date: date, to_date: date) -> Any:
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
