"""Скрытые системные столбцы новой пользовательской таблицы (#374).

Новая пользовательская таблица получает системные «ФИО», «Т/н» и
«Телефон», привязанные к карточке сотрудника. Создаются они скрытыми, а
существующие пользовательские таблицы и шаблоны без привязки не меняются.
"""

import logging
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.personnel import PersonnelBinding
from app.models.table_column import TableColumn
from app.table_data import columns_for

logger = logging.getLogger(__name__)

SYSTEM_COLUMN_NAMES: tuple[tuple[str, str], ...] = (
    ("full_name", "ФИО"),
    ("personnel_number", "Т/н"),
    ("phone", "Телефон"),
)
IDENTITY_ROLES = frozenset(role for role, _label in SYSTEM_COLUMN_NAMES)


def is_identity_bound_column(
    db: Session, dormitory_id: int, table_key: str, column_id: int
) -> bool:
    """Столбец пользовательской таблицы привязан к ФИО/Т·н/телефону карточки."""
    if not table_key.startswith("custom_"):
        return False
    binding = db.scalar(
        select(PersonnelBinding).where(
            PersonnelBinding.dormitory_id == dormitory_id,
            PersonnelBinding.table_key == table_key,
        )
    )
    if binding is None or not binding.fields:
        return False
    return any(binding.fields.get(role) == column_id for role in IDENTITY_ROLES)


def normalized_column_name(value: str) -> str:
    """Имя для поиска коллизии: регистр, пробелы, `/`, `.` и `-` не важны."""
    return re.sub(r"[\s/.\-]+", "", value.casefold().replace("ё", "е"))


def _same_name_columns(columns: list[TableColumn], label: str) -> list[TableColumn]:
    key = normalized_column_name(label)
    return [
        column
        for column in columns
        if column.kind != "action" and normalized_column_name(column.name) == key
    ]


def ensure_custom_system_columns(
    db: Session, dormitory_id: int, table_key: str
) -> PersonnelBinding:
    """Создать или усыновить системные столбцы и записать их роли в binding.

    Дубли не создаются: подходящий по имени текстовый столбец усыновляется,
    его видимость не меняется. Неверный тип столбца с зарезервированным именем —
    `422`. Другие роли существующего binding сохраняются.
    """
    columns = columns_for(db, dormitory_id, table_key)
    binding = db.scalar(
        select(PersonnelBinding).where(
            PersonnelBinding.dormitory_id == dormitory_id,
            PersonnelBinding.table_key == table_key,
        )
    )
    if binding is None:
        binding = PersonnelBinding(dormitory_id=dormitory_id, table_key=table_key, fields={})
    fields = dict(binding.fields or {})
    resolved: dict[str, int] = {}
    missing: list[tuple[str, str]] = []
    for role, label in SYSTEM_COLUMN_NAMES:
        existing_id = fields.get(role)
        if existing_id is not None:
            existing = next((column for column in columns if column.id == existing_id), None)
            if existing is not None and existing.kind == "text":
                continue
        matches = sorted(_same_name_columns(columns, label), key=lambda c: (c.position, c.id))
        if matches:
            if len(matches) > 1:
                logger.warning(
                    "Несколько столбцов с именем «%s» в %s: выбран первый по позиции",
                    label,
                    table_key,
                )
            chosen = matches[0]
            if chosen.kind != "text":
                raise HTTPException(
                    422,
                    f"Столбец «{chosen.name}» должен быть текстовым: "
                    f"системное поле «{label}» читается из карточки сотрудника",
                )
            resolved[role] = chosen.id
        else:
            missing.append((role, label))
    if missing:
        action = next((column for column in columns if column.kind == "action"), None)
        position = (
            action.position
            if action
            else max((column.position for column in columns), default=-1) + 1
        )
        for column in columns:
            if column.position >= position:
                column.position += len(missing)
        for offset, (role, label) in enumerate(missing):
            column = TableColumn(
                dormitory_id=dormitory_id,
                table_key=table_key,
                builtin_key=None,
                name=label,
                kind="text",
                position=position + offset,
                options=[],
                archived=True,
            )
            db.add(column)
            db.flush()
            resolved[role] = column.id
    fields.update(resolved)
    binding.fields = fields
    db.add(binding)
    db.flush()
    return binding
