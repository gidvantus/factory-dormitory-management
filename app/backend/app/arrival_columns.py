"""Структура вкладки предприезда следует за формой плана своей организации."""

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.arrival_settings import configuration_for
from app.dormitory_arrivals import form_fields
from app.models.arrival_plan import ArrivalSettings
from app.models.custom_tab import CustomTab
from app.models.dormitory import Dormitory
from app.models.table_column import TableColumn
from app.schemas.custom_tab import TabOptions
from app.table_data import columns_for


def _apply(
    db: Session, tab: CustomTab, options: TabOptions, settings: ArrivalSettings | None
) -> None:
    config = configuration_for(settings)
    definitions = form_fields(config)
    choices = {
        f"{field['scope']}:{field['id']}": field["options"]
        for field in config["fields"]
        if field["type"] == "select"
    }
    columns = columns_for(db, tab.dormitory_id, tab.table_key)
    previous = TabOptions.model_validate(tab.options or {})
    # ID источника не меняется при переименовании. Не доверяем привязкам из формы
    # настроек общежития, включая устаревшие назначения из старого конструктора.
    saved = {**previous.arrival_hidden_columns, **previous.arrival_columns}
    by_field = {
        saved[str(col.id)]: col
        for col in columns
        if str(col.id) in saved and col.kind != "action" and not col.fill
    }
    # При повторном подключении источника к пустой ручной таблице используем
    # одноимённые столбцы того же типа. У списков должен совпасть набор вариантов.
    by_label = {
        (col.name, col.kind, tuple(item["label"] for item in col.options)): col
        for col in columns
        if str(col.id) not in saved and not col.builtin_key and not col.fill
    }
    active: dict[str, TableColumn] = {}
    for position, field in enumerate(definitions):
        source = field["id"]
        kind = field["kind"] if field["kind"] not in ("textarea", "time") else "text"
        column = by_field.get(source) or by_label.get(
            (field["label"], kind, tuple(choices.get(source, [])))
        )
        if column is None:
            column = TableColumn(dormitory_id=tab.dormitory_id, table_key=tab.table_key)
            db.add(column)
        column.name = field["label"]
        column.position = position
        column.kind = kind
        column.archived = False
        option_ids = {item["label"]: item["id"] for item in column.options or []}
        column.options = [
            {"id": option_ids.get(label) or str(uuid4()), "label": label, "archived": False}
            for label in choices.get(source, [])
        ]
        active[source] = column
    # Не удаляем столбцы прежней схемы. Скрытые в форме поля можно вернуть
    # с прежними ID, цветом и шириной. Значения всегда читаются из плана.
    retained = {f"{field['scope']}:{field['id']}" for field in config["fields"]} | {"full_name"}
    visible = set(active.values())
    for column in columns:
        if column not in visible:
            column.archived = True
    db.flush()
    options.arrival_columns = {str(col.id): source for source, col in active.items()}
    options.arrival_hidden_columns = {
        str(col.id): source
        for source, col in by_field.items()
        if source not in active and source in retained
    }
    options.arrival_schema_revision = settings.revision if settings else 0
    tab.table_created = True
    tab.options = options.model_dump()
    db.flush()


def configure_arrival_columns(db: Session, tab: CustomTab, options: TabOptions) -> None:
    """Создание или переключение источника в транзакции настроек общежития."""
    dorm = db.get(Dormitory, tab.dormitory_id)
    assert dorm is not None
    _apply(db, tab, options, db.get(ArrivalSettings, dorm.organization_id))


def ensure_arrival_columns(db: Session, tabs: list[CustomTab], dorm: Dormitory) -> bool:
    """Актуализируем только открываемые вкладки с устаревшей версией формы."""
    candidates = [
        tab
        for tab in tabs
        if tab.dormitory_id == dorm.id and (tab.options or {}).get("data_source") == "arrival_plan"
    ]
    if not candidates:
        return False
    settings = db.get(ArrivalSettings, dorm.organization_id)
    revision = settings.revision if settings else 0
    stale = [tab.id for tab in candidates if tab.options.get("arrival_schema_revision") != revision]
    if not stale:
        return False
    # При одновременном открытии старой вкладки два запроса могут увидеть
    # старую версию. После блокировки перечитываем сохранённые ID столбцов.
    locked = list(
        db.scalars(
            select(CustomTab)
            .where(CustomTab.dormitory_id == dorm.id, CustomTab.id.in_(stale))
            .order_by(CustomTab.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    changed = False
    for tab in locked:
        options = TabOptions.model_validate(tab.options)
        version = options.arrival_schema_revision
        if options.data_source == "arrival_plan" and (version is None or version < revision):
            _apply(db, tab, options, settings)
            changed = True
    return changed
