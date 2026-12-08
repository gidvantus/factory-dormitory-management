"""Общее оформление таблиц и личные настройки отображения."""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.access import SUBSCRIBED_USER_RESPONSES, OwnDormitory, SubscribedUser
from app.api.organization import NOT_FOUND_RESPONSES, Membership
from app.custom_tab_options import options_for
from app.db import get_db
from app.dormitory_arrivals import arrival_rows
from app.models.custom_tab import CustomTabEntry
from app.models.organization import Organization, OrganizationMember
from app.models.payment import PaymentEntry
from app.models.report import ReportRow
from app.models.table_view import TableView
from app.models.user import User
from app.schemas.user import ErrorResponse
from app.security import ACTIVE_USER_RESPONSES
from app.table_data import (
    DEFAULT_COLUMNS,
    TABLE_MODELS,
    get_custom_tab,
    lock_dormitory,
    require_writable_table,
)
from app.table_views import TableColor

# Общее оформление и масштаб рабочих таблиц требуют `SubscribedUser`.
router = APIRouter(tags=["table-views"], responses={**SUBSCRIBED_USER_RESPONSES})
DbSession = Annotated[Session, Depends(get_db)]
ViewKey = Annotated[str, Path(min_length=1, max_length=120, pattern=r"^[\w.-]+$")]
WidthTableKey = Annotated[
    str, Query(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_-]+(?:[./:][A-Za-z0-9_-]+)*$")
]
ColumnWidth = Annotated[float, Field(strict=True, ge=40, le=1200, allow_inf_nan=False)]
COLUMN_WIDTH_RESPONSES = {
    **ACTIVE_USER_RESPONSES,
    **NOT_FOUND_RESPONSES,
    status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse, "description": "Требуется авторизация"},
}


class ViewState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[str] = Field(default_factory=list, max_length=20000)
    columns: list[str] = Field(default_factory=list, max_length=1000)
    row_colors: dict[str, TableColor] = Field(default_factory=dict, max_length=20000)
    column_colors: dict[str, TableColor] = Field(default_factory=dict, max_length=1000)

    @model_validator(mode="after")
    def valid_keys(self) -> "ViewState":
        for keys in (self.rows, self.columns, self.row_colors, self.column_colors):
            if any(not key or len(key) > 160 for key in keys):
                raise ValueError("Некорректный заголовок строки или столбца")
            if len(keys) != len(set(keys)):
                raise ValueError("Повторяющиеся заголовки")
        return self


class SaveView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    state: ViewState


class TableRowMove(BaseModel):
    source: Annotated[str, Field(min_length=1, max_length=160)] | int
    target: Annotated[str, Field(min_length=1, max_length=160)] | int
    after: bool


class SaveDormitoryView(SaveView):
    row_move: TableRowMove | None = None


def move_table_row(
    db: Session, dormitory_id: int, table_key: str, previous: list[str], move: TableRowMove
) -> list[str]:
    if table_key == "report":
        query = select(ReportRow.id).where(ReportRow.dormitory_id == dormitory_id)
        identifiers = [
            str(key) for key in db.scalars(query.order_by(ReportRow.position, ReportRow.id))
        ]
    elif table_key.startswith("custom_"):
        tab_id = int(table_key[7:])
        tab = get_custom_tab(db, dormitory_id, tab_id, require_table=True)
        options = options_for(tab)
        if options.data_source == "arrival_plan":
            identifiers = [
                row["id"]
                for row in arrival_rows(
                    db, dormitory_id, options.arrival_columns, date(2, 1, 1), date(9998, 12, 31)
                )
            ]
        else:
            query = select(CustomTabEntry.id).where(
                CustomTabEntry.dormitory_id == dormitory_id, CustomTabEntry.tab_id == tab_id
            )
            identifiers = [str(key) for key in db.scalars(query.order_by(CustomTabEntry.id))]
    else:
        model = TABLE_MODELS[table_key]
        query = select(model.id).where(model.dormitory_id == dormitory_id)
        if model is PaymentEntry:
            query = query.where(PaymentEntry.kind == table_key)
        order = model.id.desc() if table_key in {"residents", "inflow", "outflow"} else model.id
        identifiers = [str(key) for key in db.scalars(query.order_by(order))]
    available = set(identifiers)
    source, target = str(move.source), str(move.target)
    if source == target or source not in available or target not in available:
        raise HTTPException(409, "Строки изменились. Обновите таблицу и повторите действие.")
    saved = [key for key in previous if key in available]
    saved_set = set(saved)
    ordered = saved + [key for key in identifiers if key not in saved_set]
    boundary = max(len(saved), ordered.index(source) + 1, ordered.index(target) + 1)
    ordered.remove(source)
    ordered.insert(ordered.index(target) + int(move.after), source)
    result = ordered[:boundary]
    if len(result) > 20000:
        raise HTTPException(422, "Слишком много строк для сохранения порядка")
    return result


class TableZoom(BaseModel):
    model_config = ConfigDict(extra="forbid")
    percent: int = Field(default=100, ge=50, le=200)


class ColumnWidthPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    column_key: str = Field(
        min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_$-]+(?:[.:][A-Za-z0-9_$-]+)*$"
    )
    width: ColumnWidth | None

    @field_validator("column_key")
    @classmethod
    def safe_key(cls, key: str) -> str:
        if key in {"__proto__", "constructor", "prototype"}:
            raise ValueError("Некорректный ключ столбца")
        return key


class TableColumnWidths(BaseModel):
    widths: dict[str, ColumnWidth] = Field(default_factory=dict)


def widths_view_key(membership: OrganizationMember, table_key: str) -> tuple[int, str, str]:
    return membership.organization_id, f"column-widths:user-{membership.user_id}", table_key


@router.get(
    "/table-column-widths", summary="Личная ширина столбцов", responses=COLUMN_WIDTH_RESPONSES
)
def read_column_widths(
    table_key: WidthTableKey, response: Response, membership: Membership, db: DbSession
) -> TableColumnWidths:
    view = db.get(TableView, widths_view_key(membership, table_key))
    response.headers["Cache-Control"] = "private, no-store"
    return TableColumnWidths.model_validate(view.state) if view else TableColumnWidths()


@router.patch(
    "/table-column-widths",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Изменить ширину столбца",
    responses=COLUMN_WIDTH_RESPONSES,
)
def save_column_width(
    table_key: WidthTableKey, payload: ColumnWidthPatch, membership: Membership, db: DbSession
) -> None:
    # Как у масштаба, блокируем пользователя до чтения настройки, даже когда её ещё нет.
    db.scalar(select(User.id).where(User.id == membership.user_id).with_for_update())
    identifier = widths_view_key(membership, table_key)
    view = db.get(TableView, identifier, populate_existing=True)
    settings = TableColumnWidths.model_validate(view.state) if view else TableColumnWidths()
    if settings.widths.get(payload.column_key) == payload.width:
        return
    if payload.width is None:
        del settings.widths[payload.column_key]
    else:
        settings.widths[payload.column_key] = payload.width
    if view is None:
        organization_id, scope, key = identifier
        view = TableView(organization_id=organization_id, scope=scope, table_key=key)
        db.add(view)
    if settings.widths:
        view.state = settings.model_dump()
    else:
        db.delete(view)
    db.commit()


def personal_view_key(
    user: User, organization_id: int, scope: str, key: str
) -> tuple[int, str, str]:
    return organization_id, f"zoom:user-{user.id}:{scope}", key


def save_zoom(
    db: Session, user: User, identifier: tuple[int, str, str], payload: TableZoom
) -> TableZoom:
    db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    row = db.get(TableView, identifier, populate_existing=True)
    if payload.percent == 100:
        if row is not None:
            db.delete(row)
    else:
        if row is None:
            organization_id, scope, key = identifier
            row = TableView(organization_id=organization_id, scope=scope, table_key=key)
            db.add(row)
        row.state = payload.model_dump()
    db.commit()
    return payload


@router.get("/dormitories/{dormitory_id}/table-views/{key}/zoom")
def read_dormitory_zoom(
    key: ViewKey, user: SubscribedUser, dorm: OwnDormitory, db: DbSession
) -> TableZoom:
    row = db.get(
        TableView, personal_view_key(user, dorm.organization_id, f"dormitory-{dorm.id}", key)
    )
    return TableZoom.model_validate(row.state) if row else TableZoom()


@router.put("/dormitories/{dormitory_id}/table-views/{key}/zoom")
def save_dormitory_zoom(
    key: ViewKey, payload: TableZoom, user: SubscribedUser, dorm: OwnDormitory, db: DbSession
) -> TableZoom:
    return save_zoom(
        db,
        user,
        personal_view_key(user, dorm.organization_id, f"dormitory-{dorm.id}", key),
        payload,
    )


@router.get("/personnel/table-views/{key}/zoom")
def read_personnel_zoom(
    key: ViewKey, user: SubscribedUser, membership: Membership, db: DbSession
) -> TableZoom:
    row = db.get(TableView, personal_view_key(user, membership.organization_id, "personnel", key))
    return TableZoom.model_validate(row.state) if row else TableZoom()


@router.put("/personnel/table-views/{key}/zoom")
def save_personnel_zoom(
    key: ViewKey, payload: TableZoom, user: SubscribedUser, membership: Membership, db: DbSession
) -> TableZoom:
    return save_zoom(
        db, user, personal_view_key(user, membership.organization_id, "personnel", key), payload
    )


def response(row: TableView | None) -> dict[str, Any]:
    return {
        "revision": row.revision if row else 0,
        "state": row.state if row else ViewState().model_dump(),
    }


def save(
    db: Session, organization_id: int, scope: str, key: str, payload: SaveView
) -> dict[str, Any]:
    db.scalar(select(Organization).where(Organization.id == organization_id).with_for_update())
    row = db.get(TableView, (organization_id, scope, key), populate_existing=True)
    if payload.revision != (row.revision if row else 0):
        raise HTTPException(
            409, "Оформление изменено в другом окне. Обновите оформление и повторите действие."
        )
    if row is None:
        row = TableView(organization_id=organization_id, scope=scope, table_key=key, revision=0)
        db.add(row)
    row.state = payload.state.model_dump()
    row.revision += 1
    db.commit()
    return response(row)


@router.get("/dormitories/{dormitory_id}/table-views/{key}")
def read_dormitory_view(
    key: ViewKey, _user: SubscribedUser, dorm: OwnDormitory, db: DbSession
) -> dict[str, Any]:
    return response(db.get(TableView, (dorm.organization_id, f"dormitory-{dorm.id}", key)))


@router.put("/dormitories/{dormitory_id}/table-views/{key}")
def save_dormitory_view(
    key: ViewKey,
    payload: SaveDormitoryView,
    _user: SubscribedUser,
    dorm: OwnDormitory,
    db: DbSession,
) -> dict[str, Any]:
    if key not in (*DEFAULT_COLUMNS, "report", "places") and not (
        key.startswith("custom_") and key[7:].isdigit()
    ):
        raise HTTPException(422, "Неизвестная рабочая таблица")
    lock_dormitory(db, dorm.id)
    db.scalar(select(Organization).where(Organization.id == dorm.organization_id).with_for_update())
    current = db.get(
        TableView, (dorm.organization_id, f"dormitory-{dorm.id}", key), populate_existing=True
    )
    if payload.revision != (current.revision if current else 0):
        raise HTTPException(
            409, "Оформление изменено в другом окне. Обновите оформление и повторите действие."
        )
    if payload.row_move:
        if key not in (*TABLE_MODELS, "report") and not key.startswith("custom_"):
            raise HTTPException(422, "Перемещение строк страниц недоступно в этой таблице")
        payload.state.rows = move_table_row(
            db, dorm.id, key, current.state.get("rows", []) if current else [], payload.row_move
        )
    if key in ("report", "places"):
        from app.section_state import require_section_writable

        require_section_writable(db, dorm.id, key)
    else:
        require_writable_table(db, dorm.id, key)
        if payload.state.columns:
            from app.table_data import ensure_columns

            columns = ensure_columns(db, dorm.id, key)
            ranks = {value: index for index, value in enumerate(payload.state.columns)}
            ordered = sorted(
                columns, key=lambda col: (ranks.get(str(col.id), len(ranks) + col.position), col.id)
            )
            for position, column in enumerate(ordered):
                column.position = position
    if key == "report" and payload.state.rows:
        rows = list(
            db.scalars(
                select(ReportRow)
                .where(ReportRow.dormitory_id == dorm.id)
                .order_by(ReportRow.position, ReportRow.id)
            )
        )
        ranks = {value: index for index, value in enumerate(payload.state.rows)}
        for position, row in enumerate(
            sorted(rows, key=lambda row: ranks.get(str(row.id), len(ranks) + row.position))
        ):
            row.position = position
    return save(db, dorm.organization_id, f"dormitory-{dorm.id}", key, payload)


@router.get("/personnel/table-views/{key}")
def read_personnel_view(
    key: ViewKey, _user: SubscribedUser, membership: Membership, db: DbSession
) -> dict[str, Any]:
    return response(db.get(TableView, (membership.organization_id, "personnel", key)))


@router.put("/personnel/table-views/{key}")
def save_personnel_view(
    key: ViewKey, payload: SaveView, _user: SubscribedUser, membership: Membership, db: DbSession
) -> dict[str, Any]:
    return save(db, membership.organization_id, "personnel", key, payload)
