"""Проверка прав раздела на сервере, включая прямые запросы к API."""

import re

from fastapi import HTTPException, Request

from app.access import DbSession
from app.action_permissions import (
    ACTION_DETAILS,
    DORMITORY_FORBIDDEN_DETAIL,
    HOSTEL_FORBIDDEN_DETAIL,
    TABLE_SETTINGS_FORBIDDEN_DETAIL,
    required_action,
)
from app.api.organization import is_presence_heartbeat
from app.membership_access import membership_for_user
from app.permission_catalog import (
    CATALOG_BY_KEY,
    SECTION_LABELS,
    has_edit,
    has_view,
)
from app.role_permissions import permissions_for
from app.security import ACTIVATION_REQUIRED_DETAIL, CurrentUser

READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

PERSONNEL_WRITE_EXEMPT = frozenset(
    {
        "/api/personnel/check",
        "/api/personnel/records",
        "/api/personnel/rows",
        "/api/personnel/link",
        "/api/personnel/lookup",
        "/api/personnel/export",
        "/api/personnel/employee-profile/by-name",
    }
)
PERSONNEL_IMPORT_PREFIX = "/api/personnel/import/jobs"
EMPLOYEE_CARD = re.compile(r"^/api/personnel/employees/[^/]+$")
EMPLOYEE_CARD_PROFILE = re.compile(r"^/api/personnel/employees/[^/]+/profile$")
EMPLOYEE_CARD_FIELD_CHOICE = re.compile(r"^/api/personnel/employees/[^/]+/card-field-choice$")

ACTION_PERMISSIONS: dict[str, tuple[str, str]] = {
    "dormitory_manage": ("dormitories", DORMITORY_FORBIDDEN_DETAIL),
    "hostel_manage": ("hostels", HOSTEL_FORBIDDEN_DETAIL),
    "table_settings": ("table_settings", TABLE_SETTINGS_FORBIDDEN_DETAIL),
}


def edit_detail(key: str) -> str:
    return f"Нет права на изменение раздела «{CATALOG_BY_KEY[key].group}»"


CARD_EDIT_DETAIL = "Нет права на изменение карточки сотрудника"
OVERVIEW_EDIT_DETAIL = edit_detail("overview")
PERSONNEL_EDIT_DETAIL = edit_detail("personnel")
STATISTICS_EDIT_DETAIL = edit_detail("statistics")


def request_sections(path: str, method: str) -> tuple[str, ...]:
    """Ключи каталога, любого view-права из которых достаточно для запроса."""
    if path == "/api/solutions/entitlements" or is_presence_heartbeat(path, method):
        return ()
    if (
        path == "/api/organization/role-options"
        or path == "/api/organization/roles"
        or path.startswith("/api/organization/roles/")
    ):
        # Роли и их список для приглашения проверяют собственные гейты:
        # не-владелец обязан получить «Недостаточно прав» или отказ прав
        # «Сотрудники», а не отказ раздела «Организация».
        return ()
    if path.startswith("/api/personnel/bindings/"):
        return ("dormitories", "personnel")
    if path in (
        "/api/personnel/check",
        "/api/personnel/records",
        "/api/personnel/link",
        "/api/personnel/rows",
        "/api/personnel/lookup",
    ):
        return ("dormitories", "personnel")
    if path.startswith("/api/personnel"):
        return ("personnel",)
    if path.startswith("/api/crm"):
        return ("crm_individual", "crm_legal_entity")
    if path.startswith("/api/dashboard"):
        return ("overview",)
    if path.startswith("/api/statistics"):
        return ("statistics",)
    if path.startswith(("/api/organization/members", "/api/organization/invitations")):
        return ("members",)
    if path.startswith("/api/organization"):
        return ("organization",)
    if path.startswith("/api/billing/invoices"):
        return ("shop",) if method == "POST" else ("documents",)
    if path.startswith("/api/solutions"):
        return ("shop",)
    if path == "/api/dormitories/lookup":
        return ()
    if path == "/api/dormitory-tab-catalog":
        return ("dormitories", "personnel", "statistics", "overview")
    if "/hostels" in path and path.startswith("/api/dormitories"):
        if "/hostels/import" in path:
            return ("dormitories", "hostels")
        return ("hostels",)
    if path.startswith(
        (
            "/api/dormitories",
            "/api/report-templates",
            "/api/dormitory-templates",
            "/api/custom-tab-templates",
        )
    ):
        return ("dormitories",)
    return ()


def required_edit(path: str, method: str) -> tuple[str, str] | None:
    """Какое право изменения закрывает запрос, и текст отказа."""
    if method.upper() in READ_METHODS:
        return None
    if path.startswith("/api/dashboard"):
        if path.endswith("/preview"):
            return None
        return ("overview", OVERVIEW_EDIT_DETAIL)
    if path.startswith("/api/statistics"):
        if path.endswith("/preview"):
            return None
        return ("statistics", STATISTICS_EDIT_DETAIL)
    if path.startswith("/api/personnel"):
        if path.startswith("/api/personnel/bindings/"):
            return None
        if path in PERSONNEL_WRITE_EXEMPT or path.startswith(PERSONNEL_IMPORT_PREFIX):
            return None
        if EMPLOYEE_CARD.fullmatch(path) or EMPLOYEE_CARD_FIELD_CHOICE.fullmatch(path):
            return ("personnel_card", CARD_EDIT_DETAIL)
        return ("personnel", PERSONNEL_EDIT_DETAIL)
    if path.startswith("/api/organization"):
        if (
            path == "/api/organization/role-options"
            or path == "/api/organization/roles"
            or path.startswith("/api/organization/roles/")
        ):
            return None
        if path.startswith(("/api/organization/members", "/api/organization/invitations")):
            return ("members", edit_detail("members"))
        if path == "/api/organization/lookup":
            return None
        return ("organization", edit_detail("organization"))
    if path.startswith("/api/billing/invoices"):
        if method.upper() == "POST":
            return ("shop", edit_detail("shop"))
        return ("documents", edit_detail("documents"))
    if path.startswith("/api/solutions"):
        return ("shop", edit_detail("shop"))
    return None


def _section_labels(keys: tuple[str, ...]) -> str:
    labels: list[str] = []
    for key in keys:
        label = SECTION_LABELS.get(key, key)
        if label not in labels:
            labels.append(label)
    return ", ".join(labels)


def require_section_access(request: Request, user: CurrentUser, db: DbSession) -> None:
    sections = request_sections(request.url.path, request.method)
    if not sections:
        return
    membership = membership_for_user(db, user)
    if membership is None or membership.deactivated_at is not None:
        return
    if not user.is_active:
        raise HTTPException(403, ACTIVATION_REQUIRED_DETAIL)
    permissions = permissions_for(db, membership)

    if not any(has_view(permissions, key) for key in sections):
        raise HTTPException(
            403,
            f"Доступ к разделу «{_section_labels(sections)}» отключён для вашей должности",
        )

    if (
        request.method.upper() in READ_METHODS
        and (
            EMPLOYEE_CARD.fullmatch(request.url.path)
            or EMPLOYEE_CARD_PROFILE.fullmatch(request.url.path)
        )
        and not has_view(permissions, "personnel_card")
    ):
        raise HTTPException(
            403,
            "Доступ к разделу «Карточка персонала» отключён для вашей должности",
        )

    action = required_action(request.url.path, request.method)
    if action is not None:
        action_key, action_detail = ACTION_PERMISSIONS.get(
            action, (action, ACTION_DETAILS.get(action, "Недостаточно прав"))
        )
        parent = CATALOG_BY_KEY[action_key].parent
        parent_ok = parent is None or has_view(permissions, parent)
        if not (has_edit(permissions, action_key) and parent_ok):
            raise HTTPException(403, action_detail)

    edit = required_edit(request.url.path, request.method)
    if edit is not None and not has_edit(permissions, edit[0]):
        raise HTTPException(403, edit[1])
