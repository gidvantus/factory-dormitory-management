"""Эффективные права ролей организации: единственный источник проверок."""

from collections.abc import Mapping
from typing import Annotated

from fastapi import Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.access import SUBSCRIBED_USER_RESPONSES, DbSession, SubscribedUser
from app.api.organization import Membership
from app.models.organization import OrganizationMember
from app.models.role_permission import OrganizationRole, RolePermission
from app.models.user import User
from app.permission_catalog import (
    PERMISSION_KEYS,
    PermissionLevel,
    empty_permissions,
    full_permissions,
    has_edit,
    has_view,
)
from app.schemas.role_permission import ExchangePermissions
from app.schemas.user import ErrorResponse

IMPORT_FORBIDDEN_DETAIL = "Нет права на импорт данных"
EXPORT_FORBIDDEN_DETAIL = "Нет права на экспорт данных"
ORGANIZATION_ACCESS_FORBIDDEN_DETAIL = "Недостаточно прав"
ROLE_NAME_REQUIRED_DETAIL = "Укажите название роли"
ROLE_NAME_DUPLICATE_DETAIL = "Роль с таким названием уже есть"
ROLE_NOT_FOUND_DETAIL = "Роль не найдена"
ROLE_OWNER_IMMUTABLE_DETAIL = "Роль владельца изменить нельзя"
ROLE_ASSIGNED_DETAIL = "Роль назначена сотрудникам"

OWNER_ROLE_CODE = "owner"
SYSTEM_ROLE_NAMES: dict[str, str] = {
    "owner": "Владелец",
    "admin": "Администратор",
    "manager": "Менеджер",
    "commandant": "Комендант",
}

# Наборы по умолчанию для новой организации (пункт 2 постановки).
NEW_ADMIN_LEVELS: dict[str, PermissionLevel] = full_permissions()

NEW_MANAGER_LEVELS: dict[str, PermissionLevel] = {
    **empty_permissions(),
    "overview": "edit",
    "dormitories": "edit",
    "table_settings": "edit",
    "export": "edit",
    "report_structure": "edit",
    "hostels": "edit",
    "personnel": "edit",
    "personnel_card": "edit",
    "import": "edit",
    "statistics": "edit",
    "crm_individual": "edit",
    "crm_legal_entity": "edit",
    "shop": "edit",
    "profile": "edit",
    "documents": "view",
    "organization": "view",
    "members": "view",
}

# Права мигрированного «Коменданта» и совместимого системного кода: прежняя
# ролевая модель после 0097/0102/0105.
LEGACY_COMMANDANT_LEVELS: dict[str, PermissionLevel] = {
    **empty_permissions(),
    "overview": "view",
    "dormitories": "view",
    "hostels": "view",
    "personnel": "view",
    "personnel_card": "edit",
    "import": "edit",
    "statistics": "view",
    "crm_individual": "edit",
    "crm_legal_entity": "edit",
    "profile": "edit",
}

DEFAULT_LEVELS_BY_CODE: dict[str, dict[str, PermissionLevel]] = {
    "owner": full_permissions(),
    "admin": full_permissions(),
    "manager": NEW_MANAGER_LEVELS,
    "commandant": LEGACY_COMMANDANT_LEVELS,
}

EXCHANGE_USER_RESPONSES = {
    **SUBSCRIBED_USER_RESPONSES,
    403: {
        "model": ErrorResponse,
        "description": (
            f"{SUBSCRIBED_USER_RESPONSES[403]['description']}; "
            f"{IMPORT_FORBIDDEN_DETAIL}; {EXPORT_FORBIDDEN_DETAIL}"
        ),
    },
}


def canonical_role_code(role: str | None) -> str | None:
    """Устаревшее членство `member` ведёт себя как `manager`."""
    if role == "member":
        return "manager"
    return role


def role_levels(db: Session, role: OrganizationRole) -> dict[str, PermissionLevel]:
    """Уровни каталога для роли: владелец всегда полный, отсутствующие — none."""
    if role.is_owner:
        return full_permissions()
    result = empty_permissions()
    rows = db.scalars(select(RolePermission).where(RolePermission.role_id == role.id))
    for row in rows:
        if row.permission_key in result and row.level in ("view", "edit"):
            result[row.permission_key] = row.level  # type: ignore[assignment]
    return result


def save_role_levels(db: Session, role: OrganizationRole, levels: Mapping[str, str]) -> None:
    """Заменить сохранённые уровни роли; `none` не пишется в базу."""
    db.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
    db.flush()
    for key in PERMISSION_KEYS:
        level = levels.get(key, "none")
        if level in ("view", "edit"):
            db.add(RolePermission(role_id=role.id, permission_key=key, level=level))
    db.flush()


def resolve_membership_role(db: Session, membership: OrganizationMember) -> OrganizationRole | None:
    if membership.role_id is not None:
        role = db.get(OrganizationRole, membership.role_id)
        if role is not None and role.organization_id == membership.organization_id:
            return role
        return None
    code = canonical_role_code(membership.role)
    if code is None:
        return None
    return db.scalar(
        select(OrganizationRole).where(
            OrganizationRole.organization_id == membership.organization_id,
            OrganizationRole.code == code,
        )
    )


def is_owner_membership(db: Session, membership: OrganizationMember) -> bool:
    role = resolve_membership_role(db, membership)
    if role is not None:
        return bool(role.is_owner)
    return canonical_role_code(membership.role) == OWNER_ROLE_CODE


def membership_role_code(db: Session, membership: OrganizationMember) -> str | None:
    role = resolve_membership_role(db, membership)
    if role is not None:
        if role.is_owner:
            return OWNER_ROLE_CODE
        return role.code or role.name
    return canonical_role_code(membership.role)


def membership_role_name(db: Session, membership: OrganizationMember) -> str:
    role = resolve_membership_role(db, membership)
    if role is not None:
        return role.name
    code = canonical_role_code(membership.role)
    return SYSTEM_ROLE_NAMES.get(code or "", membership.role or "")


def membership_only_own_dormitories(db: Session | None, membership: OrganizationMember) -> bool:
    role = membership.role_ref
    if role is not None and (membership.role_id is None or role.id == membership.role_id):
        return bool(role.only_own_dormitories)
    if db is not None and membership.role_id is not None:
        stored = db.get(OrganizationRole, membership.role_id)
        if stored is not None:
            return bool(stored.only_own_dormitories)
    return membership.role_id is None and canonical_role_code(membership.role) == "commandant"


def permissions_for(
    db: Session,
    organization_id_or_membership: int | OrganizationMember,
    role: str | None = None,
) -> ExchangePermissions:
    """Эффективные уровни всех ключей каталога для членства или роли.

    Поддерживаются оба вызова: по строке членства (новый путь) и по паре
    `(organization_id, code)` — для совместимости и миграционных тестов.
    """
    if isinstance(organization_id_or_membership, OrganizationMember):
        membership = organization_id_or_membership
        if membership.is_deactivated:
            return empty_permissions()
        role_obj = resolve_membership_role(db, membership)
        if role_obj is not None:
            return role_levels(db, role_obj)
        return _legacy_levels(canonical_role_code(membership.role))

    organization_id = int(organization_id_or_membership)
    code = canonical_role_code(role)
    if code is None:
        return empty_permissions()
    role_obj = _find_role_by_code(db, organization_id, code)
    if role_obj is not None:
        return role_levels(db, role_obj)
    return _legacy_levels(code)


def _legacy_levels(code: str | None) -> ExchangePermissions:
    if code == "owner":
        return full_permissions()
    defaults = DEFAULT_LEVELS_BY_CODE.get(code or "", empty_permissions())
    return dict(defaults)


def _find_role_by_code(db: Session, organization_id: int, code: str) -> OrganizationRole | None:
    if code == OWNER_ROLE_CODE:
        return db.scalar(
            select(OrganizationRole).where(
                OrganizationRole.organization_id == organization_id,
                OrganizationRole.is_owner.is_(True),
            )
        )
    return db.scalar(
        select(OrganizationRole).where(
            OrganizationRole.organization_id == organization_id,
            OrganizationRole.code == code,
        )
    )


def _new_role(
    db: Session,
    organization_id: int,
    *,
    name: str,
    code: str | None,
    description: str | None = None,
    is_owner: bool = False,
    only_own_dormitories: bool = False,
    levels: Mapping[str, str] | None = None,
) -> OrganizationRole:
    role = OrganizationRole(
        organization_id=organization_id,
        name=name,
        description=description,
        code=code,
        is_owner=is_owner,
        only_own_dormitories=only_own_dormitories,
    )
    db.add(role)
    db.flush()
    save_role_levels(
        db, role, levels or DEFAULT_LEVELS_BY_CODE.get(code or "", empty_permissions())
    )
    return role


def seed_organization_roles(db: Session, organization_id: int) -> dict[str, OrganizationRole]:
    """Завести новой организации системные роли: владелец, администратор, менеджер."""
    owner = _new_role(
        db,
        organization_id,
        name=SYSTEM_ROLE_NAMES["owner"],
        code=OWNER_ROLE_CODE,
        is_owner=True,
        levels=full_permissions(),
    )
    admin = _new_role(
        db,
        organization_id,
        name=SYSTEM_ROLE_NAMES["admin"],
        code="admin",
        levels=NEW_ADMIN_LEVELS,
    )
    manager = _new_role(
        db,
        organization_id,
        name=SYSTEM_ROLE_NAMES["manager"],
        code="manager",
        levels=NEW_MANAGER_LEVELS,
    )
    return {"owner": owner, "admin": admin, "manager": manager}


def ensure_system_role(db: Session, organization_id: int, code: str) -> OrganizationRole:
    """Найти системную роль по коду, создав её при необходимости (тесты/старые данные)."""
    code = canonical_role_code(code) or "manager"
    existing = _find_role_by_code(db, organization_id, code)
    if existing is not None:
        return existing
    return _new_role(
        db,
        organization_id,
        name=SYSTEM_ROLE_NAMES.get(code, code),
        code=code,
        is_owner=code == OWNER_ROLE_CODE,
        only_own_dormitories=code == "commandant",
        levels=DEFAULT_LEVELS_BY_CODE.get(code, empty_permissions()),
    )


def set_role_permissions(
    db: Session,
    organization_id: int,
    role: str,
    values: Mapping[str, bool],
) -> OrganizationRole:
    """Совместимый помощник тестов: перевод старых булевых флагов в уровни."""
    role_obj = ensure_system_role(db, organization_id, role)
    current = role_levels(db, role_obj)
    levels = dict(current)

    def set_pair(key: str, *, enabled: bool, edit: bool | None = None) -> None:
        if not enabled:
            levels[key] = "none"
        elif edit is True:
            levels[key] = "edit"
        elif edit is False:
            levels[key] = "view" if current.get(key) in ("view", "edit") else "none"
        elif current.get(key) == "none":
            levels[key] = "view"
        else:
            levels[key] = current[key]

    if "overview_enabled" in values:
        set_pair("overview", enabled=values["overview_enabled"])
    if "overview_edit_enabled" in values:
        set_pair("overview", enabled=True, edit=values["overview_edit_enabled"])
    if "personnel_enabled" in values:
        set_pair("personnel", enabled=values["personnel_enabled"])
    if "personnel_edit_enabled" in values:
        set_pair("personnel", enabled=True, edit=values["personnel_edit_enabled"])
    if "statistics_enabled" in values:
        set_pair("statistics", enabled=values["statistics_enabled"])
    if "statistics_edit_enabled" in values:
        set_pair("statistics", enabled=True, edit=values["statistics_edit_enabled"])
    if "statistics_enabled" not in values and "statistics_edit_enabled" in values:
        pass
    if "dormitories_enabled" in values:
        set_pair("dormitories", enabled=values["dormitories_enabled"])
    if "dormitory_manage_enabled" in values:
        set_pair("dormitories", enabled=True, edit=values["dormitory_manage_enabled"])
    if "hostel_manage_enabled" in values:
        if values["hostel_manage_enabled"]:
            levels["hostels"] = "edit"
        else:
            levels["hostels"] = "view" if current.get("hostels") in ("view", "edit") else "none"
    if "personnel_card_edit_enabled" in values:
        if values["personnel_card_edit_enabled"]:
            levels["personnel_card"] = "edit"
        else:
            levels["personnel_card"] = (
                "view" if current.get("personnel_card") in ("view", "edit") else "none"
            )
    edit_only = {
        "import_enabled": "import",
        "export_enabled": "export",
        "table_settings_enabled": "table_settings",
        "report_structure_enabled": "report_structure",
    }
    for flag, key in edit_only.items():
        if flag in values:
            levels[key] = "edit" if values[flag] else "none"
    section_flags = {
        "documents_enabled": "documents",
        "shop_enabled": "shop",
        "organization_enabled": "organization",
        "members_enabled": "members",
        "profile_enabled": "profile",
        "crm_individual_enabled": "crm_individual",
        "crm_legal_entity_enabled": "crm_legal_entity",
    }
    for flag, key in section_flags.items():
        if flag in values:
            enabled = values[flag]
            if not enabled:
                levels[key] = "none"
            elif key.startswith("crm_"):
                # Старый флаг CRM открывал и просмотр, и действия.
                levels[key] = "edit"
            elif current.get(key) == "none":
                levels[key] = "view"
            else:
                levels[key] = current[key]
    save_role_levels(db, role_obj, levels)
    db.expire(role_obj, ["permissions"])
    return role_obj


def require_import_user(user: SubscribedUser, membership: Membership, db: DbSession) -> User:
    permissions = permissions_for(db, membership)
    if not (has_edit(permissions, "import") and has_view(permissions, "personnel")):
        raise HTTPException(403, IMPORT_FORBIDDEN_DETAIL)
    return user


def require_export_user(user: SubscribedUser, membership: Membership, db: DbSession) -> User:
    permissions = permissions_for(db, membership)
    if not (has_edit(permissions, "export") and has_view(permissions, "dormitories")):
        raise HTTPException(403, EXPORT_FORBIDDEN_DETAIL)
    return user


ImportUser = Annotated[User, Depends(require_import_user)]
ExportUser = Annotated[User, Depends(require_export_user)]
