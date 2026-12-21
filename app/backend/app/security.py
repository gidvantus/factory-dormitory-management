"""Пароли и сессии.

Здесь собрано всё, что относится к аутентификации: хеширование и проверка
пароля, выпуск и разбор JWT, cookie сессии и зависимости, достающие текущего
пользователя. Роуты и экраны не знают, как именно устроен токен, поэтому слой
можно заменить (например, на внешний OIDC), не трогая их.

Две зависимости разделены по смыслу: `CurrentUser` — «кто это», `ActiveUser` —
«кто это и кабинет активирован». Неактивному доступна только активация.
"""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import compare_digest, token_urlsafe
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError
from pwdlib.hashers.argon2 import Argon2Hasher
from sqlalchemy.orm import Session

from app import audit
from app.config import get_settings
from app.db import get_db
from app.models.activation import ActivationToken
from app.models.user import User
from app.schemas.user import ErrorResponse
from app.sql_diagnostics import stage

# Длина открытого токена активации: 32 байта энтропии подобрать нельзя.
ACTIVATION_TOKEN_BYTES = 32

# Единственный экземпляр хешера: argon2 сам держит параметры и соль.
_password_hash = PasswordHash((Argon2Hasher(),))


def hash_password(password: str) -> str:
    """argon2-хеш для хранения в базе."""
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Проверка пароля. argon2 сравнивает хеши в постоянном времени."""
    try:
        return _password_hash.verify(password, password_hash)
    except UnknownHashError:
        # Испорченный или чужой формат хеша — это просто неуспешная проверка.
        return False


def create_access_token(subject: str, *, impersonated: bool = False) -> str:
    """JWT с идентификатором пользователя в `sub`.

    `impersonated` дописывает claim `imp`: так подписан и ссылочный токен
    поддержки, и сессия, выпущенная по ссылке. Обычные сессии (вход, активация,
    восстановление) признака не несут — иначе журнал молчал бы у всех.
    """
    settings = get_settings()
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": subject,
        "iat": now,
        "exp": now + timedelta(days=settings.jwt_expire_days),
    }
    if impersonated:
        payload[IMPERSONATION_CLAIM] = IMPERSONATION_CLAIM_VALUE
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any] | None:
    """Разбор токена. Любая проблема (подпись, срок, формат) — это `None`."""
    settings = get_settings()
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        return None


def session_cookie() -> dict[str, Any]:
    """Параметры cookie сессии: httpOnly, SameSite=Lax, срок жизни — как у токена."""
    settings = get_settings()
    return {
        "key": settings.session_cookie_name,
        "httponly": True,
        "samesite": "lax",
        "secure": settings.session_cookie_secure,
        "path": "/",
        "max_age": settings.jwt_expire_days * 24 * 60 * 60,
    }


def expired_session_cookie() -> dict[str, Any]:
    """Те же атрибуты, но без срока: ими cookie удаляется."""
    settings = get_settings()
    return {
        "key": settings.session_cookie_name,
        "httponly": True,
        "samesite": "lax",
        "secure": settings.session_cookie_secure,
        "path": "/",
    }


def unauthorized() -> HTTPException:
    """Один и тот же ответ на «нет cookie», «токен истёк» и «сессии нет в базе»."""
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Требуется авторизация",
        headers={"WWW-Authenticate": "Bearer"},
    )


def hash_activation_token(token: str) -> str:
    """Хеш токена для базы: утечка строки не даёт активировать чужой кабинет."""
    return sha256(token.encode("utf-8")).hexdigest()


# Claim «сессия поддержки». Им помечены и ссылочный токен, и сессия, выпущенная
# по ссылке: по нему журнал действий молчит, а уведомления не рассылаются.
# На самой сессии новых обязательных claim'ов нет намеренно — они разлогинили бы
# всех, у кого уже есть cookie; отсутствие признака и значит «обычная сессия».
IMPERSONATION_CLAIM = "imp"
IMPERSONATION_CLAIM_VALUE = True

# Вид ссылочного токена. Ссылка и сессия подписаны одним секретом и раньше
# отличались только признаком `imp`, поэтому сессионный JWT (срок 7 дней) проходил
# в `POST /api/auth/impersonate` как ссылка и продлевался этим же запросом —
# «2 минуты» ограничивали вход, но не доступ. Теперь ссылка помечена своим видом,
# и ручка входа требует именно его: сессия ссылкой не считается, а ссылку как
# cookie предъявить по-прежнему можно — это ограничение из постановки остаётся.
# Отдельного `exp`-контроля здесь нет: срок проверяет `decode_access_token`.
IMPERSONATION_TYPE_CLAIM = "typ"
IMPERSONATION_LINK_TYPE = "impersonation_link"

# Текст отказа входа по ссылке поддержки: подпись, срок, claim и битое тело
# токена — всё это один и тот же отказ, различать их клиенту незачем.
IMPERSONATION_LINK_INVALID_DETAIL = "Ссылка входа недействительна"

# Тот же текст, что у отказов кабинета: кабинет не активирован — входить некуда.
# Экраны показывают `detail` дословно, поэтому текст один на весь проект.
CABINET_NOT_ACTIVATED_DETAIL = "Кабинет не активирован"


def activation_expires_at(now: datetime | None = None) -> datetime:
    """Момент, до которого ссылка активации живёт."""
    return (now or datetime.now(UTC)) + timedelta(hours=get_settings().activation_token_ttl_hours)


def issue_activation_token(db: Session, user_id: int, *, kind: str = "activation") -> str:
    """Выпустить одноразовую ссылку: открытый токен возвращается, в базу идёт хеш.

    `kind` различает письмо активации и письмо восстановления пароля: по нему
    потом видно, откуда пришла ссылка, хотя экран смены пароля у них общий.

    Коммитит вызывающий: регистрация сохраняет пользователя и токен вместе,
    а повторная отправка — пометку старых токенов и новый одним коммитом.
    """
    token = token_urlsafe(ACTIVATION_TOKEN_BYTES)
    db.add(
        ActivationToken(
            user_id=user_id,
            kind=kind,
            token_hash=hash_activation_token(token),
            expires_at=activation_expires_at(),
        )
    )
    return token


def impersonation_expires_at(now: datetime | None = None) -> datetime:
    """Момент, до которого живёт ссылка входа под пользователем."""
    return (now or datetime.now(UTC)) + timedelta(
        seconds=get_settings().impersonation_token_ttl_seconds
    )


def create_impersonation_token(user_id: int, now: datetime | None = None) -> str:
    """Выпустить ссылочный токен поддержки: `sub` — пользователь, тот же секрет.

    Своего секрета у ссылки нет: она подписана тем же `JWT_SECRET`, что и сессия,
    и отличается от неё двумя claim'ами — признаком `imp` и видом
    `typ = impersonation_link`. Вид нужен, чтобы сессия не годилась в ссылку
    (`decode_impersonation_token`), а признак — чтобы журнал и уведомления молчали
    в сессии, выпущенной по этой ссылке. Срок — секунды, а не дни: ссылка живёт в
    адресе страницы сайта и в истории браузера. `now` принимается ради тестов
    просроченного токена — часы в них не подкручиваются.
    """
    settings = get_settings()
    moment = now or datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "iat": moment,
        "exp": impersonation_expires_at(moment),
        IMPERSONATION_CLAIM: IMPERSONATION_CLAIM_VALUE,
        IMPERSONATION_TYPE_CLAIM: IMPERSONATION_LINK_TYPE,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_impersonation_token(token: str) -> int | None:
    """Разобрать ссылочный токен в идентификатор пользователя.

    `None` — любой отказ: битая подпись, истёкший срок, чужой или отсутствующий
    claim, не тот вид токена, нечисловой `sub`. Ручка входа отвечает на это `400`,
    а не `500`: токен приходит из адреса страницы, то есть от кого угодно.

    Вид токена обязателен (`IMPERSONATION_TYPE_CLAIM`): сессия, выпущенная по
    ссылке, тоже несёт `imp`, но жить как ссылка не должна — иначе её 7 дней
    можно продлевать входом по ней самой, и «2 минуты» перестают что-либо
    ограничивать.
    """
    payload = decode_access_token(token)
    if payload is None:
        return None
    if payload.get(IMPERSONATION_CLAIM) is not IMPERSONATION_CLAIM_VALUE:
        return None
    if payload.get(IMPERSONATION_TYPE_CLAIM) != IMPERSONATION_LINK_TYPE:
        return None
    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject.isdigit():
        return None
    return int(subject)


def session_user(request: Request, db: Session) -> tuple[User, bool] | None:
    """Пользователь из cookie сессии и признак сессии поддержки, или `None`.

    Единственное чтение сессии. Здесь живёт вся политика аутентификации: откуда
    берётся токен, как он разбирается, какой claim считается субъектом, что
    значит «пользователя нет» и была ли сессия выпущена по ссылке поддержки.
    И `get_current_user`, и `get_optional_user` вызывают этот помощник —
    поэтому новая проверка (отзыв токена, версия, дополнительный claim)
    появляется в одном месте и действует сразу и на кабинет, и на раздачу
    файлов. Двух копий этой политики быть не должно: раздача файлов — маршрут,
    который отдаёт файлы, и отставшее правило пускало бы по старому.

    Признак возвращается наружу вместе с пользователем, а не живёт в `User`:
    это свойство сессии, а не учётной записи. По нему журнал действий молчит, а
    правила уведомлений не создают доставок.
    """
    settings = get_settings()
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        return None

    payload = decode_access_token(token)
    if payload is None:
        return None

    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject.isdigit():
        return None

    user = db.get(User, int(subject))
    if user is None:
        return None
    impersonated = payload.get(IMPERSONATION_CLAIM) is IMPERSONATION_CLAIM_VALUE
    return user, impersonated


def get_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> User:
    """Текущий пользователь из cookie сессии.

    Неактивный пользователь здесь проходит: он должен дойти до экрана
    активации, а не получить 401 «нет сессии». Рабочие ручки закрывает
    `require_active_user`.
    """
    found = session_user(request, db)
    if found is None:
        raise unauthorized()
    user, impersonated = found
    request.state.impersonated_session = impersonated

    # Аутентификация — единственное место, где пользователь становится известен,
    # поэтому актор для журнала действий дописывается здесь. Запись идёт в общий
    # объект контекста запроса (`app.audit`): синхронная зависимость выполняется
    # в threadpool, где доступна мутация объекта, но не установка `ContextVar`.
    # ФИО передаётся снимком: строка журнала сохраняет копию на момент действия,
    # а не ссылку на `users`, которая дала бы текущее имя при чтении.
    # Признак сессии поддержки едет туда же: в такой сессии журнал пишется без
    # организации, а уведомления молчат (`app.audit`, `app.notification_rules`).
    audit.record_actor(
        user.id,
        user.active_organization_id,
        user.full_name,
        impersonated=impersonated,
    )

    return user


# Текст 403 дословно совпадает с тем, что показывает фронт на экране активации.
ACTIVATION_REQUIRED_DETAIL = "Активируйте личный кабинет"

CurrentUser = Annotated[User, Depends(get_current_user)]


def require_active_user(user: CurrentUser) -> User:
    """Тот же пользователь, но с активированным кабинетом. Иначе — 403.

    Этап `auth_user` (#309) измеряет проверку целиком: она идёт до тела ручки, и
    без метки её время попадало в «прочее». Зависимость `CurrentUser` (чтение
    сессии и пользователя) выполняется до вызова этой функции, поэтому в этап
    входит только сама проверка — вместе с ожиданием соединения, если оно тут
    нужно.
    """
    with stage("auth_user"):
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=ACTIVATION_REQUIRED_DETAIL,
            )
        return user


ActiveUser = Annotated[User, Depends(require_active_user)]


def get_optional_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> User | None:
    """Пользователь из cookie сессии или `None`, если сессии нет.

    Для раздачи файлов (`/uploads/{key}`): ссылку открывает браузер, и «сессии
    нет» — это не ошибка клиента, а аноним, которому файл закрыт. Поэтому здесь
    нет ни 401, ни `WWW-Authenticate`, в отличие от `get_current_user`. Само
    чтение сессии — то же самое (`session_user`), а не его копия.

    Актором журнала действий пользователь здесь **не становится**: скачивание
    файла — чтение, а не действие кабинета, и записывать его в журнал от имени
    пользователя незачем (иначе каждая ссылка из письма была бы строкой журнала).

    Признак сессии поддержки здесь не нужен и наружу не отдаётся: у анонима, как
    и у скачивания файла, актора журнала нет вовсе.
    """
    found = session_user(request, db)
    return None if found is None else found[0]


# Тот же пользователь, но «может быть анонимом»: значение `None` — нормальный
# результат, а не ошибка.
OptionalUser = Annotated[User | None, Depends(get_optional_user)]

# Единое описание этого 403 для `responses=` рабочих роутеров.
ACTIVE_USER_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_403_FORBIDDEN: {
        "model": ErrorResponse,
        "description": ACTIVATION_REQUIRED_DETAIL,
    }
}

# Заголовок, которым бот доказывает CRM, что он бот. Не cookie: бот не человек и
# сессии у него нет.
BOT_TOKEN_HEADER = "X-Bot-Token"

# Единый текст 401 для роутов бота. Точная причина отказа не называется: иначе по
# ответу можно было бы отличить «нет заголовка» от «неверный токен».
INVALID_BOT_TOKEN_DETAIL = "Неверный сервисный токен"


def _secret_matches(provided: str, expected: str) -> bool:
    """Сверить значение заголовка с секретом в постоянном времени и без исключений.

    `secrets.compare_digest` для двух `str` бросает `TypeError`, если в них есть
    не-ASCII: заголовок с байтом вне ASCII (h11 пропускает obs-text) Starlette
    отдаёт строкой в latin-1, и обычное сравнение превратило бы отказ в `500` с
    traceback вместо `401`. Поэтому сравниваются байты UTF-8 — так же, как в
    `credentials_match`, где от этого зависит вход оператора.

    Сравнение побайтовое на обеих сторонах, поэтому значение секрета остаётся
    секретом: время ответа не зависит от того, какая половина не сошлась.
    """
    return compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def require_service_bot(request: Request) -> None:
    """Пропустить только бота: заголовок `X-Bot-Token` сверяется с секретом.

    Секрет приходит из окружения (`TELEGRAM_SERVICE_TOKEN`) и не является токеном
    BotFather. Сравнение — в постоянном времени (`secrets.compare_digest`), а
    неверный токен не пишется в лог: иначе значение секрета попало бы в логи
    поддержки. Пустой настроенный секрет закрывает роуты целиком: без него
    отличить бота от постороннего нельзя. Мусорный (не-ASCII) заголовок — это
    просто неверный токен, а не `500`: сравнение идёт байтами (`_secret_matches`).
    """
    settings = get_settings()
    expected = settings.telegram_service_token
    provided = request.headers.get(BOT_TOKEN_HEADER, "")
    if not expected or not provided or not _secret_matches(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=INVALID_BOT_TOKEN_DETAIL,
        )


# Зависимость роутов бота: работает как «пропуск», значение не нужно.
ServiceBot = Annotated[None, Depends(require_service_bot)]


# Заголовок, которым кабинет оператора доказывает основному API, что он кабинет.
# Не cookie: у кабинета своя сессия (`operator_session`), и основному API она не
# предъявляется — иначе cookie кабинета открывала бы платформенные данные.
OPERATOR_TOKEN_HEADER = "X-Operator-Token"

# Тот же текст, что у бота: точная причина отказа не называется, иначе по ответу
# можно было бы отличить «нет заголовка» от «неверный токен».
INVALID_OPERATOR_TOKEN_DETAIL = "Неверный сервисный токен"


def operator_service_token_matches(request: Request) -> bool:
    """Совпадает ли заголовок кабинета оператора с настроенным секретом.

    Отдельный помощник нужен ручкам с двумя входами (объявления #414): по нему
    они отличают «пришёл кабинет оператора» от «пришёл пользователь». Пустой
    настроенный секрет не совпадает ни с чем — как и в `require_operator_service`.
    """
    settings = get_settings()
    expected = settings.operator_service_token
    provided = request.headers.get(OPERATOR_TOKEN_HEADER, "")
    return bool(expected and provided and _secret_matches(provided, expected))


def require_operator_service(request: Request) -> None:
    """Пропустить только кабинет оператора: заголовок сверяется с секретом.

    Секрет приходит из окружения (`OPERATOR_SERVICE_TOKEN`) и это не секрет бота
    (`TELEGRAM_SERVICE_TOKEN`) и не cookie основного кабинета (`crm_session`):
    платформенные данные открывает только сервисный контур. Сравнение — в
    постоянном времени (`secrets.compare_digest`), а неверный токен не пишется в
    лог: иначе значение секрета попало бы в логи поддержки. Пустой настроенный
    секрет закрывает ручки целиком: без него отличить кабинет от постороннего
    нельзя. Мусорный (не-ASCII) заголовок — это просто неверный токен, а не
    `500`: сравнение идёт байтами (`_secret_matches`), поэтому обещанное «три
    отказа побайтово одинаковы» держится и для такого заголовка.
    """
    if not operator_service_token_matches(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=INVALID_OPERATOR_TOKEN_DETAIL,
        )


# Зависимость платформенных роутов: работает как «пропуск», значение не нужно.
OperatorService = Annotated[None, Depends(require_operator_service)]
