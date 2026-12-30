"""Курирующий комендант общежития: чтение и проверка кандидата.

Куратор — участник организации с ролью `commandant`, активный (принял
приглашение). Назначение хранится в `dormitories.curator_id`, а роль остаётся
источником истины: если участника перевели на другую роль, общежитие показывает
«комендант не назначен», хотя ссылка в строке ещё есть. Это маска на чтении, а
не запись при каждой смене роли.
"""

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, and_, or_, select
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory
from app.models.organization import OrganizationMember
from app.models.role_permission import OrganizationRole
from app.models.user import User
from app.schemas.dormitory import CuratorCandidateResponse, CuratorResponse

CURATOR_ROLE = "commandant"

# Один текст на «не участник организации» и «роль не комендант»: клиент не
# должен различать эти случаи, ему важно, что выбранный кандидат не подходит.
CURATOR_NOT_AVAILABLE_DETAIL = "Выберите коменданта этой организации"


def membership_only_own_dormitories(db: Session | None, membership: OrganizationMember) -> bool:
    """Ограничена ли роль участника только своими общежитиями."""
    role = membership.role_ref
    if role is not None and (membership.role_id is None or role.id == membership.role_id):
        return bool(role.only_own_dormitories)
    if db is not None and membership.role_id is not None:
        stored = db.get(OrganizationRole, membership.role_id)
        if stored is not None:
            return bool(stored.only_own_dormitories)
    return membership.role_id is None and membership.role == CURATOR_ROLE


def curator_scope_blocks(membership: OrganizationMember, dormitory: Dormitory) -> bool:
    """Скрывает от роли «только свои общежития» чужой дом.

    Ограничение берётся из атрибута роли `only_own_dormitories`, а не из имени
    должности. Чужая строка неотличима от несуществующей, поэтому `404`.
    """
    return membership_only_own_dormitories(None, membership) and (
        dormitory.curator_id != membership.user_id
    )


def _curator_membership_condition(organization_id: int | None = None) -> ColumnElement[bool]:
    """Условие «роль участника ограничена своими общежитиями»."""
    only_own_roles = select(OrganizationRole.id).where(
        OrganizationRole.only_own_dormitories.is_(True)
    )
    if organization_id is not None:
        only_own_roles = only_own_roles.where(OrganizationRole.organization_id == organization_id)
    return or_(
        OrganizationMember.role_id.in_(only_own_roles),
        and_(
            OrganizationMember.role_id.is_(None),
            OrganizationMember.role == CURATOR_ROLE,
        ),
    )


def curator_views(db: Session, dormitories: list[Dormitory]) -> dict[int, CuratorResponse | None]:
    """Кураторы списка общежитий пакетно, без запроса на каждое.

    Возвращает по ключу `dormitory.id`. Куратор попадает в ответ, только если он
    по-прежнему комендант своей организации: смена роли не превращает человека в
    чужака, она просто убирает его из показа.
    """
    pairs: set[tuple[int, int]] = {
        (dormitory.organization_id, dormitory.curator_id)
        for dormitory in dormitories
        if dormitory.curator_id is not None
    }
    if not pairs:
        return {dormitory.id: None for dormitory in dormitories}

    user_ids = {user_id for _, user_id in pairs}
    organization_ids = {organization_id for organization_id, _ in pairs}
    users = {user.id: user for user in db.scalars(select(User).where(User.id.in_(user_ids)))}
    memberships = {
        (organization_id, user_id)
        for organization_id, user_id in db.execute(
            select(OrganizationMember.organization_id, OrganizationMember.user_id).where(
                OrganizationMember.organization_id.in_(organization_ids),
                OrganizationMember.user_id.in_(user_ids),
                _curator_membership_condition(),
                OrganizationMember.deactivated_at.is_(None),
            )
        ).all()
    }

    views: dict[int, CuratorResponse | None] = {}
    for dormitory in dormitories:
        user = users.get(dormitory.curator_id) if dormitory.curator_id is not None else None
        if user is not None and (dormitory.organization_id, user.id) in memberships:
            views[dormitory.id] = CuratorResponse(
                id=user.id, full_name=user.full_name, email=user.email
            )
        else:
            views[dormitory.id] = None
    return views


def validate_curator(db: Session, organization_id: int, user_id: int) -> None:
    """Проверить, что кандидат — активный комендант этой организации.

    Иначе `422`: клиент не решает, кого можно назначить, — набор кандидатов и
    отказ приходят с сервера.
    """
    member = db.execute(
        select(User.id)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == user_id,
            _curator_membership_condition(organization_id),
            OrganizationMember.deactivated_at.is_(None),
            User.is_active.is_(True),
        )
    ).first()
    if member is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            CURATOR_NOT_AVAILABLE_DETAIL,
        )


def curator_candidates(db: Session, organization_id: int) -> list[CuratorCandidateResponse]:
    """Активные коменданты организации, включая назначенного, по ФИО.

    Непринятые приглашения не показываются: назначать можно только тех, кто уже
    принял приглашение и стал активным пользователем.
    """
    users = db.scalars(
        select(User)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            _curator_membership_condition(organization_id),
            OrganizationMember.deactivated_at.is_(None),
            User.is_active.is_(True),
        )
        .order_by(User.full_name, User.id)
    )
    return [
        CuratorCandidateResponse(
            id=user.id, full_name=user.full_name, email=user.email, is_active=user.is_active
        )
        for user in users
    ]
