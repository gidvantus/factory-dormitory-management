"""Дневная численность по выбранным датам и истории строк проживания."""

from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from functools import cached_property
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app import read_cache
from app.hostel_resident_fields import BUILTIN_FIELDS, field_key, fingerprint, resident_fields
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


@dataclass
class Residence:
    id: int
    employee: str
    # Порядок снимков соответствует порядку сохранения изменений.
    snapshots: list[tuple[date, int | None, dict[str, Any]]] = field(default_factory=list)
    removed_on: date | None = None

    def record(self, day: date, hostel: int | None, fields: dict[str, Any]) -> None:
        if self.snapshots and self.snapshots[-1][1:] == (hostel, fields):
            return
        if self.snapshots:
            day = max(day, self.snapshots[-1][0])
        snapshot = (day, hostel, fields)
        if self.snapshots and self.snapshots[-1][0] == day:
            self.snapshots[-1] = snapshot
        else:
            self.snapshots.append(snapshot)


def read_residence_events(
    db: Session, dormitory_ids: "Iterable[int]"
) -> dict[int, list[EmployeeEvent]]:
    """События проживания и удаления оттока по набору общежитий одним `SELECT`.

    Отменённые заселения отсекаются тем же подзапросом, что и раньше: берётся
    событие отмены с максимальным `id` для `source_id`. Порядок событий — `id`,
    как требовал `read_residences`. Общежитие без событий получает пустой
    список.
    """
    ids = list(dict.fromkeys(dormitory_ids))
    grouped: dict[int, list[EmployeeEvent]] = {item: [] for item in ids}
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
    for event in db.scalars(
        select(EmployeeEvent)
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
    ):
        if event.dormitory_id is None:
            continue
        grouped[event.dormitory_id].append(event)
    return grouped


def outflow_links(events: list[EmployeeEvent]) -> dict[int, int]:
    """Связь созданной переносом строки оттока с исходным проживанием."""
    cancelled = {
        event.source_id
        for event in events
        if event.source_table == "outflow" and event.kind == CANCELLED_DEPARTURE_EVENT
    }
    transfers: dict[int, EmployeeEvent] = {}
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
    events: list[EmployeeEvent],
) -> dict[int, Residence]:
    residences: dict[int, Residence] = {}
    for event in events:
        if (
            event.source_table != "residents"
            or "hostel_id" not in event.snapshot
            or event.source_id is None
        ):
            continue
        entry = residences.setdefault(
            event.source_id,
            Residence(event.source_id, roots.get(event.employee_id, event.employee_id)),
        )
        fields = resident_fields(
            (event.snapshot.get(key) for key in BUILTIN_FIELDS), event.snapshot.get("custom_values")
        )
        entry.record(event.happened_on, event.snapshot["hostel_id"], fields)
        entry.removed_on = event.happened_on if event.kind in ("deleted", "transfer") else None
    for row in read_cache.records(db, dormitory_id, "residents"):
        assert isinstance(row, Resident)
        if row.employee_id is None:
            continue
        entry = residences.setdefault(
            row.id, Residence(row.id, roots.get(row.employee_id, row.employee_id))
        )
        fields = resident_fields(
            (
                value.isoformat() if isinstance(value := getattr(row, key), date) else value
                for key in BUILTIN_FIELDS
            ),
            row.custom_values,
        )
        entry.record(today if entry.snapshots else row.created_at.date(), row.hostel_id, fields)
        entry.removed_on = None
    return residences


@dataclass
class StayDates:
    by_residence: dict[int, date] = field(default_factory=dict)
    by_employee: dict[str, set[date]] = field(default_factory=lambda: defaultdict(set))


def daily_counts(deltas: dict[int, Counter[int]], days: list[date]) -> dict[tuple[int, date], int]:
    """Развернуть дельты по хостелам в численность на каждый день периода."""
    result: dict[tuple[int, date], int] = {}
    for hostel_id, hostel_deltas in deltas.items():
        count = 0
        for day in days:
            count += hostel_deltas[day.toordinal()]
            result[hostel_id, day] = count
    return result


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
    def deleted_outflows(self) -> dict[int, dict[str, Any]]:
        links = outflow_links(self.events)
        return {
            links[event.source_id]: event.snapshot
            for event in self.events
            if event.source_table == "outflow"
            and event.kind == "deleted"
            and event.source_id is not None
            and event.source_id in links
        }

    def date_values(self, column: TableColumn, *, beginning: bool) -> StayDates:
        key = column.id, beginning
        if key in self.dates:
            return self.dates[key]
        dates = StayDates()
        if column.table_key == "residents":
            value_key = field_key(column)
            for residence in self.residences.values():
                if day := as_date(residence.snapshots[-1][2].get(value_key)):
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
                    or not (day := as_date(record_value(row, column)))
                ):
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
                        dates.by_residence[resident_id] = day
        self.dates[key] = dates
        return dates

    def counts(self, link: HostelTableLink, days: list[date]) -> dict[tuple[int, date], int]:
        values, error = self.counts_many([link], days)[0]
        if error is not None:
            raise error
        return values

    def counts_many(
        self, links: list[HostelTableLink], days: list[date]
    ) -> list[tuple[dict[tuple[int, date], int], HTTPException | None]]:
        """Дневная численность сразу по нескольким stay-связям — одним проходом.

        `counts` обходил все проживания на каждую связь: у раскладки, где
        «Проживает М» и «Проживает Ж» — связи «срок», проход по проживаниям
        повторялся дважды. Здесь проживания группируются по сотруднику, границы
        вахты (`removed_on`, конец по столбцу, следующее заселение) считаются
        один раз, а дельты копятся по каждой связи отдельно (#384). Связи с
        общими столбцами начала и конца делят и разбор дат.

        Возвращает результат по каждой связи в порядке `links`: словарь
        `(хостел, день) -> count` и отказ проверки связи, если связь сломана.
        Правила «начало/конец вахты», `removed_on` и `deleted_outflows` те же,
        что у `counts`.
        """
        results: list[tuple[dict[tuple[int, date], int], HTTPException | None]] = [
            ({}, None) for _ in links
        ]
        if not links or not days:
            return results
        day_zero, last_day = days[0], days[-1]
        # (столбец начала, столбец конца) -> [(индекс связи, ключ значения, искомое)]
        groups: dict[
            tuple[int, int], tuple[TableColumn, TableColumn, list[tuple[int, str, str | None]]]
        ] = {}
        for index, link in enumerate(links):
            try:
                start_column, end_column = validate_stay_sources(self.db, self.dormitory_id, link)
                column = read_cache.column(self.db, self.dormitory_id, "residents", link.column_id)
            except HTTPException as exc:
                results[index] = ({}, exc)
                continue
            wanted = fingerprint(link.value) if link.operator == "equals" else None
            members = groups.setdefault(
                (start_column.id, end_column.id), (start_column, end_column, [])
            )[2]
            members.append((index, field_key(column), wanted))
        by_employee: dict[str, list[Residence]] = defaultdict(list)
        for residence in self.residences.values():
            by_employee[residence.employee].append(residence)
        for start_column, end_column, members in groups.values():
            starts = self.date_values(start_column, beginning=True)
            ends = self.date_values(end_column, beginning=False)
            changes: dict[int, dict[int, Counter[int]]] = {
                index: defaultdict(Counter) for index, _, _ in members
            }
            for employee, residences in by_employee.items():
                available = set(starts.by_employee.get(employee, ()))
                periods: dict[date, Residence] = {}
                for residence in sorted(
                    residences, key=lambda item: (item.snapshots[0][0], item.id)
                ):
                    first_day = starts.by_residence.get(residence.id)
                    if first_day is None and available:
                        recorded = residence.snapshots[0][0]
                        first_day = min(
                            available, key=lambda day: (abs((day - recorded).days), day)
                        )
                        available.remove(first_day)
                    if first_day is not None:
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
                    start = max(first_day, day_zero).toordinal()
                    end = min(limits)
                    # Один разбор вахты — дельты по каждой связи своего значения.
                    for member, value_key, wanted in members:
                        self.add_residence(
                            changes[member], residence, start, end, value_key, wanted
                        )
            for member, _, _ in members:
                results[member] = (daily_counts(changes[member], days), None)
        return results

    @staticmethod
    def add_residence(
        changes: dict[int, Counter[int]],
        residence: Residence,
        start: int,
        end: int,
        value_key: str,
        wanted: str | None,
    ) -> None:
        snapshots = residence.snapshots
        # Первое назначение хостела распространяется на выбранную дату заселения.
        assigned = next((index for index, (_, hostel, _) in enumerate(snapshots) if hostel), None)
        if assigned is None:
            return
        for index in range(assigned, len(snapshots)):
            day, hostel, fields = snapshots[index]
            left = start if index == assigned else max(start, day.toordinal())
            right = (
                min(end, snapshots[index + 1][0].toordinal()) if index + 1 < len(snapshots) else end
            )
            value = fingerprint(fields.get(value_key))
            if (
                hostel
                and left < right
                and value is not None
                and (wanted is None or value == wanted)
            ):
                changes[hostel][left] += 1
                changes[hostel][right] -= 1
