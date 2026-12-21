"""Транзакционный конструктор структуры общежития."""

import hashlib
import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import read_cache
from app.access import SUBSCRIBED_USER_RESPONSES, OwnDormitory, SubscribedUser, own_dormitory
from app.api.custom_tabs import RESERVED_NAMES, tab_responses
from app.api.organization import Membership
from app.api.sections import metadata, section_keys
from app.api.table_columns import prepare_options, update_column_options
from app.arrival_columns import ensure_arrival_columns
from app.cell_fill import assign_fill, refresh_copies, validate_fills
from app.custom_system_columns import ensure_custom_system_columns
from app.custom_tab_options import (
    initialize_options,
    options_for,
    resolve_date_name,
    validate_options,
)
from app.db import get_db
from app.models.custom_tab import CustomTab
from app.models.dormitory import Dormitory
from app.models.table_column import TableColumn
from app.outflow_fields import manual_outflow_columns
from app.schemas.custom_tab import CreateTabRequest, TabOptions
from app.schemas.table_column import CellFill, ColumnRequest, ColumnResponse
from app.schemas.transfer_columns import TransferColumnChoice, TransferColumnUpdate, TransferTable
from app.section_state import (
    SECTIONS,
    STANDARD_ADD_ROW_SECTIONS,
    STANDARD_CLEAR_LIST_DEFAULTS,
    locked_dormitory,
    require_section,
    section_ancestors,
    section_parents,
    section_status,
)
from app.standard_period_filters import PeriodFilterInput, period_filter_views, save_period_filters
from app.tab_catalog import normalized_name
from app.tab_tree import all_tabs, delete_tabs, descendants
from app.table_data import (
    DEFAULT_COLUMNS,
    column_dependencies,
    column_type_change_reason,
    columns_for,
    ensure_columns,
    ensure_columns_bulk,
    require_column_type_change,
    require_system_named_unchanged,
    require_writable_table,
    system_named_column,
)
from app.transfer_columns import TransferColumns

router = APIRouter(
    prefix="/dormitories/{dormitory_id}/settings",
    tags=["dormitory-settings"],
    responses={**SUBSCRIBED_USER_RESPONSES},
)
DbSession = Annotated[Session, Depends(get_db)]
EntityId = Annotated[int, Path(ge=1, le=2147483647)]
TransferDormitoryId = Annotated[int | None, Query(ge=1, le=2147483647)]


def transfer_columns(
    db: Session,
    dormitory_id: int,
    source: TransferTable,
    target: TransferTable,
    target_dormitory_id: int | None,
    membership: Membership,
    *,
    writable: bool,
) -> TransferColumns:
    destination = target_dormitory_id or dormitory_id
    if destination != dormitory_id:
        if (source, target) != ("residents", "residents"):
            raise HTTPException(422, "Выберите перенос между общежитиями")
        own_dormitory(db, destination, membership)
    elif (source, target) not in {
        ("residents", "outflow"),
        ("residents", "advance"),
        ("residents", "settlement"),
        ("inflow", "residents"),
        ("inflow", "outflow"),
    }:
        raise HTTPException(422, "Выберите направление переноса")
    for ident in sorted({dormitory_id, destination}):
        locked_dormitory(db, ident)
    require_section(db, dormitory_id, source, writable=writable)
    require_section(db, destination, target, writable=writable)
    sources = ensure_columns(db, dormitory_id, source)
    targets = ensure_columns(db, destination, target)
    return TransferColumns(
        db, sources, targets, manual_outflow_columns(targets) if target == "outflow" else None
    )


@router.get("/transfer-columns", response_model=list[TransferColumnChoice])
def read_transfer_columns(
    dormitory_id: EntityId,
    source: TransferTable,
    target: TransferTable,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    _dormitory: OwnDormitory,
    target_dormitory_id: TransferDormitoryId = None,
) -> list[TransferColumnChoice]:
    mapping = transfer_columns(
        db, dormitory_id, source, target, target_dormitory_id, membership, writable=False
    )
    result = mapping.choices()
    db.commit()
    return result


@router.put("/transfer-columns", status_code=204)
def write_transfer_columns(
    dormitory_id: EntityId,
    source: TransferTable,
    target: TransferTable,
    payload: TransferColumnUpdate,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    _dormitory: OwnDormitory,
    target_dormitory_id: TransferDormitoryId = None,
) -> None:
    mapping = transfer_columns(
        db, dormitory_id, source, target, target_dormitory_id, membership, writable=True
    )
    mapping.save(payload.mappings)
    db.commit()


class SettingColumn(ColumnRequest):
    id: int | None = Field(default=None, ge=1)
    archived: bool = False
    # Признак приходит в GET-снимке; при обратной записи настроек игнорируется.
    system_named: bool = False


class TableSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=80)
    columns: list[SettingColumn]


class TabSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    parent_key: str | None = None
    is_active: bool = True
    options: TabOptions | None = None
    date_column_name: str | None = Field(default=None, max_length=120)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        return CreateTabRequest.name_not_blank(value)


class ExchangeOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    import_enabled: bool = True
    export_enabled: bool = True


class SaveSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(min_length=64, max_length=64)
    tables: list[TableSetting] = Field(default_factory=list)
    tabs: list[TabSetting] = Field(default_factory=list)
    sections: dict[str, Literal["active", "hidden"]] = Field(default_factory=dict)
    deleted: list[str] = Field(default_factory=list)
    exchange_options: dict[str, ExchangeOptions] = Field(default_factory=dict)
    standard_clear_list: dict[str, bool] = Field(default_factory=dict)
    standard_add_row: dict[str, bool] = Field(default_factory=dict)
    standard_period_filters: dict[str, PeriodFilterInput] = Field(default_factory=dict)


def settings_snapshot(
    db: Session, dormitory_id: int, *, lock: bool = True, dorm: Dormitory | None = None
) -> dict[str, Any]:
    # `lock=True` — запись: проверка зависимостей держит `organizations FOR UPDATE`, чтобы
    # параллельное сохранение конструктора не сослалось на удаляемую вкладку/раздел.
    # `lock=False` — только чтение: ответ GET не должен ждать блокировку организации.
    # `dorm` передаёт уже заблокированное общежитие: сохранение держит его с начала
    # транзакции, и второй `SELECT ... FOR UPDATE` на каждый снимок не нужен (#310).
    dorm = dorm or locked_dormitory(db, dormitory_id)
    sections = metadata(db, dormitory_id, lock=lock, dormitory=dorm)
    default_keys = [
        key
        for key in DEFAULT_COLUMNS
        if not any(
            section_status(dorm, ancestor) == "deleted" for ancestor in section_ancestors(dorm, key)
        )
    ]
    ensured = ensure_columns_bulk(db, dormitory_id, default_keys)
    tabs = read_cache.tabs(db, dormitory_id)
    ensure_arrival_columns(db, tabs, dorm)
    by_table = read_cache.columns_by_table(db, dormitory_id)
    rows_by_key: dict[str, list[TableColumn]] = {key: ensured.get(key, []) for key in default_keys}
    for tab in tabs:
        rows_by_key.setdefault(tab.table_key, by_table.get(tab.table_key, []))
    tables: dict[str, list[dict[str, Any]]] = {}
    for key, columns in rows_by_key.items():
        tables[key] = []
        for col in columns:
            used_by = column_dependencies(db, col, lock=lock)
            tables[key].append(
                {
                    **ColumnResponse.model_validate(col).model_dump(),
                    "used_by": used_by,
                    "system_named": system_named_column(col),
                    "type_change_reason": column_type_change_reason(
                        db, col, lock=lock, dependencies=used_by
                    ),
                }
            )
    tab_data = [item.model_dump() for item in tab_responses(db, dormitory_id, tabs, lock=lock)]
    section_data = [item.model_dump() for item in sections]
    rules = [
        {"id": row.id, "name": row.name, "formula": row.formula, "link": row.link}
        for row in read_cache.report_rows(db, dormitory_id)
    ]
    configuration = {
        "exchange_options": dorm.exchange_options or {},
        "standard_clear_list": dorm.standard_clear_list or {},
        "standard_add_row": dorm.standard_add_row or {},
        "standard_period_filters": dorm.standard_period_filters or {},
        "tables": tables,
        "tabs": [
            {
                key: value
                for key, value in tab.items()
                if key not in ("has_data", "delete_block_reason")
            }
            for tab in tab_data
        ],
        "sections": [
            {
                key: value
                for key, value in section.items()
                if key not in ("has_data", "delete_block_reason")
            }
            for section in section_data
        ],
        "rules": rules,
    }
    revision = hashlib.sha256(
        json.dumps(configuration, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    return {
        "exchange_options": dorm.exchange_options or {},
        "standard_clear_list": dorm.standard_clear_list or {},
        "standard_add_row": dorm.standard_add_row or {},
        "standard_period_filters": {
            key: value.model_dump()
            for key, value in period_filter_views(db, [dorm])[dorm.id].items()
        },
        "revision": revision,
        "tables": tables,
        "tabs": tab_data,
        "sections": section_data,
        "rules": rules,
    }


@router.get("")
def read_settings(
    dormitory_id: EntityId, _user: SubscribedUser, db: DbSession, _dormitory: OwnDormitory
) -> dict[str, Any]:
    result = settings_snapshot(db, dormitory_id, lock=False)
    db.commit()
    return result


def save_table(
    db: Session,
    dormitory_id: int,
    key: str,
    payload: TableSetting,
    *,
    options: TabOptions | None = None,
) -> tuple[list[tuple[TableColumn, CellFill | None]], dict[int, int]]:
    require_writable_table(db, dormitory_id, key)
    existing = {col.id: col for col in columns_for(db, dormitory_id, key)}
    ids = [col.id for col in payload.columns if col.id is not None]
    if len(set(ids)) != len(ids) or set(ids) != existing.keys():
        raise HTTPException(409, "Список столбцов изменился. Обновите настройки.")
    names: set[str] = set()
    fills: list[tuple[TableColumn, CellFill | None]] = []
    mapping: dict[int, int] = {}
    temporary: list[tuple[int, TableColumn]] = []
    for position, item in enumerate(payload.columns):
        if not item.archived:
            name = normalized_name(item.name)
            if name in names:
                raise HTTPException(409, "Названия видимых столбцов не должны повторяться")
            names.add(name)
        column = existing.get(item.id) if item.id else None
        if column:
            require_system_named_unchanged(column, name=item.name, kind=item.kind)
            require_column_type_change(db, column, item.kind)
            if (
                item.archived
                and not column.archived
                and (used := column_dependencies(db, column, include_fill=False))
            ):
                raise HTTPException(
                    409, f"Столбец «{column.name}» используется в отчёте: {', '.join(used)}"
                )
            update_column_options(item, column)
        else:
            if item.kind in ("action", "hostel"):
                raise HTTPException(422, "Выберите тип данных нового столбца")
            column = TableColumn(
                dormitory_id=dormitory_id, table_key=key, options=prepare_options(item, None)
            )
            db.add(column)
        column.name, column.kind, column.position, column.archived = (
            item.name,
            item.kind,
            position,
            item.archived,
        )
        if "fill" in item.model_fields_set:
            fills.append((column, item.fill))
        if item.client_id is not None:
            if item.id is not None or any(key == item.client_id for key, _ in temporary):
                raise HTTPException(422, "Некорректный временный идентификатор столбца")
            temporary.append((item.client_id, column))
    if key.startswith("custom_"):
        tab = db.get(CustomTab, int(key.removeprefix("custom_")))
        assert tab is not None
        if not tab.table_created and any(not col.archived for col in payload.columns):
            tab.table_created = True
            db.add(
                TableColumn(
                    dormitory_id=dormitory_id,
                    table_key=key,
                    builtin_key="action_delete",
                    name="Удалить",
                    kind="action",
                    position=len(payload.columns),
                    options=[],
                    archived=False,
                )
            )
            db.flush()
            effective = options if options is not None else options_for(tab)
            if (
                tab.kind != "archive"
                and effective.table_format == "list"
                and effective.data_source != "arrival_plan"
            ):
                ensure_custom_system_columns(db, dormitory_id, key)
    db.flush()
    from app.table_views import clear_view_order

    dorm = db.get(Dormitory, dormitory_id)
    assert dorm is not None
    clear_view_order(db, dorm.organization_id, f"dormitory-{dormitory_id}", key, "columns")
    mapping.update({key: column.id for key, column in temporary})
    return fills, mapping


@router.put("")
def write_settings(
    dormitory_id: EntityId,
    payload: SaveSettings,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> dict[str, Any]:
    dorm = locked_dormitory(db, dormitory_id)
    try:
        current = settings_snapshot(db, dormitory_id, dorm=dorm)
        if current["revision"] != payload.revision:
            raise HTTPException(
                409, "Структуру изменили в другом окне. Обновите настройки и повторите изменения."
            )
        if any(
            key not in SECTIONS or key in {"movement", "payments"}
            for key in payload.exchange_options
        ):
            raise HTTPException(422, "Выберите таблицу для настройки импорта и экспорта")
        dorm.exchange_options = {
            **(dorm.exchange_options or {}),
            **{key: value.model_dump() for key, value in payload.exchange_options.items()},
        }
        if payload.standard_clear_list.keys() - STANDARD_CLEAR_LIST_DEFAULTS.keys():
            raise HTTPException(422, "Выберите стандартную таблицу со списком записей")
        dorm.standard_clear_list = {
            **(dorm.standard_clear_list or {}),
            **payload.standard_clear_list,
        }
        if payload.standard_add_row.keys() - STANDARD_ADD_ROW_SECTIONS:
            raise HTTPException(422, "Выберите стандартную таблицу с добавлением строк")
        dorm.standard_add_row = {**(dorm.standard_add_row or {}), **payload.standard_add_row}
        if len({item.key for item in payload.tabs}) != len(payload.tabs) or len(
            {item.key for item in payload.tables}
        ) != len(payload.tables):
            raise HTTPException(422, "Вкладка указана дважды")
        tree = all_tabs(db, dormitory_id)
        by_key = {tab.table_key: tab for tab in tree}
        parents = section_parents(dorm)
        states = dict(dorm.section_states)
        # Restores happen before editing; hides happen after editing in this transaction.
        for key, state in payload.sections.items():
            if key not in SECTIONS:
                raise HTTPException(422, "Неизвестная стандартная вкладка")
            if state == "hidden" and section_status(dorm, key) == "deleted":
                raise HTTPException(409, "Сначала добавьте вкладку обратно")
            if state == "active":
                if section_status(dorm, key) == "deleted" and key in ("movement", "payments"):
                    for child in section_keys(key, parents)[1:]:
                        states.pop(child, None)
                states[key] = state
        dorm.section_states = states
        for setting in payload.tabs:
            if setting.key in by_key:
                existing_tab = by_key[setting.key]
                actual_parent = (
                    f"custom_{existing_tab.parent_id}"
                    if existing_tab.parent_id
                    else existing_tab.parent_section
                )
                if setting.parent_key != actual_parent:
                    raise HTTPException(422, "Перемещение вкладок не поддерживается")
                existing_tab.name = setting.name
                if setting.is_active:
                    existing_tab.is_active = True
        db.flush()
        pending = [item for item in payload.tabs if item.key not in by_key]
        aliases: dict[str, str] = {}
        while pending:
            progress = False
            for item in pending[:]:
                if not item.key.startswith("new_"):
                    raise HTTPException(404, "Вкладка не найдена")
                parent = aliases.get(item.parent_key or "", item.parent_key)
                if parent and parent.startswith("new_"):
                    continue
                name = CreateTabRequest.name_not_blank(item.name)
                if parent and parent not in SECTIONS and parent not in by_key:
                    raise HTTPException(422, "Родительская вкладка не найдена")
                if parent:
                    require_writable_table(db, dormitory_id, parent) if parent.startswith(
                        "custom_"
                    ) else None
                    if parent in SECTIONS:
                        from app.section_state import require_section_writable

                        require_section_writable(db, dormitory_id, parent)
                tab = CustomTab(
                    dormitory_id=dormitory_id,
                    name=name,
                    parent_id=by_key[parent].id if parent in by_key else None,
                    parent_section=parent if parent in SECTIONS else None,
                    is_active=item.is_active,
                )
                db.add(tab)
                db.flush()
                if tab.parent_id:
                    assert parent is not None
                    by_key[parent].is_group = True
                    db.flush()
                aliases[item.key] = tab.table_key
                by_key[tab.table_key] = tab
                pending.remove(item)
                progress = True
            if not progress:
                raise HTTPException(422, "Родительские вкладки образуют круг")
        for item in payload.tabs:
            tab = by_key[aliases.get(item.key, item.key)]
            tab.name = CreateTabRequest.name_not_blank(item.name)
            if item.is_active:
                tab.is_active = True
        db.flush()
        pending_fills: list[tuple[TableColumn, CellFill | None]] = []
        column_mapping: dict[int, int] = {}
        # `tabs[].options` применяются после таблиц; формат новой таблицы решается
        # по действующим опциям из этого же запроса, а не по устаревшим в БД.
        tab_options = {
            by_key[aliases.get(item.key, item.key)].table_key: item.options
            for item in payload.tabs
            if item.options is not None
        }
        if payload.tables:
            from app.table_views import prefetch_views

            prefetch_views(db, dorm.organization_id, f"dormitory-{dormitory_id}")
        for table in payload.tables:
            key = aliases.get(table.key, table.key)
            if key not in DEFAULT_COLUMNS and key not in by_key:
                raise HTTPException(422, "Таблица не найдена")
            if key in by_key:
                options = tab_options.get(key) or options_for(by_key[key])
                if options.data_source == "arrival_plan":
                    # От клиентов прежней версии может прийти ручная структура.
                    # Состав столбцов определяет только форма заезда организации.
                    continue
            # Стандартные столбцы уже обеспечены предполётным снимком. Исключение —
            # раздел, восстановленный этим же запросом: его столбцов в снимке нет.
            if key in DEFAULT_COLUMNS and key not in current["tables"]:
                ensure_columns(db, dormitory_id, key)
            fills, mapping = save_table(db, dormitory_id, key, table, options=tab_options.get(key))
            if column_mapping.keys() & mapping.keys():
                raise HTTPException(422, "Временные идентификаторы столбцов повторяются")
            pending_fills.extend(fills)
            column_mapping.update(mapping)
        save_period_filters(db, dorm, payload.standard_period_filters, column_mapping)
        changed_fills = [
            column for column, fill in pending_fills if assign_fill(column, fill, column_mapping)
        ]
        validate_fills(db, dormitory_id)
        refresh_copies(db, dormitory_id, changed_fills)
        for item in payload.tabs:
            tab = by_key[aliases.get(item.key, item.key)]
            if item.options is not None:
                options = item.options
                if not tab.table_created:
                    initialize_options(db, tab, options)
                    options = options_for(tab)
                if item.date_column_name and options.data_source != "arrival_plan":
                    options = options.model_copy(
                        update={"date_column_id": resolve_date_name(db, tab, item.date_column_name)}
                    )
                validate_options(db, tab, options)
                tab.options = options.model_dump()
            tab.is_active = item.is_active
        for tab in by_key.values():
            validate_options(db, tab, options_for(tab))
        dorm.section_states = {**dorm.section_states, **payload.sections}
        db.flush()
        # Validate sibling names against both built-in and custom tabs.
        names: set[tuple[str | None, str]] = set()
        for key, name in SECTIONS.items():
            if section_status(dorm, key) != "deleted":
                names.add((parents.get(key), normalized_name(name)))
        for tab in by_key.values():
            parent_key = f"custom_{tab.parent_id}" if tab.parent_id else tab.parent_section
            pair = (parent_key, normalized_name(tab.name))
            if pair in names or (not parent_key and pair[1] in RESERVED_NAMES):
                raise HTTPException(409, f"Вкладка «{tab.name}» с таким названием уже есть")
            names.add(pair)
        # Снимок для проверки удалений считается один раз до цикла: внутри
        # цикла он повторялся на каждую удаляемую вкладку (#310).
        if payload.deleted:
            fresh = settings_snapshot(db, dormitory_id, dorm=dorm)
            for key in payload.deleted:
                if key in SECTIONS:
                    section = next(item for item in fresh["sections"] if item["key"] == key)
                    if section["delete_block_reason"]:
                        raise HTTPException(409, section["delete_block_reason"])
                    keys = section_keys(key, parents)
                    delete_tabs(
                        db,
                        descendants(
                            all_tabs(db, dormitory_id),
                            {
                                tab.id
                                for tab in all_tabs(db, dormitory_id)
                                if tab.parent_section in keys
                            },
                        ),
                    )
                    for column in db.scalars(
                        select(TableColumn).where(
                            TableColumn.dormitory_id == dormitory_id,
                            TableColumn.table_key.in_(keys),
                        )
                    ):
                        db.delete(column)
                    dorm.section_states = {**dorm.section_states, **dict.fromkeys(keys, "deleted")}
                elif key in by_key:
                    deleted_tab = next(
                        (tab for tab in fresh["tabs"] if tab["table_key"] == key), None
                    )
                    if deleted_tab is None:
                        continue
                    if deleted_tab["delete_block_reason"]:
                        raise HTTPException(409, deleted_tab["delete_block_reason"])
                    delete_tabs(db, descendants(all_tabs(db, dormitory_id), {by_key[key].id}))
                else:
                    raise HTTPException(404, "Удаляемая вкладка не найдена")
        db.flush()
        result = settings_snapshot(db, dormitory_id, dorm=dorm)
        db.commit()
        return result
    except (HTTPException, ValueError):
        db.rollback()
        raise
