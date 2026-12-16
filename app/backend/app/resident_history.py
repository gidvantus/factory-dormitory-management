"""Периоды состава без копирования текущих списков при включении."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import date

from sqlalchemy import delete, event, inspect, select, update
from sqlalchemy.orm import Session

from app.hostel_occupancy import occupancy_today
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel
from app.models.personnel import PersonnelBinding
from app.models.resident import Resident, ResidentHistory

_EFFECTIVE_DAY = "resident_history_effective_day"
_CANCELLED = "resident_history_cancelled"


def set_history_day(resident: Resident, day: date | None, *, allow_future: bool = False) -> None:
    if day is not None:
        inspect(resident).info[_EFFECTIVE_DAY] = (day, allow_future)


def cancel_history(resident: Resident) -> None:
    inspect(resident).info[_CANCELLED] = True


def name_columns(db: Session, dormitory_ids: Sequence[int]) -> dict[int, int]:
    return {
        dormitory_id: column_id
        for dormitory_id, fields in db.execute(
            select(PersonnelBinding.dormitory_id, PersonnelBinding.fields).where(
                PersonnelBinding.dormitory_id.in_(dormitory_ids),
                PersonnelBinding.table_key == "residents",
            )
        )
        if (column_id := fields.get("full_name")) is not None
    }


@event.listens_for(Session, "before_flush")
def record_resident_history(session: Session, _context: object, _instances: object) -> None:
    new = [row for row in session.new if isinstance(row, Resident)]
    changed = [
        row
        for row in session.dirty | session.deleted
        if isinstance(row, Resident)
        and (
            row in session.deleted
            or inspect(row).attrs.dormitory_id.history.has_changes()
            or inspect(row).attrs.hostel_id.history.has_changes()
        )
    ]
    if not new and not changed:
        return
    today = occupancy_today()
    for row in new:
        day, allow_future = inspect(row).info.pop(_EFFECTIVE_DAY, (today, False))
        row.history_started_on = day if allow_future else min(day, today)
    if not changed:
        return

    before = {
        row.id: row
        for row in session.execute(
            select(
                Resident.id,
                Resident.dormitory_id,
                Resident.history_started_on,
                Resident.full_name,
                Resident.personnel_number,
                Resident.custom_values,
                Dormitory.resident_history_since,
                Hostel.name.label("hostel_name"),
            )
            .join(Dormitory, Dormitory.id == Resident.dormitory_id)
            .outerjoin(Hostel, Hostel.id == Resident.hostel_id)
            .where(Resident.id.in_([row.id for row in changed]))
        )
    }
    columns = name_columns(session, sorted({row.dormitory_id for row in before.values()}))
    cancelled = []
    backdated: dict[date, list[int]] = defaultdict(list)
    for row in changed:
        old = before[row.id]
        state = inspect(row).info
        if state.pop(_CANCELLED, False):
            cancelled.append(row.id)
            continue
        if row in session.deleted:
            day, allow_future = state.pop(_EFFECTIVE_DAY, (today, False))
            end = day if allow_future else min(day, today)
            if end < today:
                backdated[end].append(row.id)
        else:
            end = today
            row.history_started_on = today
        start = max(
            old.history_started_on or old.resident_history_since, old.resident_history_since
        )
        if start >= end:
            continue
        custom_name = (old.custom_values or {}).get(str(columns.get(old.dormitory_id)))
        session.add(
            ResidentHistory(
                dormitory_id=old.dormitory_id,
                resident_id=row.id,
                starts_on=start,
                ends_on=end,
                full_name=(
                    custom_name if isinstance(custom_name, str) and custom_name else old.full_name
                ),
                personnel_number=old.personnel_number,
                hostel_name=old.hostel_name,
            )
        )
    if cancelled:
        session.execute(delete(ResidentHistory).where(ResidentHistory.resident_id.in_(cancelled)))
    for end, ids in backdated.items():
        scope = ResidentHistory.resident_id.in_(ids)
        session.execute(delete(ResidentHistory).where(scope, ResidentHistory.starts_on >= end))
        session.execute(
            update(ResidentHistory).where(scope, ResidentHistory.ends_on > end).values(ends_on=end)
        )
