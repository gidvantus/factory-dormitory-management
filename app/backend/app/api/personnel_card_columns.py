"""Назначение столбцов таблиц полям карточки сотрудника."""

from collections import defaultdict
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.access import (
    DORMITORY_NOT_FOUND_DETAIL,
    SUBSCRIBED_USER_RESPONSES,
    DbSession,
    SubscribedUser,
    scoped_dormitories,
)
from app.api.organization import Membership
from app.employee_card_columns import (
    CARD_COLUMN_KINDS,
    CARD_COLUMN_PREFIX,
    apply_card_mappings,
    configured_fields,
)
from app.models.custom_tab import CustomTab
from app.models.dormitory import Dormitory
from app.models.table_column import TableColumn
from app.personnel import identity_lock
from app.section_state import SECTIONS, section_ancestors, section_status
from app.table_data import columns_for_dormitories

router = APIRouter(
    prefix="/personnel/card-columns",
    tags=["personnel"],
    responses=SUBSCRIBED_USER_RESPONSES,
)
STANDARD_SOURCES = ("residents", "inflow", "outflow", "archive")
CardField = Literal["full_name", "personnel_number", "phone"]
ColumnId = Annotated[int, Field(ge=1, le=2147483647, strict=True)]


class CardColumnsMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dormitory_id: ColumnId
    table_key: str = Field(pattern=r"^(residents|inflow|outflow|archive|custom_[1-9][0-9]{0,9})$")
    fields: dict[CardField, ColumnId]


class CardColumnsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mappings: list[CardColumnsMapping] = Field(max_length=5000)


class SourceColumn(BaseModel):
    id: int
    name: str
    kind: str


class SourceTable(BaseModel):
    key: str
    name: str
    columns: list[SourceColumn]
    fields: dict[str, int]


class SourceDormitory(BaseModel):
    id: int
    name: str
    client_name: str
    tables: list[SourceTable]


class CardColumnsCatalog(BaseModel):
    dormitories: list[SourceDormitory]


class CardColumnsResult(BaseModel):
    updated_cards: int


def section_active(dormitory: Dormitory, key: str) -> bool:
    return all(
        section_status(dormitory, item) == "active" for item in section_ancestors(dormitory, key)
    )


def source_tabs(dormitory: Dormitory, tabs: list[CustomTab]) -> dict[str, str]:
    """Таблицы, у которых видима вся цепочка родительских вкладок."""
    by_id = {tab.id: tab for tab in tabs}
    result: dict[str, str] = {}
    for tab in tabs:
        if (
            not tab.table_created
            or tab.kind == "archive"
            or (tab.options or {}).get("data_source") == "arrival_plan"
        ):
            continue
        current = tab
        seen: set[int] = set()
        while current.is_active and current.id not in seen:
            seen.add(current.id)
            if current.parent_section and not section_active(dormitory, current.parent_section):
                break
            if current.parent_id is None:
                result[tab.table_key] = tab.name
                break
            parent = by_id.get(current.parent_id)
            if parent is None:
                break
            current = parent
    return result


def source_tables(dormitory: Dormitory, tabs: list[CustomTab]) -> dict[str, str]:
    if dormitory.is_archived:
        return {}
    return {
        **{key: SECTIONS[key] for key in STANDARD_SOURCES if section_active(dormitory, key)},
        **source_tabs(dormitory, tabs),
    }


def tabs_for(db: DbSession, dormitory_ids: list[int]) -> dict[int, list[CustomTab]]:
    result: dict[int, list[CustomTab]] = defaultdict(list)
    for tab in db.scalars(
        select(CustomTab).where(CustomTab.dormitory_id.in_(dormitory_ids)).order_by(CustomTab.id)
    ):
        result[tab.dormitory_id].append(tab)
    return result


def available_column(column: TableColumn) -> bool:
    return not column.archived and not column.fill and column.kind in ("text", "number")


@router.get("", response_model=CardColumnsCatalog)
def read_card_columns(
    _user: SubscribedUser, membership: Membership, db: DbSession
) -> CardColumnsCatalog:
    dormitories = scoped_dormitories(db, membership.organization_id)
    ids = [dormitory.id for dormitory in dormitories if not dormitory.is_archived]
    tabs = tabs_for(db, ids)
    columns = columns_for_dormitories(db, ids)
    result: list[SourceDormitory] = []
    for dormitory in dormitories:
        sources = []
        for key, name in source_tables(dormitory, tabs.get(dormitory.id, [])).items():
            candidates = columns.get((dormitory.id, key), [])
            sources.append(
                SourceTable(
                    key=key,
                    name=name,
                    columns=[
                        SourceColumn(id=column.id, name=column.name, kind=column.kind)
                        for column in candidates
                        if available_column(column)
                    ],
                    fields=configured_fields(dormitory, key),
                )
            )
        if sources:
            result.append(
                SourceDormitory(
                    id=dormitory.id,
                    name=dormitory.name,
                    client_name=dormitory.client_name,
                    tables=sources,
                )
            )
    return CardColumnsCatalog(dormitories=result)


@router.put("", response_model=CardColumnsResult)
def write_card_columns(
    payload: CardColumnsUpdate, user: SubscribedUser, membership: Membership, db: DbSession
) -> CardColumnsResult:
    requested = {(item.dormitory_id, item.table_key) for item in payload.mappings}
    if len(requested) != len(payload.mappings):
        raise HTTPException(422, "Настройку одной таблицы передайте один раз")
    if not requested:
        return CardColumnsResult(updated_cards=0)
    dormitory_ids = [item.id for item in scoped_dormitories(db, membership.organization_id)]
    edited = {dormitory_id for dormitory_id, _ in requested}
    if not edited.issubset(dormitory_ids):
        raise HTTPException(404, DORMITORY_NOT_FOUND_DETAIL)
    # Запись строк также берёт замок общежития перед замком карточек.
    dormitories = {
        dormitory.id: dormitory
        for dormitory in db.scalars(
            select(Dormitory)
            .where(
                Dormitory.id.in_(edited), Dormitory.organization_id == membership.organization_id
            )
            .order_by(Dormitory.id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    }
    if dormitories.keys() != edited:
        raise HTTPException(404, DORMITORY_NOT_FOUND_DETAIL)
    tabs = tabs_for(db, list(edited))
    columns_by_table = columns_for_dormitories(db, edited)
    sources = {
        dormitory.id: source_tables(dormitory, tabs.get(dormitory.id, []))
        for dormitory in dormitories.values()
    }
    changed: set[tuple[int, str]] = set()
    for item in payload.mappings:
        if item.table_key not in sources[item.dormitory_id]:
            raise HTTPException(422, "Выберите действующую таблицу этого общежития")
        dormitory = dormitories[item.dormitory_id]
        previous = configured_fields(dormitory, item.table_key)
        fields: dict[str, int] = dict(item.fields.items())
        if previous == fields:
            continue
        columns = {
            column.id: column
            for column in columns_by_table.get((item.dormitory_id, item.table_key), [])
            if available_column(column)
        }
        if len(set(item.fields.values())) != len(item.fields):
            raise HTTPException(422, "Один столбец нельзя назначить нескольким полям карточки")
        for field, column_id in item.fields.items():
            if previous.get(field) == column_id:
                continue
            if column_id not in columns or columns[column_id].kind not in CARD_COLUMN_KINDS[field]:
                raise HTTPException(422, "Выберите столбцы подходящего типа из этой таблицы")
        mappings = dict(dormitory.transfer_column_mappings or {})
        key = CARD_COLUMN_PREFIX + item.table_key
        if fields:
            mappings[key] = fields
            changed.add((item.dormitory_id, item.table_key))
        else:
            mappings.pop(key, None)
        dormitory.transfer_column_mappings = mappings
    db.flush()
    updated = 0
    if changed:
        identity_lock(db)
        updated = apply_card_mappings(db, dormitory_ids, changed, user.id)
    db.commit()
    return CardColumnsResult(updated_cards=updated)
