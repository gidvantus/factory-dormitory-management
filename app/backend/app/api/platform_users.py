"""Пользователи платформы: список, карточка, правка ФИО и email, ссылка входа под пользователем.

Контур отдельный, тот же, что у организаций (`app/api/platform_organizations.py`):
ручки открывает сервисный токен кабинета оператора (`X-Operator-Token`), а не
cookie основного кабинета. Своего хранилища у кабинета нет: читает и правит он
здесь, а источник правды, правила и журнал остаются в основном приложении.

Ссылка входа (`POST /{user_id}/impersonation-link`) — только выдача: адрес
собирается из `frontend_base_url` здесь, потому что его знает лишь основной API.
Сессию по этому токену ставит уже `app/api/auth.py` на своём origin, а сам токен
нигде не хранится: он живёт `impersonation_token_ttl_seconds` и только в адресе
страницы.

Что здесь осознанно **не** так, как в кабинете клиента:

* `user_id` есть в пути и в ответе — здесь это предмет запроса, а не «свой
  профиль»;
* правка меняет `full_name` и, если он передан, `email`: email в проекте и есть
  логин, поэтому меняется он на той же ручке (#274), а роль решается отдельно
  (#100), и `is_active` значит «кабинет не активирован», а не «заблокирован».
  Отдельной ручки для email, роли или активности нет вовсе;
* роли и организации у пользователя может не быть: строка членства живёт в
  `organization_members`, и без неё `role` — `null`, а не выдуманное «участник».
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models.organization import Organization, OrganizationMember
from app.models.role_permission import OrganizationRole
from app.models.user import User, email_condition
from app.role_permissions import CUSTOM_ROLE_CODE
from app.schemas.platform_user import (
    ImpersonationLink,
    PlatformUser,
    PlatformUserPage,
    PlatformUserUpdate,
)
from app.schemas.user import ErrorResponse, normalize_email
from app.security import (
    CABINET_NOT_ACTIVATED_DETAIL,
    INVALID_OPERATOR_TOKEN_DETAIL,
    create_impersonation_token,
    require_operator_service,
)
from app.sql_like import ESCAPE_CHARACTER, like_pattern

# Текст отказа — часть контракта: кабинет передаёт его дословно, а тестировщик
# сверяет построчно. Поэтому константа одна на роутер и на тесты.
USER_NOT_FOUND_DETAIL = "Пользователь не найден"

# Занятый email — тоже контракт для клиента: кабинет показывает текст дословно,
# а тесты сверяют его построчно.
EMAIL_TAKEN_DETAIL = "Этот email уже занят другим пользователем"

# Зависимость стоит на роутере целиком: ни одна ручка платформенного контура не
# открывается без сервисного токена, и новая ручка не может её забыть.
router = APIRouter(
    prefix="/platform/users",
    tags=["platform"],
    dependencies=[Depends(require_operator_service)],
    responses={
        status.HTTP_401_UNAUTHORIZED: {
            "model": ErrorResponse,
            "description": INVALID_OPERATOR_TOKEN_DETAIL,
        },
    },
)

DbSession = Annotated[Session, Depends(get_db)]

# Умолчания и границы страницы те же, что у списка организаций: `limit` 1..100,
# иначе один запрос вытянул бы все учётные записи платформы.
DEFAULT_LIMIT = 50
MAX_LIMIT = 100
PageLimit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
PageOffset = Annotated[int, Query(ge=0)]

# Потолок поисковой подстроки: её длину задаёт клиент, а `ILIKE` по префиксу
# `%…%` индексов не использует.
MAX_SEARCH_LENGTH = 100
SearchQuery = Annotated[str | None, Query(max_length=MAX_SEARCH_LENGTH)]

LIST_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_422_UNPROCESSABLE_ENTITY: {
        "model": ErrorResponse,
        "description": "`limit` вне 1..100, `offset` меньше нуля или `search` длиннее 100 символов",
    },
}

DETAILS_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": USER_NOT_FOUND_DETAIL,
    },
}

UPDATE_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": USER_NOT_FOUND_DETAIL,
    },
    status.HTTP_409_CONFLICT: {
        "model": ErrorResponse,
        "description": EMAIL_TAKEN_DETAIL,
    },
    status.HTTP_422_UNPROCESSABLE_ENTITY: {
        "model": ErrorResponse,
        "description": (
            "ФИО не может быть пустым, email невалиден или пуст, в теле есть лишнее поле"
        ),
    },
}

IMPERSONATION_LINK_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": USER_NOT_FOUND_DETAIL,
    },
    status.HTTP_409_CONFLICT: {
        "model": ErrorResponse,
        "description": CABINET_NOT_ACTIVATED_DETAIL,
    },
}


def _search_condition(search: str) -> ColumnElement[bool]:
    """Подстрока без учёта регистра по email **или** ФИО."""
    pattern = like_pattern(search)
    return or_(
        User.email.ilike(pattern, escape=ESCAPE_CHARACTER),
        User.full_name.ilike(pattern, escape=ESCAPE_CHARACTER),
    )


def _user_query() -> Any:
    """Выборка строки реестра: учётная запись плюс её организация и роль.

    Джойны внешние: пользователь без организации — нормальное состояние
    (неактивированный кабинет), и он обязан остаться в списке с `null` в
    организации и роли. Членство ищется по той же паре, что и
    `active_organization_id`: организации «вообще» у пользователя нет.
    """
    return (
        select(
            User.id,
            User.email,
            User.full_name,
            User.is_active,
            User.created_at,
            Organization.id.label("organization_id"),
            Organization.name.label("organization_name"),
            OrganizationMember.role.label("legacy_role"),
            OrganizationRole.name.label("role_name"),
            OrganizationRole.code.label("role_code"),
            OrganizationRole.is_owner.label("role_is_owner"),
        )
        .select_from(User)
        .outerjoin(Organization, Organization.id == User.active_organization_id)
        .outerjoin(
            OrganizationMember,
            (OrganizationMember.organization_id == User.active_organization_id)
            & (OrganizationMember.user_id == User.id),
        )
        .outerjoin(OrganizationRole, OrganizationRole.id == OrganizationMember.role_id)
    )


def _to_platform_user(row: Any) -> PlatformUser:
    """Строка выборки → схема ответа. Поля перечислены явно, а не `**row`."""
    if row.role_name is not None:
        role = "owner" if row.role_is_owner else (row.role_code or CUSTOM_ROLE_CODE)
    else:
        role = row.legacy_role
    return PlatformUser(
        id=row.id,
        email=row.email,
        full_name=row.full_name,
        is_active=row.is_active,
        organization_id=row.organization_id,
        organization_name=row.organization_name,
        role=role,
        role_name=row.role_name,
        created_at=row.created_at,
    )


@router.get(
    "",
    response_model=PlatformUserPage,
    summary="Список пользователей платформы",
    responses=LIST_RESPONSES,
)
def list_users(
    db: DbSession,
    limit: PageLimit = DEFAULT_LIMIT,
    offset: PageOffset = 0,
    search: SearchQuery = None,
) -> PlatformUserPage:
    """Страница реестра учётных записей: свежие сверху.

    Порядок — по убыванию `id`, а не по ФИО: регистр и алфавит в SQLite и
    PostgreSQL сравниваются по-разному, а `id` даёт устойчивые страницы без
    дублей и пропусков. `total` считается отдельным `count` по тем же условиям,
    поэтому не зависит от `limit`/`offset`.
    """
    query = (search or "").strip()
    conditions = [_search_condition(query)] if query else []

    total = db.scalar(select(func.count()).select_from(User).where(*conditions)) or 0
    rows = db.execute(
        _user_query().where(*conditions).order_by(User.id.desc()).limit(limit).offset(offset)
    ).all()
    return PlatformUserPage(items=[_to_platform_user(row) for row in rows], total=total)


@router.get(
    "/{user_id}",
    response_model=PlatformUser,
    summary="Карточка пользователя платформы",
    responses=DETAILS_RESPONSES,
)
def read_user(user_id: int, db: DbSession) -> PlatformUser:
    """Одна учётная запись: те же поля и те же джойны, что в списке.

    Неизвестный `id` — `404` с текстом `USER_NOT_FOUND_DETAIL`, чтобы кабинет
    показал его дословно, а не собирал свой.
    """
    if db.get(User, user_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, USER_NOT_FOUND_DETAIL)
    row = db.execute(_user_query().where(User.id == user_id)).one()
    return _to_platform_user(row)


@router.patch(
    "/{user_id}",
    response_model=PlatformUser,
    summary="Изменить ФИО и email пользователя",
    responses=UPDATE_RESPONSES,
)
def update_user(user_id: int, payload: PlatformUserUpdate, db: DbSession) -> PlatformUser:
    """Правка ФИО и, если передан, email в одной транзакции.

    `full_name` обязателен, `email` — нет: `null` или отсутствие поля означают
    «не менять». Email нормализуется в схеме и ещё раз здесь: адрес — логин, и
    сравнение с текущим значением и проверка занятости идут по одной форме.

    Совпадение с текущим адресом (в любом регистре) конфликтом не считается.
    Адрес другого пользователя — `409` до записи; гонка на уникальном индексе
    ловится `IntegrityError` уже после коммита и тоже даёт `409` после
    `rollback`, поэтому новое ФИО не сохранится наполовину.

    Роль, организация и `is_active` — только чтение.
    """
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, USER_NOT_FOUND_DETAIL)

    email = normalize_email(payload.email) if payload.email is not None else None
    if email is not None and email != user.email:
        taken = db.scalar(select(User.id).where(email_condition(email), User.id != user_id))
        if taken is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, EMAIL_TAKEN_DETAIL)

    user.full_name = payload.full_name
    if email is not None:
        user.email = email
    try:
        db.commit()
    except IntegrityError:
        # Между проверкой и коммитом адрес мог занять другой запрос: уникальный
        # индекс — последняя линия защиты, и отказ тот же, что до записи.
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, EMAIL_TAKEN_DETAIL) from None
    db.refresh(user)
    row = db.execute(_user_query().where(User.id == user_id)).one()
    return _to_platform_user(row)


@router.post(
    "/{user_id}/impersonation-link",
    response_model=ImpersonationLink,
    summary="Выдать ссылку входа под пользователем",
    responses=IMPERSONATION_LINK_RESPONSES,
)
def create_impersonation_link(user_id: int, db: DbSession) -> ImpersonationLink:
    """Ссылка входа под пользователем для кабинета оператора.

    Тела у запроса нет: получатель ссылки — `user_id` из пути. Ответ — готовый
    абсолютный адрес страницы сайта: `frontend_base_url` без хвостового слэша
    плюс `/su/` и токен. Адрес собирает основной API, потому что только он знает
    настройку; кабинет просто открывает присланное.

    Неактивному кабинету ссылка не выдаётся: входить в неактивированный кабинет
    некуда, и это `409`. Неизвестный `id` — `404` тем же текстом, что у карточки.

    Токен не пишется ни в базу, ни в журнал: он живёт две минуты в адресе
    страницы, а собственного хранилища у ссылки нет. Строка журнала за сам
    выпуск появляется без отдельного кода — как `post_auth_login`: коммита в
    ручке нет, поэтому её пишет best-effort путь middleware, с пустыми актором и
    организацией.
    """
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, USER_NOT_FOUND_DETAIL)
    if not user.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, CABINET_NOT_ACTIVATED_DETAIL)
    token = create_impersonation_token(user.id)
    base_url = get_settings().frontend_base_url.rstrip("/")
    return ImpersonationLink(url=f"{base_url}/su/{token}")
