"""Выбор даты и фильтрация строк стандартных вкладок."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory
from app.models.table_column import TableColumn
from app.table_data import DEFAULT_COLUMNS, Record

PERIOD_TABLES = frozenset({"residents", "inflow", "outflow", "advance", "settlement", "archive"})
DEFAULT_DATE_COLUMNS = {
    "inflow": "settlement_date",
    "outflow": "departure_date",
    "settlement": "settlement_date",
}


class PeriodFilter(BaseModel):
    source: Literal["none", "created", "column"] = "none"
    column_id: int | None = None
    include_undated: bool = False


class PeriodFilterInput(PeriodFilter):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def check_source(self) -> "PeriodFilterInput":
        if (self.source == "column" and not self.column_id) or (
            self.source != "column" and self.column_id is not None
        ):
            raise ValueError("Выберите столбец с датой")
        return self


class PeriodFilterView(PeriodFilter):
    column_name: str | None = None


def remap_period_filter(
    saved: dict[str, int | str | bool | None], columns: dict[int, int]
) -> dict[str, int | str | bool | None]:
    config = PeriodFilter.model_validate(saved)
    if config.column_id is not None:
        new_id = columns.get(config.column_id)
        config = config.model_copy(update={"column_id": new_id}) if new_id else PeriodFilter()
    return config.model_dump()


def date_columns() -> Select[TableColumn]:
    return select(TableColumn).where(
        TableColumn.kind == "date",
        TableColumn.archived.is_(False),
    )


def period_filter_views(
    db: Session, dormitories: Sequence[Dormitory]
) -> dict[int, dict[str, PeriodFilterView]]:
    if not dormitories:
        return {}
    columns: dict[int, list[TableColumn]] = defaultdict(list)
    for col in db.scalars(
        date_columns().where(
            TableColumn.dormitory_id.in_([dorm.id for dorm in dormitories]),
            TableColumn.table_key.in_(PERIOD_TABLES),
        )
    ):
        columns[col.dormitory_id].append(col)
    return {dorm.id: describe_period_filters(dorm, columns[dorm.id]) for dorm in dormitories}


def describe_period_filters(
    dormitory: Dormitory, columns: list[TableColumn]
) -> dict[str, PeriodFilterView]:
    active = {(col.table_key, col.id): col for col in columns}
    builtin = {(col.table_key, col.builtin_key): col for col in active.values() if col.builtin_key}
    result: dict[str, PeriodFilterView] = {}
    for key in PERIOD_TABLES:
        raw = (dormitory.standard_period_filters or {}).get(key)
        if raw is not None:
            saved = PeriodFilter.model_validate(raw)
            if saved.source == "column":
                column = active.get((key, saved.column_id)) if saved.column_id else None
                result[key] = (
                    PeriodFilterView(**saved.model_dump(), column_name=column.name)
                    if column
                    else PeriodFilterView()
                )
            else:
                result[key] = PeriodFilterView(**saved.model_dump())
        elif key in DEFAULT_DATE_COLUMNS:
            field = DEFAULT_DATE_COLUMNS[key]
            column = builtin.get((key, field))
            result[key] = PeriodFilterView(
                source="column",
                column_id=column.id if column else None,
                column_name=(
                    column.name
                    if column
                    else next(
                        name
                        for builtin_key, name, _ in DEFAULT_COLUMNS[key]
                        if builtin_key == field
                    )
                ),
                include_undated=True,
            )
        else:
            result[key] = PeriodFilterView(source="created" if key == "archive" else "none")
    return result


def save_period_filters(
    db: Session,
    dormitory: Dormitory,
    filters: dict[str, PeriodFilterInput],
    column_mapping: dict[int, int],
) -> None:
    if not filters:
        return
    updated = dict(dormitory.standard_period_filters or {})
    for key, config in filters.items():
        if key not in PERIOD_TABLES or (config.source == "created" and key != "archive"):
            raise HTTPException(422, "Выберите таблицу для фильтра по дате")
        column_id = config.column_id
        if column_id is not None and column_id < 0:
            column_id = column_mapping.get(column_id)
        if (
            config.source == "column"
            and db.scalar(
                date_columns().where(
                    TableColumn.dormitory_id == dormitory.id,
                    TableColumn.table_key == key,
                    TableColumn.id == column_id,
                )
            )
            is None
        ):
            raise HTTPException(422, "Выберите действующий столбец типа «Дата» из этой вкладки")
        updated[key] = config.model_copy(update={"column_id": column_id}).model_dump()
    dormitory.standard_period_filters = updated


def filter_period[Row: Record](
    db: Session,
    dormitory: Dormitory,
    key: str,
    query: Select[Row],
    model: type[Row],
    start: date | None,
    end: date | None,
    *,
    required: bool = False,
) -> Select[Row]:
    if start is None and end is None and not required:
        return query
    if start is None or end is None or start > end or (end - start).days > 365:
        raise HTTPException(422, "Выберите период не длиннее года")

    raw = (dormitory.standard_period_filters or {}).get(key)
    if raw is None:
        if key in DEFAULT_DATE_COLUMNS:
            value = getattr(model, DEFAULT_DATE_COLUMNS[key])
            return query.where(or_(value.is_(None), value.between(start, end)))
        config = PeriodFilter(source="created" if key == "archive" else "none")
    else:
        config = PeriodFilter.model_validate(raw)
    if config.source == "none":
        return query
    if config.source == "created":
        zone = ZoneInfo("Europe/Moscow")
        created = model.created_at
        query = query.where(created >= datetime.combine(start, time.min, zone).astimezone(UTC))
        if end < date.max:
            tomorrow = datetime.combine(end + timedelta(days=1), time.min, zone).astimezone(UTC)
            query = query.where(created < tomorrow)
        return query

    column = db.scalar(
        date_columns().where(
            TableColumn.dormitory_id == dormitory.id,
            TableColumn.table_key == key,
            TableColumn.id == config.column_id,
        )
    )
    if column is None:
        return query
    if column.builtin_key:
        value = getattr(model, column.builtin_key)
        in_range = value.between(start, end)
        undated = value.is_(None)
    else:
        value = model.custom_values[str(column.id)].as_string()
        in_range = value.between(start.isoformat(), end.isoformat())
        undated = or_(value.is_(None), value == "")
    return query.where(or_(in_range, undated) if config.include_undated else in_range)
