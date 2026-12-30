"""Организация пользователя: чтение, правка, участники и приглашения.

Здесь два слоя сразу: хелпер, которым активация кабинета заводит владельцу
пустую организацию, и ручки `/api/organization`. Держим их в одном модуле
намеренно: правила доступа к организации — отдельный слой от аутентификации, и
когда появится переключение между организациями, переезд проверки членства
будет правкой одного файла.

Разные коды ошибок несут разный смысл и обязаны различаться:

* **404** — пользователь не привязан к организации (нет `active_organization_id`
  или нет строки членства);
* **403** — привязан, но править не может: роль не `owner` и не `admin`;
* **409** — ИНН уже занят другой организацией или email сотрудника занят.

Роль — это право ровно там, где модуль её проверяет: правка организации
открыта правом `organization` уровня `edit` (`OrganizationEditableMembership`),
разделы уровня владельца — только владельцу (`OwnerMembership`), а управление
участниками — приглашение и смена роли — правом `members` уровня `edit`
(`MembersEditableMembership`). Роль сотрудника в списке остаётся данными для
отображения, но менять её может не каждый: иначе сотрудник с правом правки
участников выдал бы себе владельца.
"""

import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Path,
    Request,
    Response,
    status,
)
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import dadata, push_events
from app.config import get_settings
from app.db import get_db
from app.mail import send_invitation_email_task
from app.membership_access import MEMBER_ACCESS_DISABLED_DETAIL
from app.models.activation import ActivationToken
from app.models.organization import Organization, OrganizationMember
from app.models.role_permission import OrganizationRole
from app.models.tariff import Tariff
from app.models.user import User, email_condition
from app.permission_catalog import has_edit
from app.schemas.organization import (
    INN_FORMAT_MESSAGE,
    InviteMemberRequest,
    OrganizationLookupDetails,
    OrganizationLookupResponse,
    OrganizationMemberResponse,
    OrganizationPresenceResponse,
    OrganizationResponse,
    UpdateMemberRoleRequest,
    UpdateOrganizationRequest,
    normalize_inn,
)
from app.schemas.user import ErrorResponse, normalize_email
from app.security import (
    ACTIVATION_REQUIRED_DETAIL,
    ACTIVE_USER_RESPONSES,
    ActiveUser,
    hash_password,
    issue_activation_token,
)
from app.sql_diagnostics import stage
from app.subscription import (
    MEMBER_LIMIT_HEADER,
    MEMBER_LIMIT_HEADER_VALUE,
    subscription_state,
)
from app.trial import trial_state

router = APIRouter(
    prefix="/organization",
    tags=["organization"],
    responses={
        401: {"model": ErrorResponse, "description": "Требуется авторизация"},
        **ACTIVE_USER_RESPONSES,
    },
)
DbSession = Annotated[Session, Depends(get_db)]

ORGANIZATION_NOT_FOUND_DETAIL = "Организация не найдена"
ORGANIZATION_EDIT_FORBIDDEN_DETAIL = "Недостаточно прав"
INN_CONFLICT_DETAIL = "Организация с таким ИНН уже есть"
EMAIL_TAKEN_DETAIL = "Пользователь с таким email уже зарегистрирован"
INVALID_INVITATION_DETAIL = "Некорректный email, пустое ФИО или роль owner/member"
MEMBER_NOT_FOUND_DETAIL = "Участник не найден"
OWNER_ROLE_IMMUTABLE_DETAIL = "Роль владельца изменить нельзя"
ROLE_NOT_FOUND_DETAIL = "Роль не найдена"
SELF_ROLE_IMMUTABLE_DETAIL = "Свою роль изменить нельзя"
MEMBER_ALREADY_ACTIVE_DETAIL = "Сотрудник уже активирован"
INVITATION_RESEND_TOO_SOON_DETAIL = "Повторно отправить приглашение можно не чаще раза в 5 минут"
OWNER_DEACTIVATE_FORBIDDEN_DETAIL = "Владельца деактивировать нельзя"
SELF_DEACTIVATE_FORBIDDEN_DETAIL = "Себя деактивировать нельзя"
MEMBER_ALREADY_DEACTIVATED_DETAIL = "Сотрудник уже деактивирован"
MEMBER_NOT_DEACTIVATED_DETAIL = "Сотрудник не деактивирован"
MEMBER_DEACTIVATED_DETAIL = "Сотрудник деактивирован"

# Длина служебного пароля приглашённого (в байтах): он нужен только чтобы у
# неактивной строки был хеш, а пользователь задаёт свой пароль по ссылке.
SERVICE_PASSWORD_BYTES = 12

# Вид токена для письма-приглашения: по нему видно, откуда пришла ссылка.
INVITATION_TOKEN_KIND = "invitation"

# Повторное письмо-приглашение одному сотруднику — не чаще раза в 5 минут.
INVITATION_RESEND_COOLDOWN = timedelta(minutes=5)


def _as_utc(value: datetime) -> datetime:
    """SQLite отдаёт naive datetime: считаем его UTC, иначе сравнение падает."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


# Совместимый код роли владельца (источник истины — `OrganizationRole.is_owner`).
OWNER_ROLE = "owner"

PRESENCE_PATH = "/presence"
PRESENCE_TTL = timedelta(seconds=120)
PRESENCE_WRITE_INTERVAL = timedelta(seconds=40)

# Описание заголовка отказа по местам для опубликованной схемы.
MEMBER_LIMIT_HEADER_DESCRIPTION = (
    f"Отказ по пределу мест: тариф или пробный период (значение: {MEMBER_LIMIT_HEADER_VALUE})"
)

NOT_FOUND_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": ORGANIZATION_NOT_FOUND_DETAIL,
    },
}


def is_presence_heartbeat(path: str, method: str) -> bool:
    return method == "POST" and path.rstrip("/") == f"/api{router.prefix}{PRESENCE_PATH}"


def create_organization_for_user(db: Session, user: User) -> Organization:
    """Завести пользователю пустую организацию и сделать его владельцем.

    Название и ИНН остаются `NULL`: это пустая заготовка, которую пользователь
    заполнит на странице «Организация». Коммитит вызывающий — активация
    сохраняет организацию и саму активацию одним коммитом.
    """
    from app.role_permissions import seed_organization_roles

    organization = Organization(name=None, inn=None)
    db.add(organization)
    # `flush` нужен, чтобы получить `id` организации до вставки строк членства и ролей.
    db.flush()
    roles = seed_organization_roles(db, organization.id)
    db.add(
        OrganizationMember(
            organization_id=organization.id,
            user_id=user.id,
            role=OWNER_ROLE,
            role_id=roles["owner"].id,
        )
    )
    user.active_organization_id = organization.id
    return organization


def require_organization_membership(user: ActiveUser, db: DbSession) -> OrganizationMember:
    """Членство текущего пользователя в его организации. Иначе — 404.

    Проверяются оба условия: и заполненный `active_organization_id`, и реальная
    строка членства. Одной ссылки в `users` мало — она может пережить удаление
    строки членства.

    Этап `auth_membership` (#309) включает чтение строки членства целиком, в том
    числе ожидание соединения из пула.
    """
    with stage("auth_membership"):
        if user.active_organization_id is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, ORGANIZATION_NOT_FOUND_DETAIL)

        membership = db.scalar(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == user.active_organization_id,
                OrganizationMember.user_id == user.id,
            )
        )
        if membership is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, ORGANIZATION_NOT_FOUND_DETAIL)
        if membership.deactivated_at is not None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, MEMBER_ACCESS_DISABLED_DETAIL)
        return membership


def _require_permission_edit(
    db: Session, membership: OrganizationMember, key: str, detail: str
) -> None:
    from app.role_permissions import permissions_for

    if not has_edit(permissions_for(db, membership), key):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail)


def require_organization_edit(
    membership: Annotated[OrganizationMember, Depends(require_organization_membership)],
    db: DbSession,
) -> OrganizationMember:
    """Правка организации: право `organization` уровня edit."""
    _require_permission_edit(
        db,
        membership,
        "organization",
        "Нет права на изменение раздела «Организация»",
    )
    return membership


def require_members_edit(
    membership: Annotated[OrganizationMember, Depends(require_organization_membership)],
    db: DbSession,
) -> OrganizationMember:
    """Управление участниками: право `members` уровня edit."""
    _require_permission_edit(
        db,
        membership,
        "members",
        "Нет права на изменение раздела «Сотрудники»",
    )
    return membership


def require_organization_owner(
    membership: Annotated[OrganizationMember, Depends(require_organization_membership)],
    db: DbSession,
) -> OrganizationMember:
    """Членство владельца организации. Иначе — 403 «Недостаточно прав»."""
    from app.role_permissions import is_owner_membership

    if not is_owner_membership(db, membership):
        raise HTTPException(status.HTTP_403_FORBIDDEN, ORGANIZATION_EDIT_FORBIDDEN_DETAIL)
    return membership


Membership = Annotated[OrganizationMember, Depends(require_organization_membership)]
OrganizationEditableMembership = Annotated[OrganizationMember, Depends(require_organization_edit)]
MembersEditableMembership = Annotated[OrganizationMember, Depends(require_members_edit)]
OwnerMembership = Annotated[OrganizationMember, Depends(require_organization_owner)]


def load_organization(db: Session, organization_id: int) -> Organization:
    organization = db.get(Organization, organization_id)
    if organization is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, ORGANIZATION_NOT_FOUND_DETAIL)
    return organization


def _lock_organization(db: Session, organization_id: int) -> Organization:
    """Заблокировать строку организации на время транзакции.

    Два одновременных приглашения иначе посчитали бы сотрудников по одному и
    тому же состоянию и вместе проскочили бы лимит пробного периода.
    """
    organization = db.scalar(
        select(Organization).where(Organization.id == organization_id).with_for_update()
    )
    if organization is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, ORGANIZATION_NOT_FOUND_DETAIL)
    return organization


def _employee_count(db: Session, organization_id: int) -> int:
    """Сколько сотрудников в организации, не считая владельца."""
    owner_roles = select(OrganizationRole.id).where(
        OrganizationRole.organization_id == organization_id,
        OrganizationRole.is_owner.is_(True),
    )
    not_owner = or_(
        OrganizationMember.role_id.is_(None) & (OrganizationMember.role != OWNER_ROLE),
        OrganizationMember.role_id.is_not(None) & OrganizationMember.role_id.notin_(owner_roles),
    )
    return (
        db.scalar(
            select(func.count())
            .select_from(OrganizationMember)
            .where(
                OrganizationMember.organization_id == organization_id,
                not_owner,
                OrganizationMember.deactivated_at.is_(None),
            )
        )
        or 0
    )


def _suggested_tariff_name(db: Session, limit: int) -> str | None:
    """Тариф, на который стоит перейти при пределе `limit`: ближайший просторный.

    Ищем среди опубликованного прайса ярус с наименьшим пределом, который больше
    текущего, а если такого нет — первый безлимитный. Имя берётся у месячной
    строки яруса: у остальных к названию добавлен срок, и в тексте отказа «Рост ·
    12 месяцев» читался бы как отдельный тариф.
    """
    candidates = list(
        db.scalars(
            select(Tariff).where(Tariff.is_visible.is_(True)).order_by(Tariff.position, Tariff.id)
        )
    )
    wider = [
        tariff
        for tariff in candidates
        if tariff.max_members is not None and tariff.max_members > limit
    ]
    if wider:
        # Ближайший ярус по местам, а внутри яруса — первая по порядку строка.
        best_limit = min(tariff.max_members for tariff in wider if tariff.max_members is not None)
        return next(tariff.name for tariff in wider if tariff.max_members == best_limit)
    unlimited = [tariff for tariff in candidates if tariff.max_members is None]
    return unlimited[0].name if unlimited else None


def _member_limit(db: Session, user: User, organization_id: int) -> tuple[int | None, str | None]:
    """Предел мест организации и тариф, на который стоит перейти.

    `None` в пределе — без ограничения: так продаётся безлимитный ярус, так
    работает закрытый кабинет без тарифа и пробного периода, и так же выглядит
    пробный период с незаданной настройкой `trial_member_limit`. Без тарифа
    предел даёт только заданная настройка пробного периода.
    """
    state = subscription_state(db, organization_id)
    if state.tariff is not None:
        limit = state.member_limit
    elif trial_state(db, user).is_active:
        limit = get_settings().trial_member_limit
    else:
        limit = None
    if limit is None:
        return None, None
    return limit, _suggested_tariff_name(db, limit)


def _member_limit_detail(limit: int, tariff_name: str | None) -> str:
    """Текст отказа по местам: дословно тот, что показывает фронт.

    Название тарифа подставляется только тогда, когда в прайсе есть куда
    переходить: обещать «перейдите на тариф», которого нет, нельзя.
    """
    if tariff_name is None:
        return f"Достигнут предел мест ({limit})"
    return f"Достигнут предел мест ({limit}). Перейдите на тариф «{tariff_name}»"


def _ensure_member_limit(db: Session, user: User, organization_id: int) -> None:
    """Отказать, когда приглашение упирается в предел мест.

    Предел — это `max_members` действующего тарифа, а без тарифа — настройка
    пробного периода `trial_member_limit`; незаданная настройка предела не
    даёт, и приглашения не ограничены. Понижение предела никогда не выгоняет
    людей: проверка стоит только на приглашении, поэтому уже приглашённые
    продолжают работать.

    Блокировка организации нужна и здесь: два одновременных приглашения иначе
    посчитали бы сотрудников по одному и тому же состоянию и вместе проскочили
    бы предел.
    """
    limit, tariff_name = _member_limit(db, user, organization_id)
    if limit is None:
        return
    _lock_organization(db, organization_id)
    if _employee_count(db, organization_id) >= limit:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            _member_limit_detail(limit, tariff_name),
            headers={MEMBER_LIMIT_HEADER: MEMBER_LIMIT_HEADER_VALUE},
        )


@router.get(
    "",
    response_model=OrganizationResponse,
    summary="Организация пользователя",
    responses=NOT_FOUND_RESPONSES,
)
def read_organization(membership: Membership, db: DbSession) -> OrganizationResponse:
    """Любой участник организации, роль не важна: это чтение своих данных."""
    return OrganizationResponse.model_validate(load_organization(db, membership.organization_id))


@router.get(
    "/lookup",
    response_model=OrganizationLookupResponse,
    summary="Найти организацию по ИНН в DaData",
    responses={
        **NOT_FOUND_RESPONSES,
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": ErrorResponse,
            "description": INN_FORMAT_MESSAGE,
        },
    },
)
def lookup_organization(
    inn: str, membership: Membership, db: DbSession
) -> OrganizationLookupResponse:
    """Подсказать реквизиты организации по ИНН.

    Доступ как у чтения организации (`Membership`), а не `OrganizationEditableMembership`:
    поиск ничего не меняет, и роль без права правки им тоже пользуется.

    Неудачный поиск — это `200` с `found: false`, а не ошибка: форма остаётся
    рабочей, а пользователь видит разный текст для «не найдено», «сервис
    недоступен» и «ИНН занят другой организацией». `422` остаётся только за ИНН
    не по формату — это ошибка ввода.
    """
    try:
        normalized = normalize_inn(inn)
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, INN_FORMAT_MESSAGE) from None
    if normalized is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, INN_FORMAT_MESSAGE)

    # Занятый ИНН проверяется до похода в DaData: реквизиты чужой организации
    # пользователю не нужны, а ИНН в базе уникален — сохранить его всё равно
    # нельзя. Так о конфликте видно сразу при вводе, а не только после правки.
    if inn_taken(db, normalized, membership.organization_id):
        return OrganizationLookupResponse(found=False, reason="inn_taken", details=None)

    try:
        found = dadata.lookup_organization(normalized)
    except dadata.DadataUnavailable:
        # Недоступность внешнего сервиса не блокирует сохранение: пользователь
        # проверяет ИНН сам, а причина ответа различима на форме.
        return OrganizationLookupResponse(found=False, reason="unavailable", details=None)

    if found is None:
        return OrganizationLookupResponse(found=False, reason="not_found", details=None)

    return OrganizationLookupResponse(
        found=True,
        reason=None,
        details=OrganizationLookupDetails(
            name=found.name,
            kpp=found.kpp,
            ogrn=found.ogrn,
            address=found.address,
        ),
    )


@router.patch(
    "",
    response_model=OrganizationResponse,
    summary="Изменить название, ИНН и реквизиты организации",
    responses={
        **NOT_FOUND_RESPONSES,
        # Тело, которое не декодируется как UTF-8, FastAPI превращает в 400
        # «There was an error parsing the body» — этот код обязан быть в схеме.
        status.HTTP_400_BAD_REQUEST: {
            "model": ErrorResponse,
            "description": "Тело запроса не разбирается как JSON",
        },
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": INN_CONFLICT_DETAIL,
        },
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": ErrorResponse,
            "description": "Некорректный ИНН или пустое название",
        },
    },
)
def update_organization(
    payload: UpdateOrganizationRequest,
    membership: OrganizationEditableMembership,
    db: DbSession,
) -> OrganizationResponse:
    organization = load_organization(db, membership.organization_id)

    if payload.inn is not None and inn_taken(db, payload.inn, organization.id):
        raise HTTPException(status.HTTP_409_CONFLICT, INN_CONFLICT_DETAIL)

    organization.name = payload.name
    organization.inn = payload.inn
    organization.kpp = payload.kpp
    organization.ogrn = payload.ogrn
    organization.address = payload.address
    try:
        db.commit()
    except IntegrityError:
        # Две одновременные правки на один ИНН: уникальный индекс сработал.
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, INN_CONFLICT_DETAIL) from None
    db.refresh(organization)
    return OrganizationResponse.model_validate(organization)


def inn_taken(db: Session, inn: str, organization_id: int) -> bool:
    """Занят ли ИНН другой организацией. Своя собственная — не конфликт."""
    return (
        db.scalar(
            select(Organization.id).where(
                Organization.inn == inn,
                Organization.id != organization_id,
            )
        )
        is not None
    )


def _member_response(
    db: Session, member: OrganizationMember, user: User
) -> OrganizationMemberResponse:
    """Собрать ответ по строке членства и её учётной записи."""
    from app.role_permissions import (
        CUSTOM_ROLE_CODE,
        membership_role_code,
        membership_role_name,
        resolve_membership_role,
    )

    role = resolve_membership_role(db, member)
    if role is not None:
        role_id: int | None = role.id
        role_name = role.name
        role_code = "owner" if role.is_owner else (role.code or CUSTOM_ROLE_CODE)
    else:
        role_id = member.role_id
        role_name = membership_role_name(db, member)
        role_code = membership_role_code(db, member) or ""
    return OrganizationMemberResponse(
        id=member.id,
        email=user.email,
        full_name=user.full_name,
        role_id=role_id,
        role_name=role_name,
        role=role_code,
        is_active=user.is_active,
        is_deactivated=member.deactivated_at is not None,
        deactivated_at=member.deactivated_at,
        created_at=member.created_at,
    )


def _queue_invitation_email(
    background_tasks: BackgroundTasks,
    db: Session,
    organization_id: int,
    user: User,
    token: str,
) -> None:
    """Поставить письмо-приглашение в фон с текущим названием организации.

    Название идёт в письмо оборотом «Администратор организации «…»». Оно
    nullable: у организации без названия оборот останется пустым.
    """
    organization = db.get(Organization, organization_id)
    background_tasks.add_task(
        send_invitation_email_task,
        to=user.email,
        full_name=user.full_name,
        token=token,
        organization_name=organization.name if organization is not None else None,
    )


@router.get(
    "/members",
    response_model=list[OrganizationMemberResponse],
    summary="Участники организации",
    responses=NOT_FOUND_RESPONSES,
)
def read_members(membership: Membership, db: DbSession) -> list[OrganizationMemberResponse]:
    """Участники организации — любой её участник, роль значения не имеет.

    Приглашённый, который ещё не открыл письмо, тоже в списке: `is_active`
    отличает его от того, кто уже активировал кабинет.
    """
    rows = db.execute(
        select(OrganizationMember, User)
        .join(User, User.id == OrganizationMember.user_id)
        .where(OrganizationMember.organization_id == membership.organization_id)
        .order_by(OrganizationMember.id)
    ).all()
    return [_member_response(db, member, user) for member, user in rows]


@router.patch(
    "/members/{member_id}",
    response_model=OrganizationMemberResponse,
    summary="Изменить роль участника организации",
    responses={
        **NOT_FOUND_RESPONSES,
        # Тело, которое не декодируется как UTF-8, FastAPI превращает в 400
        # «There was an error parsing the body» — этот код обязан быть в схеме.
        status.HTTP_400_BAD_REQUEST: {
            "model": ErrorResponse,
            "description": "Тело запроса не разбирается как JSON",
        },
        status.HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": f"{ORGANIZATION_EDIT_FORBIDDEN_DETAIL}, "
            f"{OWNER_ROLE_IMMUTABLE_DETAIL} или {SELF_ROLE_IMMUTABLE_DETAIL}",
        },
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": f"{ORGANIZATION_NOT_FOUND_DETAIL} или {MEMBER_NOT_FOUND_DETAIL}",
        },
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": ErrorResponse,
            "description": f"{ROLE_NOT_FOUND_DETAIL} или лишнее поле",
        },
    },
)
def update_member_role(
    payload: UpdateMemberRoleRequest,
    member_id: Annotated[int, Path(ge=1)],
    membership: MembersEditableMembership,
    db: DbSession,
) -> OrganizationMemberResponse:
    """Сменить роль участника своей организации.

    Доступно тому, у кого есть право `members` уровня `edit`
    (`MembersEditableMembership`). Цель ищется только внутри организации
    вызывающего: участник чужой организации для него не существует и даёт `404`,
    а не `403` — иначе по коду ответа можно было бы перечислять чужие строки.

    Владельца сменить нельзя (`403`): у организации он один и появляется при
    активации кабинета. Свою роль сменить тоже нельзя: иначе обладатель права
    на изменение участников выписал бы себе владельца или потерял бы доступ к
    правке одним неверным кликом. Остальным
    участникам роль меняется молча — сервер не пересчитывает права уже открытых
    сессий, поэтому новый доступ подхватывается следующим `/api/me`.
    """
    member = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.id == member_id,
            OrganizationMember.organization_id == membership.organization_id,
        )
    )
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBER_NOT_FOUND_DETAIL)
    from app.role_permissions import is_owner_membership

    if is_owner_membership(db, member):
        raise HTTPException(status.HTTP_403_FORBIDDEN, OWNER_ROLE_IMMUTABLE_DETAIL)
    if member.id == membership.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, SELF_ROLE_IMMUTABLE_DETAIL)
    role = db.scalar(
        select(OrganizationRole).where(
            OrganizationRole.id == payload.role_id,
            OrganizationRole.organization_id == membership.organization_id,
            OrganizationRole.is_owner.is_(False),
        )
    )
    if role is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, ROLE_NOT_FOUND_DETAIL)

    member.role_id = role.id
    member.role = role.code
    db.commit()
    db.refresh(member)

    # Учётной записи может не быть только при битых данных: строка членства без
    # пользователя невозможна. Отвечаем тем же `404`, а не падаем.
    user = db.get(User, member.user_id)
    if user is None:  # pragma: no cover - строка членства без пользователя невозможна
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBER_NOT_FOUND_DETAIL)
    # Роль изменена: уведомляем владельцев организации после коммита.
    push_events.safe_queue_event_for_organization(
        db,
        membership.organization_id,
        push_events.OWNER_MEMBER_ACCEPTED_OR_ROLE_CHANGED,
        f"role:{member.id}",
        body="Роль сотрудника изменена",
    )
    return _member_response(db, member, user)


DEACTIVATE_MEMBER_RESPONSES: dict[int | str, dict[str, object]] = {
    **NOT_FOUND_RESPONSES,
    status.HTTP_403_FORBIDDEN: {
        "model": ErrorResponse,
        "description": (
            f"{ACTIVATION_REQUIRED_DETAIL}, {MEMBER_ACCESS_DISABLED_DETAIL}, "
            f"{ORGANIZATION_EDIT_FORBIDDEN_DETAIL}, {OWNER_DEACTIVATE_FORBIDDEN_DETAIL} "
            f"или {SELF_DEACTIVATE_FORBIDDEN_DETAIL}"
        ),
    },
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": f"{ORGANIZATION_NOT_FOUND_DETAIL} или {MEMBER_NOT_FOUND_DETAIL}",
    },
    status.HTTP_409_CONFLICT: {
        "model": ErrorResponse,
        "description": MEMBER_ALREADY_DEACTIVATED_DETAIL,
    },
}

ACTIVATE_MEMBER_RESPONSES: dict[int | str, dict[str, object]] = {
    **NOT_FOUND_RESPONSES,
    status.HTTP_403_FORBIDDEN: {
        "model": ErrorResponse,
        "description": (
            f"{ACTIVATION_REQUIRED_DETAIL}, {MEMBER_ACCESS_DISABLED_DETAIL} "
            f"или {ORGANIZATION_EDIT_FORBIDDEN_DETAIL}"
        ),
    },
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": f"{ORGANIZATION_NOT_FOUND_DETAIL} или {MEMBER_NOT_FOUND_DETAIL}",
    },
    status.HTTP_409_CONFLICT: {
        "model": ErrorResponse,
        "description": MEMBER_NOT_DEACTIVATED_DETAIL,
    },
}


@router.post(
    "/members/{member_id}/deactivate",
    response_model=OrganizationMemberResponse,
    summary="Деактивировать сотрудника организации",
    responses=DEACTIVATE_MEMBER_RESPONSES,
)
def deactivate_member(
    member_id: Annotated[int, Path(ge=1)],
    membership: MembersEditableMembership,
    db: DbSession,
) -> OrganizationMemberResponse:
    """Закрыть доступ сотрудника к кабинету, сохранив членство, роль и данные.

    Доступно при праве `members` уровня `edit` (`MembersEditableMembership`).
    Участник ищется только в своей организации: чужой или несуществующий даёт
    `404`. Владельца и себя деактивировать нельзя (`403`), повторная деактивация
    — `409`. Живые токены
    пользователя гасятся, чтобы ссылка из письма не открыла кабинет в обход
    отключённого доступа.
    """
    member = db.scalar(
        select(OrganizationMember)
        .where(
            OrganizationMember.id == member_id,
            OrganizationMember.organization_id == membership.organization_id,
        )
        .with_for_update()
    )
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBER_NOT_FOUND_DETAIL)
    from app.role_permissions import is_owner_membership

    if is_owner_membership(db, member):
        raise HTTPException(status.HTTP_403_FORBIDDEN, OWNER_DEACTIVATE_FORBIDDEN_DETAIL)
    if member.id == membership.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, SELF_DEACTIVATE_FORBIDDEN_DETAIL)
    if member.deactivated_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, MEMBER_ALREADY_DEACTIVATED_DETAIL)

    now = datetime.now(UTC)
    member.deactivated_at = now
    db.execute(
        update(ActivationToken)
        .where(ActivationToken.user_id == member.user_id, ActivationToken.used_at.is_(None))
        .values(used_at=now)
    )
    db.commit()
    db.refresh(member)
    user = db.get(User, member.user_id)
    if user is None:  # pragma: no cover - строка членства без пользователя невозможна
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBER_NOT_FOUND_DETAIL)
    return _member_response(db, member, user)


@router.post(
    "/members/{member_id}/activate",
    response_model=OrganizationMemberResponse,
    summary="Активировать сотрудника организации",
    responses=ACTIVATE_MEMBER_RESPONSES,
)
def activate_member(
    member_id: Annotated[int, Path(ge=1)],
    membership: MembersEditableMembership,
    db: DbSession,
) -> OrganizationMemberResponse:
    """Вернуть доступ сотруднику организации.

    Доступно при праве `members` уровня `edit` (`MembersEditableMembership`).
    Участник ищется только в своей организации: чужой или несуществующий даёт `404`. Активация не
    деактивированного сотрудника — `409`: снимать нечего.
    """
    member = db.scalar(
        select(OrganizationMember)
        .where(
            OrganizationMember.id == member_id,
            OrganizationMember.organization_id == membership.organization_id,
        )
        .with_for_update()
    )
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBER_NOT_FOUND_DETAIL)
    if member.deactivated_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, MEMBER_NOT_DEACTIVATED_DETAIL)

    member.deactivated_at = None
    db.commit()
    db.refresh(member)
    user = db.get(User, member.user_id)
    if user is None:  # pragma: no cover - строка членства без пользователя невозможна
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBER_NOT_FOUND_DETAIL)
    return _member_response(db, member, user)


@router.post(
    "/members/{member_id}/invitation/resend",
    response_model=OrganizationMemberResponse,
    summary="Отправить приглашение сотруднику ещё раз",
    responses={
        **NOT_FOUND_RESPONSES,
        status.HTTP_403_FORBIDDEN: {
            "model": ErrorResponse,
            "description": f"{ACTIVATION_REQUIRED_DETAIL} или {ORGANIZATION_EDIT_FORBIDDEN_DETAIL}",
        },
        status.HTTP_404_NOT_FOUND: {
            "model": ErrorResponse,
            "description": f"{ORGANIZATION_NOT_FOUND_DETAIL} или {MEMBER_NOT_FOUND_DETAIL}",
        },
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": f"{MEMBER_ALREADY_ACTIVE_DETAIL} или {MEMBER_DEACTIVATED_DETAIL}",
        },
        status.HTTP_429_TOO_MANY_REQUESTS: {
            "model": ErrorResponse,
            "description": INVITATION_RESEND_TOO_SOON_DETAIL,
        },
    },
)
def resend_member_invitation(
    member_id: Annotated[int, Path(ge=1)],
    background_tasks: BackgroundTasks,
    membership: MembersEditableMembership,
    db: DbSession,
) -> OrganizationMemberResponse:
    """Повторно отправить письмо-приглашение неактивному сотруднику организации.

    Доступно при праве `members` уровня `edit` (`MembersEditableMembership`).
    Участник ищется только в организации вызывающего: чужой или несуществующий
    даёт `404`, а не `403` — иначе по коду ответа можно было бы перечислять
    чужие строки.

    Прежние живые ссылки `invitation` не гасим: письмо с новой ссылкой не должно
    ломать уже отправленную. При активации по любой из живых ссылок остальные
    погасит сама активация. Пауза в 5 минут считается по последнему токену
    `kind="invitation"` этого сотрудника, лимит у каждого свой.
    """
    member = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.id == member_id,
            OrganizationMember.organization_id == membership.organization_id,
        )
    )
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBER_NOT_FOUND_DETAIL)
    if member.deactivated_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, MEMBER_DEACTIVATED_DETAIL)
    # Блокируем строку учётной записи сотрудника до чтения последнего токена:
    # иначе два одновременных запроса прочитали бы одно и то же состояние и оба
    # выпустили новый токен в обход паузы (гонка check-then-write). Блокировка
    # на уровне пользователя, а не организации: пауза у каждого сотрудника своя.
    user = db.scalar(select(User).where(User.id == member.user_id).with_for_update())
    if user is None:  # pragma: no cover - строка членства без пользователя невозможна
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBER_NOT_FOUND_DETAIL)
    if user.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, MEMBER_ALREADY_ACTIVE_DETAIL)

    last_created = db.scalar(
        select(ActivationToken.created_at)
        .where(
            ActivationToken.user_id == user.id,
            ActivationToken.kind == INVITATION_TOKEN_KIND,
        )
        .order_by(ActivationToken.created_at.desc(), ActivationToken.id.desc())
        .limit(1)
    )
    now = datetime.now(UTC)
    if last_created is not None and _as_utc(last_created) > now - INVITATION_RESEND_COOLDOWN:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, INVITATION_RESEND_TOO_SOON_DETAIL)

    token = issue_activation_token(db, user.id, kind=INVITATION_TOKEN_KIND)
    db.commit()
    _queue_invitation_email(background_tasks, db, membership.organization_id, user, token)
    return _member_response(db, member, user)


@router.post(
    PRESENCE_PATH,
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Обновить статус присутствия текущего участника",
    responses=NOT_FOUND_RESPONSES,
)
def mark_presence(request: Request, membership: Membership, db: DbSession) -> None:
    if getattr(request.state, "impersonated_session", False):
        return
    now = datetime.now(UTC)
    active_user = (
        select(User.id)
        .where(
            User.id == membership.user_id,
            User.active_organization_id == membership.organization_id,
            User.is_active.is_(True),
        )
        .exists()
    )
    updated = db.scalar(
        update(OrganizationMember)
        .where(
            OrganizationMember.id == membership.id,
            active_user,
            or_(
                OrganizationMember.last_seen_at.is_(None),
                OrganizationMember.last_seen_at <= now - PRESENCE_WRITE_INTERVAL,
            ),
        )
        .values(last_seen_at=now)
        .returning(OrganizationMember.id)
        .execution_options(synchronize_session=False)
    )
    if updated is not None:
        db.commit()


@router.get(
    "/members/presence",
    response_model=OrganizationPresenceResponse,
    summary="Участники организации онлайн",
    responses=NOT_FOUND_RESPONSES,
)
def read_presence(
    response: Response, membership: Membership, db: DbSession
) -> OrganizationPresenceResponse:
    online = db.scalars(
        select(OrganizationMember.id)
        .join(User, User.id == OrganizationMember.user_id)
        .where(
            OrganizationMember.organization_id == membership.organization_id,
            User.active_organization_id == membership.organization_id,
            User.is_active.is_(True),
            OrganizationMember.deactivated_at.is_(None),
            OrganizationMember.last_seen_at > datetime.now(UTC) - PRESENCE_TTL,
        )
        .order_by(OrganizationMember.id)
    )
    response.headers["Cache-Control"] = "no-store"
    return OrganizationPresenceResponse(online_member_ids=list(online))


@router.post(
    "/invitations",
    status_code=status.HTTP_201_CREATED,
    response_model=OrganizationMemberResponse,
    summary="Пригласить сотрудника в организацию",
    responses={
        **NOT_FOUND_RESPONSES,
        status.HTTP_400_BAD_REQUEST: {
            "model": ErrorResponse,
            "description": "Тело запроса не разбирается как JSON",
        },
        status.HTTP_409_CONFLICT: {
            "model": ErrorResponse,
            "description": (
                f"{EMAIL_TAKEN_DETAIL} или отказ по пределу мест (тариф или пробный период)"
            ),
            "headers": {
                MEMBER_LIMIT_HEADER: {
                    "description": MEMBER_LIMIT_HEADER_DESCRIPTION,
                    "schema": {"type": "string"},
                }
            },
        },
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": ErrorResponse,
            "description": INVALID_INVITATION_DETAIL,
        },
    },
)
def invite_member(
    payload: InviteMemberRequest,
    background_tasks: BackgroundTasks,
    membership: MembersEditableMembership,
    db: DbSession,
) -> OrganizationMemberResponse:
    """Завести неактивного сотрудника в организации приглашающего и позвать его письмом.

    Приглашённый появляется сразу: неактивная учётная запись, строки членства и
    живая ссылка-приглашение сохраняются одним коммитом, а письмо уходит фоном
    уже после ответа. Ссылка ведёт на общий экран активации: задав пароль,
    сотрудник попадает в организацию приглашающего, а не заводит свою.

    Приглашать вправе обладатель права `members` уровня `edit`
    (`MembersEditableMembership`): роль участника теперь можно менять
    (`PATCH /members/{id}`), поэтому её выдача — право, а не просто данными.
    Схема по-прежнему отсекает владельца и неизвестную роль.

    Предел мест берётся у действующего тарифа (`max_members`), а без тарифа —
    у настройки пробного периода (`trial_member_limit`); незаданная настройка
    значит «предела нет» и приглашения не ограничивает. Отказ приходит как `409`
    с заголовком `X-Member-Limit`: по нему фронт отличает предел мест от
    конфликта по занятому email, а текст отказа показывает дословно.
    """
    role = db.scalar(
        select(OrganizationRole).where(
            OrganizationRole.id == payload.role_id,
            OrganizationRole.organization_id == membership.organization_id,
            OrganizationRole.is_owner.is_(False),
        )
    )
    if role is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, ROLE_NOT_FOUND_DETAIL)
    email = normalize_email(payload.email)

    caller = db.get(User, membership.user_id)
    if caller is None:  # pragma: no cover - строка членства без пользователя невозможна
        raise HTTPException(status.HTTP_404_NOT_FOUND, ORGANIZATION_NOT_FOUND_DETAIL)
    _ensure_member_limit(db, caller, membership.organization_id)

    # Занятый email — 409 до любых вставок: ничего не создаём и письма не шлём.
    if db.scalar(select(User.id).where(email_condition(email))) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, EMAIL_TAKEN_DETAIL)

    user = User(
        email=email,
        full_name=payload.full_name,
        # Пароль служебный: пользователь его не видит и заменяет своим по ссылке.
        password_hash=hash_password(secrets.token_urlsafe(SERVICE_PASSWORD_BYTES)),
        is_active=False,
    )
    db.add(user)
    try:
        db.flush()
        member = OrganizationMember(
            organization_id=membership.organization_id,
            user_id=user.id,
            role=role.code,
            role_id=role.id,
        )
        db.add(member)
        db.flush()
        user.active_organization_id = membership.organization_id
        # Прежние живые ссылки гасим: у письма должна быть ровно одна рабочая.
        db.execute(
            update(ActivationToken)
            .where(ActivationToken.user_id == user.id, ActivationToken.used_at.is_(None))
            .values(used_at=datetime.now(UTC))
        )
        token = issue_activation_token(db, user.id, kind=INVITATION_TOKEN_KIND)
        db.commit()
    except IntegrityError:
        # Гонка на email или на паре «организация — пользователь»: без отката
        # транзакция осталась бы сломанной и уронила следующий запрос.
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, EMAIL_TAKEN_DETAIL) from None
    db.refresh(member)
    db.refresh(user)

    _queue_invitation_email(background_tasks, db, membership.organization_id, user, token)
    return _member_response(db, member, user)
