"""Эквивалентность индекса связанных строк прежнему полному проходу (#291).

`linked_counts` больше не пересканирует записи таблицы на каждую связанную
строку отчёта: индекс `значение -> день -> count` строится один раз на пару
(столбец значения, столбец даты, хостел). Здесь сравниваются старый проход и
новый индекс на одних и тех же данных — включая `fill`, `custom_values`,
`hostel_id` и `not_empty`. Тест ловит любую смену семантики, а не только ошибку
в счётчике.
"""

from datetime import UTC, date, datetime
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app import read_cache, table_data
from app.models.custom_tab import CustomTab, CustomTabEntry
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel
from app.models.organization import Organization
from app.models.resident import Resident
from app.models.table_column import TableColumn
from app.schemas.table_column import ReportLink
from app.table_data import ensure_columns, linked_counts, validate_link

START = date(2026, 10, 1)
END = date(2026, 10, 31)


class FakeFillResolver:
    """Значение связанной ячейки — из `custom_values`, без чтения источника."""

    def __init__(self, _db: Session, _dormitory_id: int) -> None:
        pass

    def value(self, row: Any, _column: TableColumn) -> Any:
        return row.custom_values.get("computed")


def legacy_counts(
    db: Session,
    dormitory_id: int,
    link: ReportLink,
    records: list[Any],
    start: date,
    end: date,
    *,
    hostel_id: int | None = None,
) -> dict[date, int]:
    """Прежний полный проход по записям — эталон для нового индекса."""
    validated = validate_link(db, dormitory_id, link)
    assert isinstance(validated, ReportLink)
    link = validated
    column = read_cache.column(db, dormitory_id, link.table_key, link.column_id)
    date_column = (
        read_cache.column(db, dormitory_id, link.table_key, link.date_column_id)
        if link.date_column_id is not None
        else None
    )
    counts: dict[date, int] = {}
    from app.cell_fill import FillResolver as LegacyFillResolver

    resolver = (
        LegacyFillResolver(db, dormitory_id)
        if column.fill or (date_column and date_column.fill)
        else None
    )
    for row in records:
        if hostel_id is not None and (not isinstance(row, Resident) or row.hostel_id != hostel_id):
            continue
        source_value = table_data.record_value(row, column, resolver)
        if link.operator == "not_empty":
            if source_value is None or (isinstance(source_value, str) and not source_value.strip()):
                continue
        elif source_value != link.value:
            continue
        if date_column:
            value = table_data.record_value(row, date_column, resolver)
            if not value:
                continue
            day = date.fromisoformat(value)
        else:
            created = row.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            day = created.astimezone(table_data.ZoneInfo("Europe/Moscow")).date()
        if start <= day <= end:
            counts[day] = counts.get(day, 0) + 1
    return counts


@pytest.fixture
def custom_table(db_session: Session) -> dict[str, Any]:
    """Ручная таблица с `fill`, `custom_values` и столбцом даты."""
    organization = Organization(name="Индекс")
    db_session.add(organization)
    db_session.flush()
    dorm = Dormitory(name="Индекс", client_name="Клиент", organization_id=organization.id)
    db_session.add(dorm)
    db_session.flush()
    tab = CustomTab(dormitory_id=dorm.id, name="Ручная", table_created=True, is_active=True)
    db_session.add(tab)
    db_session.flush()
    value_column = TableColumn(
        dormitory_id=dorm.id,
        table_key=tab.table_key,
        name="Значение",
        kind="text",
        position=0,
        options=[],
        # Ветка `fill` обязана остаться той же, что и в полном проходе.
        fill={"mode": "lookup", "source": "personnel", "field": "full_name"},
    )
    date_column = TableColumn(
        dormitory_id=dorm.id,
        table_key=tab.table_key,
        name="Дата",
        kind="date",
        position=1,
        options=[],
    )
    db_session.add_all([value_column, date_column])
    db_session.flush()
    values = [("M", 1), ("F", 2), ("M", 2), ("M", 3), ("", 4), ("F", 5)]
    for index, (computed, day) in enumerate(values):
        db_session.add(
            CustomTabEntry(
                dormitory_id=dorm.id,
                tab_id=tab.id,
                created_at=datetime(2026, 10, 10 + index, 12, tzinfo=UTC),
                custom_values={
                    "computed": computed,
                    str(date_column.id): date(2026, 10, day).isoformat(),
                },
            )
        )
    db_session.commit()
    return {
        "dormitory_id": dorm.id,
        "table_key": tab.table_key,
        "value_column_id": value_column.id,
        "date_column_id": date_column.id,
    }


def test_index_matches_full_scan_for_fill_and_several_links(
    db_session: Session, custom_table: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Индекс `fill` совпадает с проходом и строится один раз на несколько связей."""
    monkeypatch.setattr("app.cell_fill.FillResolver", FakeFillResolver)
    records = read_cache.records(
        db_session, custom_table["dormitory_id"], custom_table["table_key"]
    )
    links = [
        ReportLink(
            table_key=custom_table["table_key"],
            column_id=custom_table["value_column_id"],
            operator="equals",
            value="M",
            date_column_id=custom_table["date_column_id"],
        ),
        ReportLink(
            table_key=custom_table["table_key"],
            column_id=custom_table["value_column_id"],
            operator="equals",
            value="F",
            date_column_id=custom_table["date_column_id"],
        ),
        ReportLink(
            table_key=custom_table["table_key"],
            column_id=custom_table["value_column_id"],
            operator="not_empty",
            date_column_id=custom_table["date_column_id"],
        ),
    ]
    built: list[int] = []
    original = table_data.build_link_count_index

    def counting(*args: Any, **kwargs: Any) -> Any:
        built.append(1)
        return original(*args, **kwargs)

    # `read_cache` импортирует сборщик индекса из модуля при вызове.
    monkeypatch.setattr(table_data, "build_link_count_index", counting)
    for link in links:
        expected = legacy_counts(
            db_session, custom_table["dormitory_id"], link, records, START, END
        )
        actual = linked_counts(db_session, custom_table["dormitory_id"], link, records, START, END)
        assert actual == expected
    assert len(built) == 1, f"индекс строился {len(built)} раз вместо одного"


def test_index_keeps_hostel_filter_and_created_at_day(db_session: Session) -> None:
    """Индекс сохраняет фильтр хостела и день по `created_at`."""
    organization = Organization(name="Индекс проживания")
    db_session.add(organization)
    db_session.flush()
    dorm = Dormitory(
        name="Индекс проживания", client_name="Клиент", organization_id=organization.id
    )
    db_session.add(dorm)
    db_session.flush()
    first = Hostel(dormitory_id=dorm.id, name="Корпус 1", active_from_month=date(2026, 1, 1))
    second = Hostel(dormitory_id=dorm.id, name="Корпус 2", active_from_month=date(2026, 1, 1))
    db_session.add_all([first, second])
    db_session.flush()
    columns = {
        column.builtin_key: column for column in ensure_columns(db_session, dorm.id, "residents")
    }
    gender = columns["gender"]
    db_session.add_all(
        [
            Resident(
                dormitory_id=dorm.id,
                gender="М",
                hostel_id=first.id,
                created_at=datetime(2026, 10, 2, 12, tzinfo=UTC),
            ),
            Resident(
                dormitory_id=dorm.id,
                gender="Ж",
                hostel_id=first.id,
                created_at=datetime(2026, 10, 3, 12, tzinfo=UTC),
            ),
            Resident(
                dormitory_id=dorm.id,
                gender="М",
                hostel_id=second.id,
                created_at=datetime(2026, 10, 4, 12, tzinfo=UTC),
            ),
            Resident(
                dormitory_id=dorm.id,
                gender=None,
                hostel_id=second.id,
                created_at=datetime(2026, 10, 5, 12, tzinfo=UTC),
            ),
        ]
    )
    db_session.commit()
    records = read_cache.records(db_session, dorm.id, "residents")
    link = ReportLink(table_key="residents", column_id=gender.id, operator="equals", value="М")
    empty = ReportLink(table_key="residents", column_id=gender.id, operator="not_empty", value=None)
    for hostel_id in (None, first.id, second.id):
        for item in (link, empty):
            expected = legacy_counts(
                db_session, dorm.id, item, records, START, END, hostel_id=hostel_id
            )
            actual = linked_counts(
                db_session, dorm.id, item, records, START, END, hostel_id=hostel_id
            )
            assert actual == expected
