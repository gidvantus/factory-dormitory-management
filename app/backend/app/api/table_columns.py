"""Настройки столбцов, типизированные дополнительные ячейки и записи архива."""

from datetime import date, datetime
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import notification_rules
from app.access import SUBSCRIBED_USER_RESPONSES, OwnDormitory, SubscribedUser
from app.cell_fill import assign_fill, checked_fill_changes
from app.custom_system_columns import is_identity_bound_column
from app.custom_tab_options import options_for
from app.db import get_db
from app.dormitory_operation_conflict import log_preview_conflict
from app.dormitory_row_deletion import (
    DeletionPreview,
    DeletionRequest,
    execute_deletion,
    prepare_deletion,
)
from app.models.custom_tab import CustomTabEntry
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.resident import Resident
from app.models.table_column import ArchiveEntry, TableColumn
from app.outflow_fields import sync_outflow_cell
from app.personnel import record_changed
from app.schemas.table_column import CellRequest, ColumnRequest, ColumnResponse, TableKey
from app.section_state import require_standard_add_row
from app.standard_period_filters import filter_period
from app.table_data import (
    column_dependencies,
    column_type_change_reason,
    ensure_columns,
    get_column,
    get_record,
    lock_dormitory,
    normalize_value,
    read_columns,
    require_column_type_change,
    require_system_named_unchanged,
    require_writable_table,
    system_named_column,
)
from app.table_pagination import Paging, TablePage, record_page

router = APIRouter(
    prefix="/dormitories/{dormitory_id}/tables",
    tags=["table-columns"],
    responses={**SUBSCRIBED_USER_RESPONSES},
)
DbSession = Annotated[Session, Depends(get_db)]
DormitoryId = Annotated[int, Path(ge=1, le=2147483647)]
ColumnId = Annotated[int, Path(ge=1, le=2147483647)]


def prepare_options(payload: ColumnRequest, existing: TableColumn | None) -> list[dict[str, Any]]:
    old = {item["id"]: item for item in existing.options} if existing else {}
    if payload.kind != "select":
        if payload.options:
            raise HTTPException(422, "Варианты доступны только для выпадающего списка")
        return []
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in payload.options:
        if item.id is not None and item.id not in old:
            raise HTTPException(422, "Неизвестный идентификатор варианта")
        option_id = item.id or str(uuid4())
        if option_id in seen:
            raise HTTPException(422, "Вариант указан дважды")
        seen.add(option_id)
        result.append({**item.model_dump(), "id": option_id})
    result.extend({**item, "archived": True} for key, item in old.items() if key not in seen)
    labels = [item["label"].casefold() for item in result if not item["archived"]]
    if not labels or len(labels) != len(set(labels)) or len(result) > 200:
        raise HTTPException(422, "Укажите от 1 до 200 вариантов без повторяющихся названий")
    return result


def update_column_options(payload: ColumnRequest, column: TableColumn) -> None:
    if column.builtin_key and column.builtin_key != "gender":
        if [item.model_dump() for item in payload.options] != column.options:
            raise HTTPException(409, "Варианты стандартного столбца изменять нельзя")
        return
    column.options = prepare_options(payload, column if payload.kind == column.kind else None)


def check_name(columns: list[TableColumn], name: str, column_id: int | None = None) -> None:
    if any(
        col.id != column_id and not col.archived and col.name.casefold() == name.casefold()
        for col in columns
    ):
        raise HTTPException(409, "Столбец с таким названием уже есть")


@router.get("/{table_key}/columns", response_model=list[ColumnResponse])
def list_columns(
    dormitory_id: DormitoryId,
    table_key: TableKey,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> list[dict[str, Any]]:
    columns = read_columns(db, dormitory_id, table_key)
    result = [
        {
            **ColumnResponse.model_validate(column).model_dump(),
            "type_change_reason": column_type_change_reason(db, column, lock=False),
            "system_named": system_named_column(column),
        }
        for column in columns
    ]
    db.commit()
    return result


@router.post("/{table_key}/columns", response_model=ColumnResponse, status_code=201)
def create_column(
    dormitory_id: DormitoryId,
    table_key: TableKey,
    payload: ColumnRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> TableColumn:
    columns = ensure_columns(db, dormitory_id, table_key)
    require_writable_table(db, dormitory_id, table_key, data=True)
    if payload.kind in ("action", "hostel"):
        raise HTTPException(422, "Выберите тип данных нового столбца")
    check_name(columns, payload.name)
    position = max((col.position for col in columns), default=-1) + 1
    for col in columns:
        if col.position >= position:
            col.position += 1
    column = TableColumn(
        dormitory_id=dormitory_id,
        table_key=table_key,
        name=payload.name,
        kind=payload.kind,
        position=position,
        options=prepare_options(payload, None),
    )
    db.add(column)
    db.flush()
    if payload.fill:
        assign_fill(column, payload.fill)
        checked_fill_changes(db, dormitory_id, [column])
    db.commit()
    db.refresh(column)
    return column


@router.patch("/{table_key}/columns/{column_id}", response_model=ColumnResponse)
def update_column(
    dormitory_id: DormitoryId,
    table_key: TableKey,
    column_id: ColumnId,
    payload: ColumnRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> TableColumn:
    lock_dormitory(db, dormitory_id)
    columns = ensure_columns(db, dormitory_id, table_key)
    require_writable_table(db, dormitory_id, table_key, data=True)
    column = get_column(db, dormitory_id, table_key, column_id)
    if column.archived:
        raise HTTPException(409, "Сначала покажите столбец")
    require_system_named_unchanged(column, name=payload.name, kind=payload.kind)
    check_name(columns, payload.name, column.id)
    require_column_type_change(db, column, payload.kind)
    update_column_options(payload, column)
    column.kind = payload.kind
    column.name = payload.name
    if "fill" in payload.model_fields_set and assign_fill(column, payload.fill):
        checked_fill_changes(db, dormitory_id, [column])
    db.commit()
    db.refresh(column)
    return column


@router.delete("/{table_key}/columns/{column_id}", status_code=204)
def delete_column(
    dormitory_id: DormitoryId,
    table_key: TableKey,
    column_id: ColumnId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> None:
    lock_dormitory(db, dormitory_id)
    require_writable_table(db, dormitory_id, table_key, data=True)
    column = get_column(db, dormitory_id, table_key, column_id)
    if names := column_dependencies(db, column):
        raise HTTPException(
            409,
            "Столбец используется в связях: " + ", ".join(names) + ". Сначала измените их связь.",
        )
    if table_key.startswith("custom_"):
        from app.models.custom_tab import CustomTab

        tab = db.get(CustomTab, int(table_key.removeprefix("custom_")))
        if tab and options_for(tab).date_column_id == column.id:
            raise HTTPException(409, "Сначала измените столбец даты в настройках периода вкладки")
    column.archived = True
    db.commit()


@router.post("/{table_key}/columns/{column_id}/restore", response_model=ColumnResponse)
def restore_column(
    dormitory_id: DormitoryId,
    table_key: TableKey,
    column_id: ColumnId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> TableColumn:
    columns = ensure_columns(db, dormitory_id, table_key)
    require_writable_table(db, dormitory_id, table_key, data=True)
    column = get_column(db, dormitory_id, table_key, column_id)
    check_name(columns, column.name, column.id)
    column.archived = False
    checked_fill_changes(db, dormitory_id, [])
    db.commit()
    db.refresh(column)
    return column


@router.put("/{table_key}/rows/{row_id}/cells/{column_id}", response_model=CellRequest)
def save_custom_cell(
    dormitory_id: DormitoryId,
    table_key: TableKey,
    row_id: ColumnId,
    column_id: ColumnId,
    payload: CellRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> CellRequest:
    lock_dormitory(db, dormitory_id)
    require_writable_table(db, dormitory_id, table_key, data=True)
    column = get_column(db, dormitory_id, table_key, column_id)
    if (
        column.archived
        or column.builtin_key
        or column.fill
        or system_named_column(column)
        or is_identity_bound_column(db, dormitory_id, table_key, column.id)
    ):
        raise HTTPException(409, "Этот столбец недоступен для записи")
    row = get_record(db, dormitory_id, table_key, row_id)
    old = row.custom_values.get(str(column.id))
    value = normalize_value(column, payload.value, allow_archived=old == payload.value)
    if isinstance(row, Resident):
        from app.resident_identity import sync_identity_cell

        value = sync_identity_cell(db, row, column, value)
    if isinstance(row, PersonnelOutflow):
        value = sync_outflow_cell(db, row, column, value)
    row.custom_values = {**row.custom_values, str(column.id): value}
    if isinstance(row, (Resident, PersonnelInflow, PersonnelOutflow, CustomTabEntry, ArchiveEntry)):
        record_changed(db, row, _user.id)
    db.commit()
    # Правила уведомлений ставятся после коммита ячейки: падение рассылки не
    # откатывает и не превращает подтверждённую правку в 500.
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key=table_key, row_id=row_id, actor_id=_user.id
    )
    return CellRequest(value=value)


@router.get("/{table_key}/rows/{row_id}/deletion/preview", response_model=DeletionPreview)
def preview_row_deletion(
    dormitory_id: DormitoryId,
    table_key: TableKey,
    row_id: ColumnId,
    _user: SubscribedUser,
    db: DbSession,
    dormitory: OwnDormitory,
) -> DeletionPreview:
    with log_preview_conflict("row_deletion", dormitory_id, table_key, row_id):
        row, plans = prepare_deletion(db, dormitory, table_key, row_id)
    result = DeletionPreview(
        options=[plan.option for plan in plans], row_label=getattr(row, "full_name", None)
    )
    db.commit()
    return result


@router.post("/{table_key}/rows/{row_id}/deletion", status_code=204, summary="Удалить строку")
def confirm_row_deletion(
    dormitory_id: DormitoryId,
    table_key: TableKey,
    row_id: ColumnId,
    payload: DeletionRequest,
    user: SubscribedUser,
    db: DbSession,
    dormitory: OwnDormitory,
) -> None:
    _, plans = prepare_deletion(db, dormitory, table_key, row_id)
    plan = next((item for item in plans if item.option.mode == payload.mode), None)
    if plan is None or plan.option.preview_token != payload.preview_token:
        raise HTTPException(
            409, "Связанные записи изменились. Проверьте последствия удаления ещё раз."
        )
    execute_deletion(db, plan, user.id)
    db.commit()


class ArchiveResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    employee_id: str | None = None
    created_at: datetime
    custom_values: dict[str, Any]


@router.get("/archive/rows", response_model=list[ArchiveResponse] | TablePage[ArchiveResponse])
def list_archive(
    dormitory_id: DormitoryId,
    _user: SubscribedUser,
    db: DbSession,
    from_date: Annotated[date, Query(alias="from")],
    to_date: Annotated[date, Query(alias="to")],
    dormitory: OwnDormitory,
    paging: Paging,
) -> list[ArchiveEntry] | TablePage[ArchiveResponse]:
    query = (
        select(ArchiveEntry)
        .where(ArchiveEntry.dormitory_id == dormitory_id)
        .order_by(ArchiveEntry.id)
    )
    query = filter_period(db, dormitory, "archive", query, ArchiveEntry, from_date, to_date)
    if paging.page is None:
        return list(db.scalars(query))
    return record_page(db, dormitory, "archive", query, paging).response(
        ArchiveResponse.model_validate
    )


@router.post("/archive/rows", response_model=ArchiveResponse, status_code=201)
def create_archive(
    dormitory_id: DormitoryId, _user: SubscribedUser, db: DbSession, _dormitory: OwnDormitory
) -> ArchiveEntry:
    lock_dormitory(db, dormitory_id)
    require_standard_add_row(db, dormitory_id, "archive")
    row = ArchiveEntry(dormitory_id=dormitory_id)
    db.add(row)
    db.commit()
    db.refresh(row)
    # Legacy-маршрут для внутренних сценариев; карточку не создаёт (#350).
    notification_rules.notify_row_written(
        db, dormitory_id=dormitory_id, table_key="archive", row_id=row.id, actor_id=_user.id
    )
    return row


@router.delete("/archive/rows/{row_id}", status_code=204)
def delete_archive(
    dormitory_id: DormitoryId,
    row_id: ColumnId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> None:
    lock_dormitory(db, dormitory_id)
    require_writable_table(db, dormitory_id, "archive")
    row = get_record(db, dormitory_id, "archive", row_id)
    assert isinstance(row, ArchiveEntry)
    record_changed(db, row, _user.id, kind="deleted", title="Удалена исходная запись архива")
    db.delete(row)
    db.commit()
