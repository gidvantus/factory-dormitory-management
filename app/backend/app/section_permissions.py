"""Проверка прав раздела на сервере, включая прямые запросы к API."""

import re

from fastapi import HTTPException, Request

from app.access import DbSession
from app.action_permissions import ACTION_DETAILS, required_action
from app.api.organization import is_presence_heartbeat
from app.membership_access import membership_for_user
from app.role_permissions import permissions_for
from app.schemas.role_permission import ExchangePermissions
from app.security import CurrentUser

OVERVIEW_EDIT_DETAIL = "Нет права на изменение раздела «Обзор»"
PERSONNEL_EDIT_DETAIL = "Нет права на изменение раздела «Персонал»"
STATISTICS_EDIT_DETAIL = "Нет права на изменение раздела «Статистика»"
CARD_EDIT_DETAIL = "Нет права на изменение карточки сотрудника"

READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# Изменяющие запросы, которые не закрывает право раздела: рабочие таблицы
# общежития, импорт сотрудников (у него своё право), экспорт (свой текст
# отказа), чтение карточки по имени и превью.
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
EMPLOYEE_CARD_FIELD_CHOICE = re.compile(r"^/api/personnel/employees/[^/]+/card-field-choice$")
# Повторная отправка приглашения, деактивация и активация сами закрыты ролью
# (`EditableMembership`: только `owner`/`admin`) и отвечают контрактным
# `403 «Недостаточно прав»`. Право раздела «Сотрудники» у `manager`/`commandant`
# выключено и дало бы другой текст отказа раньше проверки роли.
MEMBER_ROLE_ACTIONS = re.compile(
    r"^/api/organization/members/[^/]+/(?:invitation/resend|deactivate|activate)$"
)

SECTION_LABELS = {
    "overview": "Обзор",
    "dormitories": "Общежития",
    "personnel": "Персонал",
    "crm": "CRM",
    "statistics": "Статистика",
    "documents": "Документы",
    "shop": "Магазин улучшений",
    "organization": "Организация",
    "members": "Сотрудники",
    "profile": "Личные данные",
}

# Раздел открыт при любом из своих прав: CRM — отдельно для физических и
# юридических лиц (#449).
SECTION_PERMISSION_KEYS = {
    "crm": ("crm_individual_enabled", "crm_legal_entity_enabled"),
}


def _section_allowed(permissions: ExchangePermissions, section: str) -> bool:
    keys = SECTION_PERMISSION_KEYS.get(section, (section + "_enabled",))
    return any(bool(getattr(permissions, key)) for key in keys)


def request_sections(path: str, method: str) -> tuple[str, ...]:
    if path == "/api/solutions/entitlements" or is_presence_heartbeat(path, method):
        return ()
    if method == "POST" and MEMBER_ROLE_ACTIONS.fullmatch(path):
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
        # Проверка ФИО, добавление и привязка строки нужны рабочим таблицам общежития.
        # `/lookup` — узкий поиск карточки для пикера без доступа к разделу «Персонал».
        return ("dormitories", "personnel")
    if path.startswith("/api/personnel"):
        return ("personnel",)
    if path.startswith("/api/crm"):
        return ("crm",)
    if path.startswith("/api/dashboard"):
        return ("overview",)
    if path.startswith("/api/statistics"):
        return ("statistics",)
    if path.startswith(("/api/organization/members", "/api/organization/invitations")):
        return ("members",)
    if path == "/api/organization/access-rights" or path.startswith(
        "/api/organization/access-rights/"
    ):
        # Доступ к правам должностей проверяет только `OwnerMembership`:
        # не-владелец обязан получить «Недостаточно прав», а не отказ раздела.
        return ()
    if path.startswith("/api/organization"):
        return ("organization",)
    if path.startswith("/api/billing/invoices"):
        return ("shop",) if method == "POST" else ("documents",)
    if path.startswith("/api/solutions"):
        return ("shop",)
    if path == "/api/dormitories/lookup":
        # Только названия для селекторов, в том числе правил уведомлений.
        return ()
    if path == "/api/dormitory-tab-catalog":
        return ("dormitories", "personnel", "statistics", "overview")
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
    """Какое право изменения закрывает запрос, и текст отказа.

    `None` — запрос читающий или относится к белому списку. Проверка отдельная
    от «видеть раздел»: должность может открывать Обзор, Персонал и Статистику
    только для чтения.
    """
    if method.upper() in READ_METHODS:
        return None
    if path.startswith("/api/dashboard"):
        if path == "/api/dashboard/preview":
            return None
        return ("overview_edit_enabled", OVERVIEW_EDIT_DETAIL)
    if path.startswith("/api/statistics"):
        if path == "/api/statistics/preview":
            return None
        return ("statistics_edit_enabled", STATISTICS_EDIT_DETAIL)
    if path.startswith("/api/personnel"):
        if path in PERSONNEL_WRITE_EXEMPT or path.startswith(PERSONNEL_IMPORT_PREFIX):
            return None
        if EMPLOYEE_CARD.fullmatch(path) or EMPLOYEE_CARD_FIELD_CHOICE.fullmatch(path):
            return ("personnel_card_edit_enabled", CARD_EDIT_DETAIL)
        return ("personnel_edit_enabled", PERSONNEL_EDIT_DETAIL)
    return None


def require_section_access(request: Request, user: CurrentUser, db: DbSession) -> None:
    sections = request_sections(request.url.path, request.method)
    if not sections:
        return
    membership = membership_for_user(db, user)
    if membership is None or membership.deactivated_at is not None:
        # Сохраняем штатный отказ членства/активации нижележащей ручки.
        return
    permissions = permissions_for(db, membership.organization_id, membership.role)
    if not any(_section_allowed(permissions, section) for section in sections):
        labels = ", ".join(SECTION_LABELS[section] for section in sections)
        raise HTTPException(403, f"Доступ к разделу «{labels}» отключён для вашей должности")
    action = required_action(request.url.path, request.method)
    if action is not None and not getattr(permissions, action + "_enabled"):
        raise HTTPException(403, ACTION_DETAILS[action])
    edit = required_edit(request.url.path, request.method)
    if edit is not None and not getattr(permissions, edit[0]):
        raise HTTPException(403, edit[1])
