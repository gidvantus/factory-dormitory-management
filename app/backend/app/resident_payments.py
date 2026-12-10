"""Копирование текущих совместимых столбцов проживающего в список выплат."""

from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models.payment import PaymentEntry
from app.models.resident import Resident
from app.schemas.payment import PaymentKind, UpdatePaymentRequest
from app.schemas.transfer_columns import TransferColumnChoice
from app.table_data import ensure_columns, record_value
from app.transfer_columns import TransferColumns, matching_value


def copy_payment_values(
    db: Session, dormitory_id: int, resident: Resident, kind: PaymentKind, *, check_columns: bool
) -> tuple[dict[str, Any], dict[str, Any], list[str], list[str], list[TransferColumnChoice]]:
    sources = ensure_columns(db, dormitory_id, "residents")
    targets = ensure_columns(db, dormitory_id, kind)
    mapping = TransferColumns(db, sources, targets)
    fields: dict[str, Any] = {}
    custom: dict[str, Any] = {}
    copied: list[str] = []
    skipped: list[str] = []
    copied_sources: set[int] = set()
    occupied: set[int] = set()
    for source in sources:
        if source.archived or source.kind not in ("text", "number", "date", "checkbox", "select"):
            continue
        if record_value(resident, source) in (None, ""):
            continue
        matches = mapping.matches(source)
        if not matches or mapping.ambiguous(source, matches) or source.kind != matches[0].kind:
            continue
        target = matches[0]
        try:
            value = matching_value(source, target, resident)
            if value is None:
                continue
            if target.builtin_key:
                # Пользовательский столбец может совпасть со стандартным полем:
                # применяем ограничения длины, суммы и даты стандартного редактора.
                validated = UpdatePaymentRequest.model_validate({target.builtin_key: value})
                fields[target.builtin_key] = getattr(validated, target.builtin_key)
            else:
                custom[str(target.id)] = value
            copied.append(target.name)
            copied_sources.add(source.id)
            occupied.add(target.id)
        except (HTTPException, ValidationError):
            skipped.append(target.name)
    choices = (
        mapping.choices(
            resident, copied=copied_sources, occupied=occupied, schema=UpdatePaymentRequest
        )
        if check_columns
        else []
    )
    return fields, custom, copied, skipped, choices


def legacy_number_is_unambiguous(
    db: Session, dormitory_id: int, resident: Resident, number: str
) -> bool:
    """Номер однозначен среди проживающих общежития — можно искать старую выплату."""
    duplicate = db.scalar(
        select(Resident.id)
        .where(
            Resident.dormitory_id == dormitory_id,
            Resident.id != resident.id,
            func.lower(func.trim(Resident.personnel_number)) == number.lower(),
        )
        .limit(1)
    )
    return duplicate is None


def existing_payment(
    db: Session,
    dormitory_id: int,
    resident: Resident,
    kind: PaymentKind,
    fields: dict[str, Any],
) -> PaymentEntry | None:
    """Уже записанная выплата этого проживания или ручная строка его карточки.

    Связанная строка узнаётся по проживанию. Ручная — по `employee_id` (#348);
    только совсем старые ручные строки без карточки ищутся по номеру, и лишь
    когда этот номер не принадлежит другому проживающему общежития.
    """
    conditions = [PaymentEntry.source_resident_id == resident.id]
    if resident.employee_id:
        conditions.append(
            and_(
                PaymentEntry.source_resident_id.is_(None),
                PaymentEntry.employee_id == resident.employee_id,
            )
        )
    if (personnel_number := fields.get("personnel_number")) and legacy_number_is_unambiguous(
        db, dormitory_id, resident, personnel_number
    ):
        conditions.append(
            and_(
                PaymentEntry.source_resident_id.is_(None),
                PaymentEntry.employee_id.is_(None),
                func.lower(func.trim(PaymentEntry.personnel_number)) == personnel_number.lower(),
            )
        )
    return db.scalar(
        select(PaymentEntry)
        .where(
            PaymentEntry.dormitory_id == dormitory_id,
            PaymentEntry.kind == kind,
            or_(*conditions),
        )
        .order_by(PaymentEntry.id)
    )
