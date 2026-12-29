"""Курирующий комендант общежития: чтение и проверка кандидата.

Куратор — участник организации с ролью `commandant`, активный (принял
приглашение). Назначение хранится в `dormitories.curator_id`, а роль остаётся
источником истины: если участника перевели на другую роль, общежитие показывает
«комендант не назначен», хотя ссылка в строке ещё есть. Это маска на чтении, а
не запись при каждой смене роли.
"""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory
from app.models.organization import OrganizationMember
from app.models.user import User
from app.schemas.dormitory import CuratorCandidateResponse, CuratorResponse

CURATOR_ROLE = "commandant"

# Один текст на «не участник организации» и «роль не комендант»: клиент не
# должен различать эти случаи, ему важно, что выбранный кандидат не подходит.
CURATOR_NOT_AVAILABLE_DETAIL = "Выберите коменданта этой организации"


def curator_scope_blocks(membership: OrganizationMember, dormitory: Dormitory) -> bool:
    """Скрывает от коменданта общежитие, куратором которого он не назначен.

    Комендант видит только свои дома; остальные роли — всю организацию. Это
    предикат на чтении: чужая строка для коменданта неотличима от несуществующей,
    поэтому отказ остаётся `404`, а не `403`.
    """
    return membership.role == CURATOR_ROLE and dormitory.curator_id != membership.user_id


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
                OrganizationMember.role == CURATOR_ROLE,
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
    member = db.scalar(
        select(User.id)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == user_id,
            OrganizationMember.role == CURATOR_ROLE,
            OrganizationMember.deactivated_at.is_(None),
            User.is_active.is_(True),
        )
    )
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
            OrganizationMember.role == CURATOR_ROLE,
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
