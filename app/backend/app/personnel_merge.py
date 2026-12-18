"""Дубли карточек сотрудников и объединение карточек из операторки (#423).

Дубли ищутся по всем карточкам организации сразу, но группировка всегда идёт
внутри `organization_id`: карточки разных организаций никогда не смешиваются.
В выборку попадают и архивные карточки (все связанные общежития архивные) — с
признаком `is_archived`, чтобы оператор видел их и мог разобрать дубли.

Слияние переиспользует существующее мягкое скрытие (`merged_into_id` и
`EmployeeMerge`), но физически переносит все ссылки и историю на оставляемую
карточку в одной транзакции. Поэтому отменить такое слияние нельзя: строки и
события уже принадлежат оставляемой карточке.
"""

import logging
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.arrival_plan import ArrivalVisit
from app.models.custom_tab import CustomTabEntry
from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.payment import PaymentEntry
from app.models.personnel import (
    Employee,
    EmployeeAlias,
    EmployeeEvent,
    EmployeeMerge,
    EmployeeNote,
    EmployeePlan,
)
from app.models.resident import Resident
from app.models.table_column import ArchiveEntry
from app.personnel import (
    IDENTITY_FIELDS,
    event,
    identity_lock,
    normalized,
    organization_identity_lock,
    root_map,
    sync_card_identity,
)
from app.schemas.platform_personnel import (
    DuplicateCard,
    DuplicateGroup,
    DuplicatesMergeResponse,
    DuplicatesMoved,
    DuplicateSources,
    DuplicatesResponse,
)

logger = logging.getLogger(__name__)

MERGE_REASON = "Объединение дублей в операторке"
MERGE_UNDO_UNSUPPORTED_DETAIL = "Отмена объединения из операторки не поддерживается"
MERGE_TITLE = "Объединены дубли карточек"

CARD_NOT_FOUND_DETAIL = "Карточка сотрудника не найдена"
DUPLICATES_CHANGED_DETAIL = "Состав дублей изменился. Обновите страницу"
CHOOSE_CARDS_DETAIL = "Выберите карточку для сохранения и карточки для объединения"

# Счётчики источников строки: порядок и имена колонок фиксированы контрактом.
SOURCE_MODELS: tuple[tuple[str, type[Any]], ...] = (
    ("residents", Resident),
    ("inflow", PersonnelInflow),
    ("outflow", PersonnelOutflow),
    ("archive", ArchiveEntry),
    ("custom", CustomTabEntry),
    ("payments", PaymentEntry),
)
# Количество строк, которые переносятся при слиянии, — по таблицам ссылок.
MOVE_MODELS: tuple[tuple[str, type[Any]], ...] = (
    ("residents", Resident),
    ("inflow", PersonnelInflow),
    ("outflow", PersonnelOutflow),
    ("archive", ArchiveEntry),
    ("custom", CustomTabEntry),
    ("payments", PaymentEntry),
    ("events", EmployeeEvent),
    ("notes", EmployeeNote),
    ("plans", EmployeePlan),
    ("arrivals", ArrivalVisit),
)


def number_key(value: str | None) -> str:
    """Ключ табельного номера: тот же, что у `EmployeeAlias.value`.

    `normalized("personnel_number", ...)` снимает регистр, лишние пробелы и
    разделители; ведущие нули значимы (`007` ≠ `7`). Тот же вид хранит алиас,
    поэтому номер карточки и алиас с тем же номером попадают в одну группу.
    """
    return normalized("personnel_number", value)


def _group_value(cards: list[Employee], value_of: Any) -> str:
    """Первое непустое отображаемое значение группы в порядке карточек."""
    for employee in cards:
        value = value_of(employee)
        if value:
            return value
    return ""


def _card_alias_numbers(employee: Employee, aliases: list[tuple[str, str]]) -> list[str]:
    """Алиасы номера карточки для показа: без повтора текущего номера.

    `add_aliases` пишет в `employee_aliases` и текущее значение поля, поэтому
    без исключения собственного номера у каждой карточки был бы «алиас»,
    совпадающий с её табельным номером.
    """
    own = number_key(employee.personnel_number)
    seen = {own} if own else set()
    result: list[str] = []
    for value, raw in aliases:
        norm = number_key(value)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        shown = (raw or value).strip()
        if shown:
            result.append(shown)
    return sorted(result, key=str.casefold)


def _load_alias_rows(db: Session) -> dict[str, list[tuple[str, str]]]:
    rows = db.execute(
        select(
            EmployeeAlias.employee_id,
            EmployeeAlias.value,
            EmployeeAlias.raw_value,
        )
        .where(EmployeeAlias.field == "personnel_number")
        .order_by(EmployeeAlias.id)
    )
    result: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for employee_id, value, raw in rows:
        result[employee_id].append((value, raw))
    return result


def _load_stats(
    db: Session,
) -> tuple[dict[str, dict[str, int]], dict[str, set[int]], dict[int, bool]]:
    """Счётчики строк и связанные общежития по прямой ссылке `employee_id`."""
    counts: dict[str, dict[str, int]] = defaultdict(dict)
    dorms: dict[str, set[int]] = defaultdict(set)
    for key, model in SOURCE_MODELS:
        rows = db.execute(
            select(model.employee_id, model.dormitory_id, func.count())
            .where(model.employee_id.is_not(None))
            .group_by(model.employee_id, model.dormitory_id)
        )
        for employee_id, dormitory_id, count in cast(
            Iterable[tuple[str | None, int | None, int]], rows
        ):
            if employee_id is None:
                continue
            counts[employee_id][key] = counts[employee_id].get(key, 0) + int(count)
            if dormitory_id is not None:
                dorms[employee_id].add(int(dormitory_id))
    # Журнал событий тоже держит карточку в области общежития (см. `_base_roots`).
    event_rows = db.execute(
        select(EmployeeEvent.employee_id, EmployeeEvent.dormitory_id, func.count())
        .where(EmployeeEvent.employee_id.is_not(None), EmployeeEvent.dormitory_id.is_not(None))
        .group_by(EmployeeEvent.employee_id, EmployeeEvent.dormitory_id)
    )
    for employee_id, dormitory_id, _count in event_rows:
        if employee_id is not None and dormitory_id is not None:
            dorms[employee_id].add(int(dormitory_id))
    dormitory_archive = {
        int(dormitory_id): bool(is_archived)
        for dormitory_id, is_archived in db.execute(select(Dormitory.id, Dormitory.is_archived))
    }
    return counts, dorms, dormitory_archive


def _compute_duplicates(db: Session, organization_id: int | None = None) -> DuplicatesResponse:
    """Собрать обе выборки дублей по корням карточек организации."""
    employees, roots = root_map(db)
    counts_by_employee, dorms_by_employee, dormitory_archive = _load_stats(db)
    alias_rows = _load_alias_rows(db)

    counts_by_root: dict[str, dict[str, int]] = defaultdict(
        lambda: dict.fromkeys((key for key, _model in SOURCE_MODELS), 0)
    )
    dorms_by_root: dict[str, set[int]] = defaultdict(set)
    for employee_id, root in roots.items():
        if root not in roots or roots.get(root) != root:
            continue
        for key, count_value in counts_by_employee.get(employee_id, {}).items():
            counts_by_root[root][key] = counts_by_root[root].get(key, 0) + count_value
        dorms_by_root[root].update(dorms_by_employee.get(employee_id, set()))

    # Карточка без строк и событий общежитий в справочнике видна (создана формой),
    # поэтому архивной не считается. Архивная — только если связанные общежития
    # есть и все они архивные.
    def is_archived(root_id: str) -> bool:
        linked = dorms_by_root.get(root_id, set())
        return bool(linked) and all(dormitory_archive.get(item, False) for item in linked)

    root_ids = [
        employee_id
        for employee_id, employee in employees.items()
        if roots.get(employee_id) == employee_id
        and employee.organization_id is not None
        and (organization_id is None or employee.organization_id == organization_id)
    ]

    card_models: dict[str, DuplicateCard] = {}
    number_values: dict[str, dict[str, str]] = {}
    number_groups: dict[tuple[int, str], list[str]] = defaultdict(list)
    name_groups: dict[tuple[int, str], list[str]] = defaultdict(list)

    for employee_id in root_ids:
        employee = employees[employee_id]
        org_id = cast(int, employee.organization_id)
        aliases = alias_rows.get(employee_id, [])
        alias_numbers = _card_alias_numbers(employee, aliases)
        values: dict[str, str] = {}
        own_number = (employee.personnel_number or "").strip()
        own_norm = number_key(own_number)
        if own_norm:
            values.setdefault(own_norm, own_number)
        for alias_value, raw in aliases:
            norm = number_key(alias_value)
            shown = (raw or alias_value).strip()
            if norm and shown:
                values.setdefault(norm, shown)
        number_values[employee_id] = values
        for norm in values:
            number_groups[(org_id, norm)].append(employee_id)
        if employee.sort_name:
            name_groups[(org_id, employee.sort_name)].append(employee_id)
        card_models[employee_id] = DuplicateCard(
            id=employee.id,
            full_name=employee.full_name,
            personnel_number=employee.personnel_number,
            alias_numbers=alias_numbers,
            phone=employee.phone,
            identity_status=("confirmed" if employee.identity_status == "confirmed" else "pending"),
            is_archived=is_archived(employee_id),
            sources=DuplicateSources(**counts_by_root[employee_id]),
            created_at=employee.created_at or datetime.now(UTC),
        )

    def ordered_ids(ids: list[str]) -> list[str]:
        unique = set(ids)
        return sorted(
            unique,
            key=lambda item: (
                employees[item].created_at.isoformat() if employees[item].created_at else "",
                item,
            ),
        )

    def group_value_number(norm: str, ids: list[str]) -> str:
        for item in ids:
            value = number_values.get(item, {}).get(norm)
            if value:
                return value
        return norm

    def build_group(org_id: int, norm: str, ids: list[str], value: str) -> DuplicateGroup:
        ordered = ordered_ids(ids)
        return DuplicateGroup(
            key=f"{org_id}:{norm}",
            value=value,
            organization_id=org_id,
            cards=[card_models[item] for item in ordered],
        )

    by_number = [
        build_group(org_id, norm, ids, group_value_number(norm, ordered_ids(ids)))
        for (org_id, norm), ids in number_groups.items()
        if len(set(ids)) >= 2
    ]
    by_name = [
        build_group(
            org_id,
            norm,
            ids,
            _group_value(
                [employees[item] for item in ordered_ids(ids)],
                lambda employee: (employee.full_name or "").strip(),
            )
            or norm,
        )
        for (org_id, norm), ids in name_groups.items()
        if len(set(ids)) >= 2
    ]
    by_number.sort(key=lambda group: (group.organization_id, group.value.casefold(), group.key))
    by_name.sort(key=lambda group: (group.organization_id, group.value.casefold(), group.key))
    return DuplicatesResponse(by_number=by_number, by_name=by_name)


def list_duplicates(db: Session, organization_id: int | None = None) -> DuplicatesResponse:
    """Обе выборки дублей; фронтенд фильтра по организациям не имеет."""
    return _compute_duplicates(db, organization_id)


def _validate_request(keep_id: str | None, remove_ids: list[str] | None) -> tuple[str, list[str]]:
    if not isinstance(keep_id, str) or not keep_id.strip():
        raise HTTPException(422, CHOOSE_CARDS_DETAIL)
    if not isinstance(remove_ids, list) or not remove_ids:
        raise HTTPException(422, CHOOSE_CARDS_DETAIL)
    clean_keep = keep_id.strip()
    clean_remove: list[str] = []
    for item in remove_ids:
        if not isinstance(item, str) or not item.strip():
            raise HTTPException(422, CHOOSE_CARDS_DETAIL)
        clean_remove.append(item.strip())
    if clean_keep in clean_remove or len(set(clean_remove)) != len(clean_remove):
        raise HTTPException(422, CHOOSE_CARDS_DETAIL)
    return clean_keep, clean_remove


def _group_card_sets(result: DuplicatesResponse) -> set[frozenset[str]]:
    return {
        frozenset(card.id for card in group.cards) for group in [*result.by_number, *result.by_name]
    }


def _fill_empty_identity_fields(keep: Employee, removed: list[Employee]) -> list[str]:
    """Дозаполнить пустые ФИО/номер/телефон из удаляемых карточек.

    Непустое поле оставляемой карточки не перезаписывается. Если у удаляемых
    ровно одно различное непустое значение, пустое поле заполняется им; при
    конфликте значений поле остаётся как есть, а предупреждение уходит в аудит.
    """
    warnings: list[str] = []
    for field in IDENTITY_FIELDS:
        keep_value = getattr(keep, field)
        keep_norm = normalized(field, keep_value)
        candidates: dict[str, str] = {}
        for item in removed:
            value = getattr(item, field)
            raw = str(value).strip() if value is not None else ""
            if not raw:
                continue
            norm = normalized(field, raw)
            candidates.setdefault(norm or raw.casefold(), raw)
        if not candidates:
            continue
        if keep_norm:
            if any(norm != keep_norm for norm in candidates):
                warnings.append(
                    f"Поле «{field}»: сохранено значение оставляемой карточки, "
                    "значения удаляемых карточек отличаются"
                )
            continue
        if len(candidates) == 1:
            setattr(keep, field, next(iter(candidates.values())))
        else:
            warnings.append(
                f"Поле «{field}»: у удаляемых карточек несколько разных значений, "
                "поле оставлено пустым"
            )
    return warnings


def merge_duplicates(
    db: Session, keep_id: str | None, remove_ids: list[str] | None
) -> DuplicatesMergeResponse:
    """Объединить карточки одной группы дублей в `keep_id`.

    Одна транзакция под замками: сначала общий `identity_lock` (его берут
    legacy-писатели строк, карточек и `undo_merge`), затем замок организации.
    Порядок единый с правкой номера (`update_employee` → `change_personnel_number`),
    поэтому взаимоблокировки нет, а конкурентная вставка/перепривязка строки или
    алиаса не может проскочить между чтением и коммитом. Состав группы
    перепроверяется после блокировок, поэтому устаревший запрос получает `409`.
    """
    clean_keep, clean_remove = _validate_request(keep_id, remove_ids)
    identity_lock(db)
    lock_row = db.execute(
        select(Employee.id, Employee.organization_id).where(Employee.id == clean_keep)
    ).first()
    if lock_row is None:
        raise HTTPException(404, CARD_NOT_FOUND_DETAIL)
    lock_org = lock_row.organization_id
    if lock_org is not None:
        organization_identity_lock(db, lock_org)
    # После замков читаем состояние заново: соседний запрос мог уже объединить
    # карточки или добавить новую в ту же группу.
    db.expire_all()
    all_ids = [clean_keep, *clean_remove]
    cards = {
        item.id: item
        for item in db.scalars(
            select(Employee)
            .where(Employee.id.in_(all_ids))
            .execution_options(populate_existing=True)
        )
    }
    if len(cards) != len(all_ids):
        raise HTTPException(404, CARD_NOT_FOUND_DETAIL)
    keep = cards[clean_keep]
    organization_id = keep.organization_id
    if organization_id is None or any(
        item.organization_id != organization_id for item in cards.values()
    ):
        raise HTTPException(409, DUPLICATES_CHANGED_DETAIL)
    if any(item.merged_into_id is not None for item in cards.values()):
        raise HTTPException(409, DUPLICATES_CHANGED_DETAIL)
    requested = frozenset(all_ids)
    current = _compute_duplicates(db, organization_id)
    if requested not in _group_card_sets(current):
        raise HTTPException(409, DUPLICATES_CHANGED_DETAIL)

    removed = [cards[item] for item in clean_remove]
    warnings = _fill_empty_identity_fields(keep, removed)

    moved: dict[str, int] = {}
    for key, model in MOVE_MODELS:
        rows: list[Any] = list(
            db.scalars(
                select(model)
                .where(model.employee_id.in_(clean_remove))
                .execution_options(populate_existing=True)
            )
        )
        for row in rows:
            row.employee_id = clean_keep
        moved[key] = len(rows)

    # Алиасы: совпадающая пара `(field, value)` уже есть у оставляемой карточки —
    # дубликат убираем, иначе `uq_employee_alias` упадёт на переносе.
    existing_aliases = {
        (alias.field, alias.value)
        for alias in db.scalars(
            select(EmployeeAlias).where(EmployeeAlias.employee_id == clean_keep)
        )
    }
    removed_aliases = list(
        db.scalars(
            select(EmployeeAlias)
            .where(EmployeeAlias.employee_id.in_(clean_remove))
            .order_by(EmployeeAlias.id)
        )
    )
    moved_aliases = 0
    for alias in removed_aliases:
        alias_key = (alias.field, alias.value)
        if alias_key in existing_aliases:
            db.delete(alias)
            continue
        alias.employee_id = clean_keep
        existing_aliases.add(alias_key)
        moved_aliases += 1
    moved["aliases"] = moved_aliases

    # Дочерние карточки, слитые в удаляемые, теперь указывают на оставляемую.
    for child in db.scalars(
        select(Employee)
        .where(Employee.merged_into_id.in_(clean_remove))
        .execution_options(populate_existing=True)
    ):
        child.merged_into_id = clean_keep

    for item in removed:
        item.merged_into_id = clean_keep
        db.add(
            EmployeeMerge(
                source_id=item.id,
                target_id=clean_keep,
                actor_id=None,
                reason=MERGE_REASON,
            )
        )

    db.flush()
    # Синхронизируем ФИО/номер/телефон в строках и связанных столбцах уже после
    # переноса и перевода дочерних карточек: `group_ids` должен видеть всю группу.
    sync_card_identity(db, clean_keep, {field: getattr(keep, field) for field in IDENTITY_FIELDS})

    snapshot: dict[str, Any] = {
        "keep_id": clean_keep,
        "removed_ids": list(clean_remove),
        "moved": dict(moved),
    }
    if warnings:
        snapshot["warnings"] = warnings
        for warning in warnings:
            logger.warning("Объединение дублей карточек #423: %s", warning)
    event(db, clean_keep, "identity", MERGE_TITLE, None, snapshot=snapshot)
    db.commit()
    return DuplicatesMergeResponse(
        ok=True,
        kept_id=clean_keep,
        removed_ids=list(clean_remove),
        moved=DuplicatesMoved(**moved),
    )
