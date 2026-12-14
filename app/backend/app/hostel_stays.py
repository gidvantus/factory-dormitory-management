"""Дневная численность по выбранным датам и истории строк проживания."""

from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import cached_property
from typing import Any
from typing import cast as type_cast

from fastapi import HTTPException
from sqlalchemy import String, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session

from app import read_cache
from app.hostel_resident_fields import BUILTIN_FIELDS, field_key, fingerprint
from app.models.custom_tab import CustomTabEntry
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.personnel import EmployeeEvent
from app.models.resident import Resident
from app.models.table_column import ArchiveEntry, TableColumn
from app.personnel import CANCELLED_SETTLEMENT_EVENT, RESIDENT_OUTFLOW_TITLE
from app.schemas.hostel import HostelTableLink, StayDateSource
from app.section_state import require_section
from app.table_data import record_value

DATE_TABLES = frozenset({"residents", "inflow", "outflow", "archive"})
CANCELLED_DEPARTURE_EVENT = "departure_cancelled"
_BUILTIN_INDEX = {key: index for index, key in enumerate(BUILTIN_FIELDS)}
_BUILTIN_KEYS = frozenset(BUILTIN_FIELDS)

# Снимок проживания без ORM и без скопированного словаря полей:
# (день, хостел, значения builtin-полей по порядку BUILTIN_FIELDS, custom_values).
_Snapshot = tuple[date, int | None, tuple[Any, ...], dict[str, Any] | None]
ResidentRow = tuple[
    int,
    str | None,
    int | None,
    dict[str, Any] | None,
    datetime,
    tuple[Any, ...],
]


def _clean_custom(custom: dict[str, Any] | None) -> dict[str, Any] | None:
    """`custom_values` в той же форме, что у прежнего `resident_fields`.

    Ключи, совпадающие с builtin-полями, в прежнем словаре перекрывались
    builtin-значениями; здесь они отбрасываются, чтобы сравнение снимков
    осталось тем же.
    """
    if not custom:
        return None
    if any(key in _BUILTIN_KEYS for key in custom):
        return {key: value for key, value in custom.items() if key not in _BUILTIN_KEYS}
    return custom


def _matches_filter(value: Any, wanted: str | None, wanted_raw: Any) -> bool:
    if value is None or (isinstance(value, str) and not value.strip()):
        return False
    if wanted is None:
        return True
    if isinstance(value, str) and isinstance(wanted_raw, str):
        return value == wanted_raw
    return fingerprint(value) == wanted


def stay_date_column(db: Session, dormitory_id: int, source: StayDateSource) -> TableColumn:
    key = source.table_key
    if key.startswith("custom_"):
        tab = read_cache.custom_tab(db, dormitory_id, int(key.removeprefix("custom_")))
        if tab.options.get("data_source") == "arrival_plan":
            raise HTTPException(422, "Для периода проживания нужна таблица с записями сотрудников")
    elif key in DATE_TABLES:
        require_section(db, dormitory_id, key)
    else:
        raise HTTPException(422, "Для периода проживания нужна таблица с записями сотрудников")
    column = read_cache.column(db, dormitory_id, key, source.column_id)
    if column.archived or column.kind != "date":
        raise HTTPException(422, "Для периода проживания выберите действующий столбец типа «Дата»")
    return column


def validate_stay_sources(
    db: Session, dormitory_id: int, link: HostelTableLink
) -> tuple[TableColumn, TableColumn]:
    require_section(db, dormitory_id, "residents")
    assert link.stay_start is not None and link.stay_end is not None
    return (
        stay_date_column(db, dormitory_id, link.stay_start),
        stay_date_column(db, dormitory_id, link.stay_end),
    )


def as_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None


@dataclass(slots=True, frozen=True)
class ResidenceEvent:
    """Лёгкое событие проживания: только колонки, нужные расчёту вахт.

    ORM-объект `EmployeeEvent` в горячем пути не создаётся: на 17 тыс. событий
    гидратация и identity map стоили дороже самого расчёта (#394).
    """

    id: int
    employee_id: str
    dormitory_id: int | None
    kind: str
    source_table: str | None
    source_id: int | None
    title: str
    happened_on: date
    snapshot: dict[str, Any]
    actor_id: int | None
    created_at: datetime


@dataclass(slots=True)
class Residence:
    id: int
    employee: str
    # Порядок снимков соответствует порядку сохранения изменений.
    snapshots: list[_Snapshot] = field(default_factory=list)
    removed_on: date | None = None
    departure_inclusive: bool = False
    transfer_settled_on: date | None = None

    def record(
        self,
        day: date,
        hostel: int | None,
        builtin: tuple[Any, ...],
        custom: dict[str, Any] | None,
    ) -> None:
        if self.snapshots:
            last = self.snapshots[-1]
            if last[1] == hostel and last[2] == builtin and last[3] == custom:
                return
            if day < last[0]:
                day = last[0]
            if day == last[0]:
                self.snapshots[-1] = (day, hostel, builtin, custom)
                return
        self.snapshots.append((day, hostel, builtin, custom))


def read_residence_events(
    db: Session, dormitory_ids: "Iterable[int]"
) -> dict[int, list[ResidenceEvent]]:
    """События проживания и удаления оттока по набору общежитий одним `SELECT`.

    Отменённые заселения отсекаются тем же подзапросом, что и раньше: берётся
    событие отмены с максимальным `id` для `source_id`. Порядок событий — `id`,
    как требовал `read_residences`. Общежитие без событий получает пустой
    список. Читаются колонки, а не ORM-сущности: снимок JSON нужен, а
    гидратация и identity map — нет (#394).
    """
    ids = list(dict.fromkeys(dormitory_ids))
    grouped: dict[int, list[ResidenceEvent]] = {item: [] for item in ids}
    if not ids:
        return grouped
    cancelled = (
        select(EmployeeEvent.source_id, func.max(EmployeeEvent.id).label("event_id"))
        .where(
            EmployeeEvent.source_table == "residents",
            EmployeeEvent.kind == CANCELLED_SETTLEMENT_EVENT,
        )
        .group_by(EmployeeEvent.source_id)
        .subquery()
    )
    # `title`, `actor_id` и `created_at` нужны только событиям оттока и
    # завершения проживания (`outflow_links`, отмена заселения). Для остальных
    # событий они не читаются из базы и не тащат разбор даты-времени на каждую
    # из 17 тыс. строк (#394).
    needs_extra = or_(EmployeeEvent.kind == "outflow", EmployeeEvent.source_table == "outflow")
    statement = (
        select(
            EmployeeEvent.id,
            EmployeeEvent.employee_id,
            EmployeeEvent.dormitory_id,
            EmployeeEvent.kind,
            EmployeeEvent.source_table,
            EmployeeEvent.source_id,
            EmployeeEvent.happened_on,
            EmployeeEvent.snapshot,
            case((needs_extra, EmployeeEvent.title), else_=None).label("title"),
            case((needs_extra, EmployeeEvent.actor_id), else_=None).label("actor_id"),
            case((needs_extra, cast(EmployeeEvent.created_at, String)), else_=None).label(
                "created_at"
            ),
        )
        .outerjoin(cancelled, cancelled.c.source_id == EmployeeEvent.source_id)
        .where(
            EmployeeEvent.dormitory_id.in_(ids),
            EmployeeEvent.source_id.is_not(None),
            or_(
                and_(
                    EmployeeEvent.source_table == "residents",
                    or_(cancelled.c.event_id.is_(None), EmployeeEvent.id > cancelled.c.event_id),
                ),
                and_(
                    EmployeeEvent.source_table == "outflow",
                    EmployeeEvent.kind.in_(("outflow", "deleted", CANCELLED_DEPARTURE_EVENT)),
                ),
            ),
        )
        .order_by(EmployeeEvent.id)
    )
    # В PostgreSQL компилируем в текст и идём через `exec_driver_sql`: построчный
    # ORM-результат SQLAlchemy на 17 тыс. строк сам по себе стоил сотни
    # миллисекунд CPU (#394). SQLite (юнит-прогон) оставляет обычный путь с
    # обработчиками типов JSON/Date.
    db.flush()
    bind = db.get_bind()
    rows: Iterable[Any]
    if bind.dialect.name == "postgresql":
        sql = str(
            statement.compile(
                dialect=bind.dialect,
                compile_kwargs={"literal_binds": True},
            )
        )
        rows = db.connection().exec_driver_sql(sql)
    else:
        rows = db.execute(statement)
    for raw in rows:
        row = type_cast("tuple[Any, ...]", raw)
        (
            event_id,
            employee_id,
            dormitory_id,
            kind,
            source_table,
            source_id,
            happened_on,
            snapshot,
            title,
            actor_id,
            created_at,
        ) = row
        if dormitory_id is None:
            continue
        created: datetime | None = None
        if created_at is not None:
            created = (
                created_at
                if isinstance(created_at, datetime)
                else datetime.fromisoformat(str(created_at))
            )
        grouped[dormitory_id].append(
            ResidenceEvent(
                event_id,
                employee_id,
                dormitory_id,
                kind,
                source_table,
                source_id,
                title or "",
                happened_on,
                snapshot,
                actor_id,
                created or datetime.min,
            )
        )
    return grouped


def read_resident_rows(db: Session, dormitory_ids: "Iterable[int]") -> dict[int, list[ResidentRow]]:
    """Текущие проживающие по набору общежитий колонками, без ORM-объектов.

    Порядок внутри общежития — `id`, как у `read_cache.records`: от него зависит
    порядок снимков при первом появлении проживания в событиях.
    """
    ids = list(dict.fromkeys(dormitory_ids))
    grouped: dict[int, list[ResidentRow]] = {item: [] for item in ids}
    if not ids:
        return grouped
    builtin = [getattr(Resident, key) for key in BUILTIN_FIELDS]
    statement = (
        select(
            Resident.dormitory_id,
            Resident.id,
            Resident.employee_id,
            Resident.hostel_id,
            Resident.custom_values,
            Resident.created_at,
            *builtin,
        )
        .where(Resident.dormitory_id.in_(ids))
        .order_by(Resident.dormitory_id, Resident.id)
    )
    db.flush()
    bind = db.get_bind()
    rows: Iterable[Any]
    if bind.dialect.name == "postgresql":
        sql = str(
            statement.compile(
                dialect=bind.dialect,
                compile_kwargs={"literal_binds": True},
            )
        )
        rows = db.connection().exec_driver_sql(sql)
    else:
        rows = db.execute(statement)
    for raw in rows:
        row = type_cast("tuple[Any, ...]", raw)
        grouped[row[0]].append(
            (
                row[1],
                row[2],
                row[3],
                row[4],
                row[5],
                tuple(row[6:]),
            )
        )
    return grouped


def outflow_links(events: list[ResidenceEvent]) -> dict[int, int]:
    """Связь созданной переносом строки оттока с исходным проживанием."""
    cancelled = {
        event.source_id
        for event in events
        if event.source_table == "outflow" and event.kind == CANCELLED_DEPARTURE_EVENT
    }
    transfers: dict[int, ResidenceEvent] = {}
    residence_by_outflow: dict[int, int] = {}
    for event in events:
        if event.source_id is None:
            continue
        if event.source_table == "residents" and event.kind == "outflow":
            if event.title == RESIDENT_OUTFLOW_TITLE:
                transfers[event.id] = event
        elif (
            event.source_table == "outflow"
            and event.kind == "outflow"
            and event.source_id not in cancelled
        ):
            resident_id = event.snapshot.get("source_resident_id")
            evicted_ids = event.snapshot.get("evicted_resident_ids")
            if resident_id is None and isinstance(evicted_ids, list) and len(evicted_ids) == 1:
                resident_id = evicted_ids[0]
            if isinstance(resident_id, int):
                residence_by_outflow[event.source_id] = resident_id
            elif (
                (transfer := transfers.get(event.id - 1)) is not None
                and transfer.source_id is not None
                and transfer.dormitory_id == event.dormitory_id
                and transfer.employee_id == event.employee_id
                and transfer.actor_id == event.actor_id
                and transfer.created_at == event.created_at
            ):
                # У старых переносов два последовательных события одной транзакции.
                residence_by_outflow[event.source_id] = transfer.source_id
    return residence_by_outflow


def read_residences(
    db: Session,
    dormitory_id: int,
    roots: dict[str, str],
    today: date,
    events: list[ResidenceEvent],
) -> dict[int, Residence]:
    residences: dict[int, Residence] = {}
    for event in events:
        if (
            event.source_table != "residents"
            or "hostel_id" not in event.snapshot
            or event.source_id is None
        ):
            continue
        entry = residences.get(event.source_id)
        if entry is None:
            entry = Residence(event.source_id, roots.get(event.employee_id, event.employee_id))
            residences[event.source_id] = entry
        snapshot = event.snapshot
        get = snapshot.get
        entry.record(
            event.happened_on,
            snapshot["hostel_id"],
            (
                get("gender"),
                get("personnel_number"),
                get("full_name"),
                get("shift_start"),
                get("shift_count"),
                get("shift_end"),
                get("phone"),
                get("medical_book"),
                get("notes"),
            ),
            _clean_custom(get("custom_values")),
        )
        if snapshot.get("transfer_settlement") is True:
            entry.transfer_settled_on = event.happened_on
        entry.departure_inclusive = (
            event.kind == "outflow" and snapshot.get("departure_inclusive") is True
        )
        if entry.departure_inclusive:
            entry.removed_on = event.happened_on + timedelta(days=1)
        else:
            entry.removed_on = event.happened_on if event.kind in ("deleted", "transfer") else None
    for (
        row_id,
        employee_id,
        hostel_id,
        custom_values,
        created_at,
        raw_builtin,
    ) in read_cache.resident_rows(db, dormitory_id):
        if employee_id is None:
            continue
        entry = residences.get(row_id)
        if entry is None:
            entry = Residence(row_id, roots.get(employee_id, employee_id))
            residences[row_id] = entry
        shift_start, shift_end = raw_builtin[3], raw_builtin[5]
        builtin = (
            raw_builtin[0],
            raw_builtin[1],
            raw_builtin[2],
            shift_start.isoformat() if isinstance(shift_start, date) else shift_start,
            raw_builtin[4],
            shift_end.isoformat() if isinstance(shift_end, date) else shift_end,
            raw_builtin[6],
            raw_builtin[7],
            raw_builtin[8],
        )
        entry.record(
            today if entry.snapshots else created_at.date(),
            hostel_id,
            builtin,
            _clean_custom(custom_values),
        )
        entry.removed_on = None
        entry.departure_inclusive = False
    return residences


@dataclass
class StayDates:
    by_residence: dict[int, date] = field(default_factory=dict)
    by_employee: dict[str, set[date]] = field(default_factory=lambda: defaultdict(set))


class StayData:
    def __init__(self, db: Session, dormitory_id: int, today: date) -> None:
        self.db = db
        self.dormitory_id = dormitory_id
        self.today = today
        self.roots = read_cache.roots(db)
        self.events = read_cache.residence_events(db, dormitory_id)
        self.residences = read_residences(db, dormitory_id, self.roots, today, self.events)
        self.dates: dict[tuple[int, bool], StayDates] = {}

    @cached_property
    def outflow_residences(self) -> dict[int, int]:
        return outflow_links(self.events)

    @cached_property
    def deleted_outflows(self) -> dict[int, dict[str, Any]]:
        return {
            self.outflow_residences[event.source_id]: event.snapshot
            for event in self.events
            if event.source_table == "outflow"
            and event.kind == "deleted"
            and event.source_id is not None
            and event.source_id in self.outflow_residences
        }

    @cached_property
    def residences_by_employee(self) -> dict[str, list[Residence]]:
        """Проживания по сотруднику, упорядоченные один раз на запрос.

        Раньше `counts` для каждой связи заново группировал и сортировал все
        проживания общежития; порядок от связи не зависит (#394).
        """
        grouped: dict[str, list[Residence]] = defaultdict(list)
        for residence in self.residences.values():
            grouped[residence.employee].append(residence)
        for items in grouped.values():
            items.sort(key=lambda item: (item.snapshots[0][0], item.id))
        return grouped

    def date_values(self, column: TableColumn, *, beginning: bool) -> StayDates:
        key = column.id, beginning
        if key in self.dates:
            return self.dates[key]
        dates = StayDates()
        if column.table_key == "residents":
            value_key = field_key(column)
            value_index = _BUILTIN_INDEX.get(value_key)
            for residence in self.residences.values():
                last_snapshot = residence.snapshots[-1]
                if value_index is not None:
                    value = last_snapshot[2][value_index]
                else:
                    custom = last_snapshot[3]
                    value = custom.get(value_key) if custom is not None else None
                if day := as_date(value):
                    dates.by_residence[residence.id] = day
        else:
            for row in read_cache.records(self.db, self.dormitory_id, column.table_key):
                if (
                    not isinstance(
                        row, (PersonnelInflow, PersonnelOutflow, ArchiveEntry, CustomTabEntry)
                    )
                    or not row.employee_id
                    or (isinstance(row, PersonnelInflow) and row.processed_as == "outflow")
                    or (
                        isinstance(row, PersonnelInflow)
                        and not row.processed_as
                        and (row.resident_values or {}).get("settlement_cancelled")
                    )
                ):
                    continue
                if (
                    beginning
                    and isinstance(row, PersonnelInflow)
                    and (row.resident_values or {}).get("transfer")
                ):
                    # Ожидающий перевод ещё не открывает проживание.
                    if row.processed_as != "residents":
                        continue
                    day = row.settlement_date
                else:
                    day = as_date(record_value(row, column))
                if day is None:
                    continue
                if (
                    beginning
                    and isinstance(row, PersonnelInflow)
                    and row.processed_as == "residents"
                ):
                    if row.processed_row_id in self.residences:
                        assert row.processed_row_id is not None
                        dates.by_residence[row.processed_row_id] = day
                    continue
                if not beginning and isinstance(row, PersonnelOutflow):
                    resident_id = self.outflow_residences.get(row.id)
                    linked_residence = (
                        self.residences.get(resident_id) if resident_id is not None else None
                    )
                    if linked_residence is not None and linked_residence.departure_inclusive:
                        dates.by_residence[linked_residence.id] = (
                            day + timedelta(days=1) if day == row.departure_date else day
                        )
                        continue
                employee = self.roots.get(row.employee_id, row.employee_id)
                dates.by_employee[employee].add(day)
            if column.table_key == "outflow" and not beginning:
                for resident_id, snapshot in self.deleted_outflows.items():
                    value = (
                        snapshot.get(column.builtin_key)
                        if column.builtin_key
                        else (snapshot.get("custom_values") or {}).get(str(column.id))
                    )
                    if day := as_date(value):
                        linked_residence = self.residences.get(resident_id)
                        if (
                            linked_residence is not None
                            and linked_residence.departure_inclusive
                            and day == as_date(snapshot.get("departure_date"))
                        ):
                            day += timedelta(days=1)
                        dates.by_residence[resident_id] = day
        self.dates[key] = dates
        return dates

    def counts(self, link: HostelTableLink, days: list[date]) -> dict[tuple[int, date], int]:
        start_column, end_column = validate_stay_sources(self.db, self.dormitory_id, link)
        day_zero, last_day = days[0], days[-1]
        starts = self.date_values(start_column, beginning=True)
        ends = self.date_values(end_column, beginning=False)
        column = read_cache.column(self.db, self.dormitory_id, "residents", link.column_id)
        value_key = field_key(column)
        value_index = _BUILTIN_INDEX.get(value_key)
        wanted_raw = link.value if link.operator == "equals" else None
        wanted = fingerprint(wanted_raw) if link.operator == "equals" else None
        changes: dict[int, Counter[int]] = defaultdict(Counter)
        for employee, residences in self.residences_by_employee.items():
            available = set(starts.by_employee.get(employee, ()))
            periods: dict[date, Residence] = {}
            for residence in residences:
                first_day = starts.by_residence.get(residence.id)
                if first_day is None and available:
                    recorded = residence.snapshots[0][0]
                    first_day = min(available, key=lambda day: (abs((day - recorded).days), day))
                    available.remove(first_day)
                if first_day is not None:
                    # Дата из выбранного столбца может относиться к прежнему общежитию.
                    if residence.transfer_settled_on is not None:
                        first_day = max(first_day, residence.transfer_settled_on)
                    periods[first_day] = residence
            stop_days = sorted(ends.by_employee.get(employee, ()))
            ordered = sorted(periods)
            for index, first_day in enumerate(ordered):
                residence = periods[first_day]
                stop = bisect_left(stop_days, first_day)
                limits = [last_day.toordinal() + 1]
                departure = ends.by_residence.get(residence.id)
                if departure is None and stop < len(stop_days):
                    departure = stop_days[stop]
                if departure is not None:
                    limits.append(departure.toordinal())
                if residence.removed_on is not None:
                    limits.append(residence.removed_on.toordinal())
                if index + 1 < len(ordered):
                    limits.append(ordered[index + 1].toordinal())
                self.add_residence(
                    changes,
                    residence,
                    max(first_day, day_zero).toordinal(),
                    min(limits),
                    value_index,
                    value_key,
                    wanted,
                    wanted_raw,
                )
        result = {}
        for hostel_id, deltas in changes.items():
            count = 0
            for day in days:
                count += deltas[day.toordinal()]
                result[hostel_id, day] = count
        return result

    @staticmethod
    def add_residence(
        changes: dict[int, Counter[int]],
        residence: Residence,
        start: int,
        end: int,
        value_index: int | None,
        value_key: str,
        wanted: str | None,
        wanted_raw: Any,
    ) -> None:
        snapshots = residence.snapshots
        # Первое назначение хостела распространяется на выбранную дату заселения.
        assigned = next((index for index, snapshot in enumerate(snapshots) if snapshot[1]), None)
        if assigned is None:
            return
        for index in range(assigned, len(snapshots)):
            snapshot = snapshots[index]
            hostel = snapshot[1]
            left = start if index == assigned else max(start, snapshot[0].toordinal())
            right = (
                min(end, snapshots[index + 1][0].toordinal()) if index + 1 < len(snapshots) else end
            )
            if not hostel or left >= right:
                continue
            if value_index is not None:
                value = snapshot[2][value_index]
            else:
                custom = snapshot[3]
                value = custom.get(value_key) if custom is not None else None
            if _matches_filter(value, wanted, wanted_raw):
                changes[hostel][left] += 1
                changes[hostel][right] -= 1
