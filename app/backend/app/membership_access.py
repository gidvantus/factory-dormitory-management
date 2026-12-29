"""Доступ сотрудника организации: отключено ли членство.

Признак деактивации живёт в `organization_members.deactivated_at`, а не в
`users.is_active`: последний означает «кабинет активирован по письму» и не
меняется. Здесь общий предикат для гейта членства и ручек, которые читают
членство мимо него. Модуль не импортирует `app.api.organization`, чтобы не
заводить цикл.
"""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.organization import OrganizationMember
from app.models.user import User

# Текст 403 — часть контракта с клиентом: фронт показывает `detail` дословно.
MEMBER_ACCESS_DISABLED_DETAIL = "Доступ отключён"


def membership_enabled(member: OrganizationMember | None) -> bool:
    """Членство есть и доступ по нему не отключён."""
    return member is not None and member.deactivated_at is None


def membership_for_user(db: Session, user: User) -> OrganizationMember | None:
    """Строка членства пользователя в его активной организации."""
    if user.active_organization_id is None:
        return None
    return db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == user.active_organization_id,
            OrganizationMember.user_id == user.id,
        )
    )


def membership_disabled(db: Session, user: User) -> bool:
    """У пользователя есть членство, и доступ по нему отключён."""
    member = membership_for_user(db, user)
    return member is not None and not membership_enabled(member)


def ensure_membership_enabled(db: Session, user: User) -> None:
    """Отказать 403, если членство пользователя деактивировано.

    Нет организации или строки членства — не ошибка: ручка сама решает, что
    отвечать такому пользователю (прежнее поведение).
    """
    if membership_disabled(db, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, MEMBER_ACCESS_DISABLED_DETAIL)
