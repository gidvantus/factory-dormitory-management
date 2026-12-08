from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.hostel_occupancy import occupancy_by_day, occupancy_today
from app.hostel_resident_fields import set_occupancy_day
from app.hostel_stays import outflow_links, read_residence_events
from app.models.dormitory import Dormitory
from app.models.hostel import Hostel
from app.models.organization import Organization
from app.models.outflow import PersonnelOutflow
from app.models.personnel import Employee
from app.models.resident import Resident, ResidentHistory
from app.outflow_departure_cancellation import (
    OUTFLOW_EVICTION_TITLE,
    RESIDENT_EVICTION_TITLE,
    apply_departure_cancellation,
    linked_departure,
    prepare_departure_cancellation,
    resident_restore_snapshot,
)
from app.personnel import RESIDENT_OUTFLOW_TITLE, record_changed
from app.resident_history import set_history_day


def close_residence(
    db: Session, *, confirmed: bool, occupancy_backdated: bool = False
) -> tuple[Dormitory, Hostel, PersonnelOutflow, int]:
    today = occupancy_today()
    start = today - timedelta(days=3)
    exit_day = today - timedelta(days=1)
    organization = Organization(name="Организация")
    db.add(organization)
    db.flush()
    dormitory = Dormitory(
        name="Общежитие",
        client_name="Организация",
        organization_id=organization.id,
        resident_history_since=start,
    )
    employee = Employee(full_name="Сотрудник")
    db.add_all((dormitory, employee))
    db.flush()
    hostel = Hostel(
        name="Хостел",
        dormitory_id=dormitory.id,
        active_from_month=start.replace(day=1),
        occupancy_since=start,
        resident_fields_since=start,
    )
    db.add(hostel)
    db.flush()
    resident = Resident(
        dormitory_id=dormitory.id,
        employee_id=employee.id,
        hostel_id=hostel.id,
        full_name="Сотрудник",
        gender="М",
        custom_values={"11": "Бригада"},
    )
    set_occupancy_day(resident, start)
    db.add(resident)
    record_changed(db, resident, None, happened_on=start)
    resident_id = resident.id
    outflow = PersonnelOutflow(
        dormitory_id=dormitory.id, employee_id=employee.id, departure_date=exit_day
    )
    if confirmed:
        db.add(outflow)
        record_changed(db, outflow, None)
    record_changed(
        db,
        resident,
        None,
        kind="outflow",
        title=RESIDENT_EVICTION_TITLE if confirmed else RESIDENT_OUTFLOW_TITLE,
        happened_on=exit_day,
        snapshot_extra={"resident_record": resident_restore_snapshot(resident)},
    )
    if confirmed:
        if occupancy_backdated:
            set_occupancy_day(resident, exit_day)
        else:
            set_history_day(resident, exit_day)
        outflow.evicted_at = datetime.now(UTC)
        record_changed(
            db,
            outflow,
            None,
            kind="outflow",
            title=OUTFLOW_EVICTION_TITLE,
            snapshot_extra={
                "evicted_resident_ids": [resident_id],
                "occupancy_backdated": occupancy_backdated,
            },
        )
    else:
        set_occupancy_day(resident, exit_day)
        db.add(outflow)
        record_changed(db, outflow, None, snapshot_extra={"source_resident_id": resident_id})
    db.delete(resident)
    db.commit()
    return dormitory, hostel, outflow, resident_id


@pytest.mark.parametrize(
    ("confirmed", "occupancy_backdated"), [(False, False), (True, False), (True, True)]
)
def test_cancel_departure_reopens_the_same_residence_and_removes_its_closure(
    db_session: Session, confirmed: bool, occupancy_backdated: bool
) -> None:
    dormitory, hostel, outflow, resident_id = close_residence(
        db_session, confirmed=confirmed, occupancy_backdated=occupancy_backdated
    )
    today = occupancy_today()
    start = dormitory.resident_history_since
    outflow_id = outflow.id
    assert occupancy_by_day(db_session, [hostel], [start, today]) == {
        (hostel.id, start): (1, 0, 1),
        (hostel.id, today): (0, 0, 0),
    }
    plan = prepare_departure_cancellation(db_session, dormitory, outflow)
    assert plan is not None
    assert plan.resident_id == resident_id
    assert plan.departure_day == outflow.departure_date
    assert plan.terminal_history is not None
    assert plan.terminal_occupancy is not None

    apply_departure_cancellation(db_session, plan, actor_id=None)
    db_session.commit()

    restored = db_session.get(Resident, resident_id)
    assert restored is not None
    assert restored.hostel_id == hostel.id
    assert restored.history_started_on == start
    assert restored.custom_values == {"11": "Бригада"}
    assert db_session.get(PersonnelOutflow, outflow_id) is None
    assert (
        db_session.scalar(select(ResidentHistory).where(ResidentHistory.resident_id == resident_id))
        is None
    )
    assert occupancy_by_day(db_session, [hostel], [start, today]) == {
        (hostel.id, start): (1, 0, 1),
        (hostel.id, today): (1, 0, 1),
    }
    assert outflow_id not in outflow_links(
        read_residence_events(db_session, [dormitory.id])[dormitory.id]
    )


def test_reopening_blocks_newer_stay_but_link_remains_available(db_session: Session) -> None:
    dormitory, _hostel, outflow, resident_id = close_residence(db_session, confirmed=False)
    db_session.add(Resident(dormitory_id=dormitory.id, employee_id=outflow.employee_id))
    db_session.commit()

    departure = linked_departure(db_session, dormitory, outflow)
    assert departure is not None and departure.source_id == resident_id
    with pytest.raises(HTTPException, match="действующее проживание"):
        prepare_departure_cancellation(db_session, dormitory, outflow)
