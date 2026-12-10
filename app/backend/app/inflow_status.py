"""Статус притока после завершения связанного проживания."""

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.personnel import EmployeeEvent
from app.models.resident import Resident
from app.personnel import RESIDENT_OUTFLOW_TITLE


def residence_ids_in_outflow(
    db: Session, organization_id: int, inflows: Select[PersonnelInflow]
) -> set[int]:
    closed_residences = (
        inflows.where(
            PersonnelInflow.processed_as == "residents",
            PersonnelInflow.processed_row_id.is_not(None),
            ~select(Resident.id).where(Resident.id == PersonnelInflow.processed_row_id).exists(),
        )
        .with_only_columns(PersonnelInflow.processed_row_id)
        .order_by(None)
    )
    # При переводе между общежитиями ID проживания сохраняется. Порядок событий
    # учитывает отмену выезда и переносы с датой задним числом.
    latest = (
        select(func.max(EmployeeEvent.id))
        .join(Dormitory, Dormitory.id == EmployeeEvent.dormitory_id)
        .where(
            Dormitory.organization_id == organization_id,
            EmployeeEvent.source_table == "residents",
            EmployeeEvent.source_id.in_(closed_residences),
        )
        .group_by(EmployeeEvent.source_id)
    )
    departures = select(EmployeeEvent.source_id).where(
        EmployeeEvent.id.in_(latest),
        EmployeeEvent.kind == "outflow",
        EmployeeEvent.title == RESIDENT_OUTFLOW_TITLE,
    )
    return {resident_id for resident_id in db.scalars(departures) if resident_id is not None}
