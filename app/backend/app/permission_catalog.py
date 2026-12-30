"""Единый каталог прав организации и уровней «Просмотр / Изменение».

Ключи, подписи, уровни и родительская связь живут здесь, а не в UI и не в
отдельных проверках: API отдаёт этот каталог клиенту, клиент рисует форму по
нему, а сервер проверяет права только по ключам отсюда.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

PermissionLevel = Literal["none", "view", "edit"]

LEVEL_NONE = "none"
LEVEL_VIEW = "view"
LEVEL_EDIT = "edit"
VALID_LEVELS = frozenset({LEVEL_NONE, LEVEL_VIEW, LEVEL_EDIT})
ACTION_LEVELS = frozenset({LEVEL_VIEW, LEVEL_EDIT})


@dataclass(frozen=True)
class CatalogItem:
    key: str
    group: str
    view_label: str | None
    edit_label: str
    levels: tuple[str, ...]
    parent: str | None


CATALOG: tuple[CatalogItem, ...] = (
    CatalogItem(
        key="overview",
        group="Обзор",
        view_label="Обзор",
        edit_label="Изменение обзора",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="dormitories",
        group="Общежития",
        view_label="Общежития",
        edit_label="Управление общежитием",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="table_settings",
        group="Настройки таблиц общежития",
        view_label=None,
        edit_label="Настройки таблиц общежития",
        levels=("edit",),
        parent="dormitories",
    ),
    CatalogItem(
        key="export",
        group="Экспорт общежитий",
        view_label=None,
        edit_label="Экспорт общежитий",
        levels=("edit",),
        parent="dormitories",
    ),
    CatalogItem(
        key="report_structure",
        group="Общий отчёт",
        view_label=None,
        edit_label="Структура общего отчёта",
        levels=("edit",),
        parent="dormitories",
    ),
    CatalogItem(
        key="hostels",
        group="Хостелы",
        view_label="Хостелы",
        edit_label="Управление хостелами",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="personnel",
        group="Персонал",
        view_label="Персонал",
        edit_label="Изменение персонала",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="personnel_card",
        group="Карточка персонала",
        view_label="Карточка персонала",
        edit_label="Изменение карточки персонала",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="import",
        group="Импорт",
        view_label=None,
        edit_label="Импорт",
        levels=("edit",),
        parent="personnel",
    ),
    CatalogItem(
        key="documents",
        group="Документы",
        view_label="Документы",
        edit_label="Изменение документов",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="statistics",
        group="Статистика",
        view_label="Статистика",
        edit_label="Изменение статистики",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="crm_individual",
        group="CRM — физические лица",
        view_label="CRM — физические лица",
        edit_label="Изменение карточек физических лиц",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="crm_legal_entity",
        group="CRM — юридические лица",
        view_label="CRM — юридические лица",
        edit_label="Изменение карточек юридических лиц",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="shop",
        group="Магазин улучшений",
        view_label="Магазин улучшений",
        edit_label="Изменение магазина улучшений",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="organization",
        group="Организация",
        view_label="Организация",
        edit_label="Изменение организации",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="members",
        group="Сотрудники",
        view_label="Сотрудники",
        edit_label="Изменение сотрудников",
        levels=("view", "edit"),
        parent=None,
    ),
    CatalogItem(
        key="profile",
        group="Личные данные",
        view_label="Личные данные",
        edit_label="Изменение личных данных",
        levels=("view", "edit"),
        parent=None,
    ),
)

CATALOG_BY_KEY: dict[str, CatalogItem] = {item.key: item for item in CATALOG}
PERMISSION_KEYS: tuple[str, ...] = tuple(item.key for item in CATALOG)
PAIR_KEYS: frozenset[str] = frozenset(item.key for item in CATALOG if "view" in item.levels)

# Подписи разделов для 403 «Доступ к разделу «...» отключён»: у CRM один
# раздел на два вида карточек, поэтому у ключей crm_* подпись общая.
SECTION_LABELS: dict[str, str] = {
    **{item.key: item.group for item in CATALOG},
    "crm_individual": "CRM",
    "crm_legal_entity": "CRM",
}

ROLE_LEVEL_NONE: PermissionLevel = "none"
ROLE_LEVEL_VIEW: PermissionLevel = "view"
ROLE_LEVEL_EDIT: PermissionLevel = "edit"


def empty_permissions() -> dict[str, PermissionLevel]:
    return dict.fromkeys(PERMISSION_KEYS, ROLE_LEVEL_NONE)


def full_permissions() -> dict[str, PermissionLevel]:
    return dict.fromkeys(PERMISSION_KEYS, ROLE_LEVEL_EDIT)


def has_view(permissions: Mapping[str, str], key: str) -> bool:
    """Уровень view или edit: edit всегда подразумевает просмотр."""
    return permissions.get(key) in ACTION_LEVELS


def has_edit(permissions: Mapping[str, str], key: str) -> bool:
    return permissions.get(key) == ROLE_LEVEL_EDIT


def parent_label(item: CatalogItem) -> str:
    parent = CATALOG_BY_KEY.get(item.parent or "")
    return parent.group if parent is not None else (item.parent or "")


def validate_permissions(values: Mapping[str, object]) -> dict[str, PermissionLevel]:
    """Проверить и нормализовать карту уровней, иначе 422-подобная ValueError.

    Возвращает полную карту по всем ключам каталога: отсутствующие ключи — none.
    Текст ошибок — часть контракта, роут превращает его в HTTPException(422).
    """
    for key in values:
        if key not in CATALOG_BY_KEY:
            raise ValueError(f"Неизвестное право: {key}")

    normalized: dict[str, PermissionLevel] = empty_permissions()
    for key, raw in values.items():
        item = CATALOG_BY_KEY[key]
        if not isinstance(raw, str) or raw not in VALID_LEVELS:
            raise ValueError(f"Недопустимый уровень права «{key}»")
        if raw == ROLE_LEVEL_VIEW and "view" not in item.levels:
            raise ValueError(f"Недопустимый уровень права «{key}»")
        normalized[key] = raw  # type: ignore[assignment]

    for item in CATALOG:
        if item.parent is None:
            continue
        if normalized[item.key] == ROLE_LEVEL_NONE:
            continue
        if not has_view(normalized, item.parent):
            raise ValueError(
                f"Право «{item.edit_label}» требует просмотра раздела «{parent_label(item)}»"
            )
    return normalized
