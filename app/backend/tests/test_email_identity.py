"""Адрес как логин без учёта регистра (#277).

Обычный уникальный индекс по `users.email` различает регистр, поэтому в базе
могли оказаться `Legacy@Example.COM` и `legacy@example.com` — два логина на один
адрес, причём второй входил только со своим регистром, а вход нормализует адрес.
Тесты проверяют обе половины правки: запись хранит адрес в нижнем регистре
(функциональный уникальный индекс в схеме модели), а поиск входит и находит
строки, записанные раньше в другом регистре (сравнение по `lower`).

Строки «из прошлого» заводятся ядром SQLAlchemy (`insert(User)`), мимо
валидатора модели: иначе ORM нормализовала бы адрес и проверять было бы нечего.
"""

from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api import recovery as recovery_api
from app.api.organization import EMAIL_TAKEN_DETAIL as INVITATION_EMAIL_TAKEN_DETAIL
from app.api.platform_users import EMAIL_TAKEN_DETAIL as PLATFORM_EMAIL_TAKEN_DETAIL
from app.config import get_settings
from app.models.activation import ActivationToken
from app.models.user import User
from app.security import hash_password
from tests.conftest import TEST_PASSWORD, create_user, login, organizations_for

RECOVERY_PATH = "/api/auth/password-recovery"
REGISTER_PATH = "/api/auth/register"
INVITATIONS_PATH = "/api/organization/invitations"

LEGACY_EMAIL = "Legacy@Example.COM"
NORMALIZED_EMAIL = "legacy@example.com"
OPERATOR_TOKEN = "unit-test-operator-service-token"
REGISTER_PAYLOAD = {"full_name": "Иванов Иван", "consent": True, "terms_accepted": True}


@pytest.fixture
def operator_token(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Сервисный токен кабинета оператора: без него ручка закрыта `401`."""
    monkeypatch.setenv("OPERATOR_SERVICE_TOKEN", OPERATOR_TOKEN)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def insert_legacy_user(db_session: Session, email: str = LEGACY_EMAIL) -> int:
    """Строка в обход валидатора модели: так адрес попал в базу без нормализации."""
    db_session.execute(
        sa.insert(User).values(
            email=email,
            full_name="Наследие Прошлое",
            password_hash=hash_password(TEST_PASSWORD),
            is_active=True,
        )
    )
    db_session.commit()
    user_id = db_session.scalar(select(User.id).where(User.email == email))
    assert user_id is not None
    return int(user_id)


def stored_emails(db_session: Session) -> list[str]:
    """Адреса ровно в том виде, в каком они лежат в базе, без валидаторов ORM."""
    values: list[object] = list(db_session.scalars(sa.select(User.__table__.c.email)))
    return [str(value) for value in values]


def test_login_finds_a_legacy_address_in_another_case(
    client: TestClient, db_session: Session
) -> None:
    """Строка `Legacy@Example.COM` входит по `legacy@example.com`.

    До правки вход сравнивал адрес точно: нормализованный ввод не совпадал с
    хранимым значением, и учётная запись была недоступна.
    """
    insert_legacy_user(db_session)

    response = login(client, NORMALIZED_EMAIL)

    assert response.status_code == 200, response.text
    # `EmailStr` в ответе нормализует только домен: локальная часть остаётся
    # такой, какая лежит в старой строке до миграции.
    assert response.json()["email"].lower() == NORMALIZED_EMAIL


def test_login_finds_a_legacy_address_with_surrounding_spaces(
    client: TestClient, db_session: Session
) -> None:
    """Строка `" Legacy@Example.COM "` входит по `legacy@example.com`.

    `email_condition` нормализует хранимое значение так же, как ввод: без
    `trim` историческая строка с пробелами осталась бы недоступна для входа.
    """
    insert_legacy_user(db_session, " Legacy@Example.COM ")

    response = login(client, NORMALIZED_EMAIL)

    assert response.status_code == 200, response.text


def test_register_conflicts_with_a_legacy_address_in_another_case(
    client: TestClient, db_session: Session
) -> None:
    """Регистрация логического дубля даёт `409`, второй строки нет."""
    insert_legacy_user(db_session)

    response = client.post(REGISTER_PATH, json={"email": NORMALIZED_EMAIL, **REGISTER_PAYLOAD})

    assert response.status_code == 409
    assert stored_emails(db_session) == [LEGACY_EMAIL]


def test_patch_conflicts_with_a_legacy_address_in_another_case(
    client: TestClient, db_session: Session, operator_token: None
) -> None:
    """Правка email из кабинета оператора видит занятый адрес в другом регистре."""
    target = create_user(db_session, email="target@example.com", full_name="Старое ФИО")
    insert_legacy_user(db_session)

    response = client.patch(
        f"/api/platform/users/{target.id}",
        headers={"X-Operator-Token": OPERATOR_TOKEN},
        json={"full_name": "Новое ФИО", "email": NORMALIZED_EMAIL},
    )

    assert response.status_code == 409
    assert response.json() == {"detail": PLATFORM_EMAIL_TAKEN_DETAIL}
    assert sorted(stored_emails(db_session)) == sorted(["target@example.com", LEGACY_EMAIL])


def test_invitation_conflicts_with_a_legacy_address_in_another_case(
    client: TestClient, db_session: Session
) -> None:
    """Приглашение на занятый в другом регистре адрес — `409` и ни одной новой строки."""
    insert_legacy_user(db_session)
    owner = create_user(db_session, email="owner@example.com")
    organizations_for(db_session, owner, name="ООО Ромашка")
    assert login(client, owner.email).status_code == 200

    roles = client.get("/api/organization/roles").json()["roles"]
    role_id = next(item["id"] for item in roles if item["name"] == "Менеджер")
    response = client.post(
        INVITATIONS_PATH,
        json={"email": NORMALIZED_EMAIL, "full_name": "Петров Пётр", "role_id": role_id},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == INVITATION_EMAIL_TAKEN_DETAIL
    assert stored_emails(db_session) == [LEGACY_EMAIL, "owner@example.com"]


def test_recovery_finds_a_legacy_address_in_another_case(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Восстановление пароля находит строку прошлого вида: письмо и токен есть."""
    sent: list[str] = []
    monkeypatch.setattr(
        recovery_api,
        "send_password_recovery_email_task",
        lambda *, to, full_name, token: sent.append(to),
    )
    legacy_id = insert_legacy_user(db_session)

    response = client.post(RECOVERY_PATH, json={"email": NORMALIZED_EMAIL})

    assert response.status_code == 200
    # Задача получает адрес найденной строки: до миграции он хранится как есть.
    assert sent == [LEGACY_EMAIL]
    assert (
        db_session.scalar(select(ActivationToken.id).where(ActivationToken.user_id == legacy_id))
        is not None
    )


def test_model_writes_the_address_in_lower_case() -> None:
    """Запись через модель нормализует адрес: пробелы по краям и регистр."""
    user = User(email="  Mixed@Case.COM ", full_name="Иванов Иван", password_hash="x")

    assert user.email == "mixed@case.com"


def test_unique_index_rejects_a_case_variant_of_a_stored_address(db_session: Session) -> None:
    """Функциональный индекс модели не даёт завести логический дубль мимо ORM."""
    create_user(db_session, email=NORMALIZED_EMAIL)

    # Ни регистровый, ни пробельный вариант не проходят: индекс считает
    # `lower(trim(email))`, как и `normalize_email`.
    for duplicate in (LEGACY_EMAIL, " legacy@example.com "):
        with pytest.raises(IntegrityError):
            db_session.execute(
                sa.insert(User).values(
                    email=duplicate,
                    full_name="Дубль Адреса",
                    password_hash="x",
                    is_active=True,
                )
            )
            db_session.commit()
        db_session.rollback()
