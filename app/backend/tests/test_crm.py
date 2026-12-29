"""CRM-карточки: оба вида, изоляция организаций, право раздела и тексты 422."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.audit import AuditEvent
from app.models.crm import CrmCard
from app.models.organization import OrganizationMember
from tests.conftest import login, sign_in

API = "/api/crm/cards"
PLATFORM = "/api/platform/access-rights"
HEADERS = {"X-Operator-Token": "crm-unit-test-token"}
FORBIDDEN_DETAIL = "Доступ к разделу «CRM» отключён для вашей должности"
INDIVIDUAL_FORBIDDEN_DETAIL = "Доступ к карточкам физических лиц отключён для вашей должности"
LEGAL_FORBIDDEN_DETAIL = "Доступ к карточкам юридических лиц отключён для вашей должности"
NOT_FOUND_DETAIL = "Карточка не найдена"


@pytest.fixture(autouse=True)
def operator_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("OPERATOR_SERVICE_TOKEN", HEADERS["X-Operator-Token"])
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def set_role(db_session: Session, user_id: int, role: str) -> None:
    member = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == user_id)
    )
    assert member is not None
    member.role = role
    db_session.commit()


def create_valid_card(client: TestClient, kind: str) -> dict[str, object]:
    if kind == "individual":
        payload: dict[str, object] = {
            "kind": "individual",
            "name": "Иванов Иван",
            "phone": "+7 (921) 555-18-42",
            "email": "ivanov@example.com",
            "inn": None,
        }
    else:
        payload = {
            "kind": "legal_entity",
            "name": "ООО «Ромашка»",
            "phone": "+7 (495) 123-45-67",
            "email": "office@example.com",
            "inn": "7707083893",
        }
    response = client.post(API, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_creates_both_kinds_and_returns_them_without_client_owned_fields(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None

    individual = client.post(
        API,
        json={
            "kind": "individual",
            "name": "  Иванов   Иван ",
            "phone": "+7 (921) 555-18-42",
            "email": "ivanov@example.com",
            "inn": None,
        },
    )
    assert individual.status_code == 201, individual.text
    body = individual.json()
    assert body["kind"] == "individual"
    assert body["name"] == "Иванов Иван"
    assert body["phone"] == "+7 (921) 555-18-42"
    assert body["email"] == "ivanov@example.com"
    assert body["inn"] is None
    assert body["is_archived"] is False
    assert isinstance(body["created_at"], str)

    legal = client.post(
        API,
        json={
            "kind": "legal_entity",
            "name": "ООО «Ромашка»",
            "phone": None,
            "email": "office@example.com",
            "inn": "7707083893",
        },
    )
    assert legal.status_code == 201, legal.text
    assert legal.json()["kind"] == "legal_entity"
    assert legal.json()["inn"] == "7707083893"
    assert legal.json()["is_archived"] is False

    card = db_session.get(CrmCard, body["id"])
    assert card is not None
    assert card.organization_id == user.active_organization_id
    assert card.created_by_id == user.id

    listed = client.get(API)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [legal.json()["id"], body["id"]]

    read = client.get(f"{API}/{body['id']}")
    assert read.status_code == 200, read.text
    assert read.json() == body


def test_list_is_ordered_by_created_at_then_id_desc(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    now = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    older = CrmCard(
        organization_id=user.active_organization_id,
        created_by_id=user.id,
        kind="individual",
        name="Старая",
        phone="+79990000001",
        created_at=now - timedelta(days=1),
    )
    first_new = CrmCard(
        organization_id=user.active_organization_id,
        created_by_id=user.id,
        kind="individual",
        name="Новая первая",
        phone="+79990000002",
        created_at=now,
    )
    second_new = CrmCard(
        organization_id=user.active_organization_id,
        created_by_id=user.id,
        kind="legal_entity",
        name="Новая вторая",
        inn="7707083893",
        created_at=now,
    )
    db_session.add_all([older, first_new, second_new])
    db_session.commit()
    db_session.refresh(older)
    db_session.refresh(first_new)
    db_session.refresh(second_new)

    response = client.get(API)

    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()] == [
        second_new.id,
        first_new.id,
        older.id,
    ]


@pytest.mark.parametrize(
    "payload,detail",
    [
        (
            {"kind": "individual", "name": "   ", "phone": "+79990000000"},
            "Укажите ФИО или наименование",
        ),
        (
            {"kind": "individual", "phone": "+79990000000"},
            "Укажите ФИО или наименование",
        ),
        (
            {"kind": "individual", "name": "Иван"},
            "Укажите телефон для физического лица",
        ),
        (
            {"kind": "individual", "name": "Иван", "phone": "  "},
            "Укажите телефон для физического лица",
        ),
        (
            {
                "kind": "individual",
                "name": "Иван",
                "phone": "+79990000000",
                "inn": "7707083893",
            },
            "ИНН указывается только для юридического лица",
        ),
        (
            {"kind": "individual", "name": "Иван", "phone": "123"},
            "Укажите номер телефона из 10–15 цифр",
        ),
        (
            {"kind": "legal_entity", "name": "ООО «Ромашка»"},
            "Укажите ИНН для юридического лица",
        ),
        (
            {"kind": "legal_entity", "name": "ООО «Ромашка»", "inn": "   "},
            "Укажите ИНН для юридического лица",
        ),
        (
            {"kind": "legal_entity", "name": "ООО «Ромашка»", "inn": "12345"},
            "ИНН должен состоять из 10 или 12 цифр",
        ),
        (
            {
                "kind": "legal_entity",
                "name": "ООО «Ромашка»",
                # Арабо-индийские цифры: `\d` их пропускает, ИНН — только ASCII.
                "inn": "٧٧٠٧٠٨٣٨٩٣",
            },
            "ИНН должен состоять из 10 или 12 цифр",
        ),
        (
            {
                "kind": "legal_entity",
                "name": "ООО «Ромашка»",
                "inn": "1234567890123",
            },
            "ИНН должен состоять из 10 или 12 цифр",
        ),
        (
            {
                "kind": "legal_entity",
                "name": "ООО «Ромашка»",
                "inn": "7707083893",
                "phone": "123",
            },
            "Укажите номер телефона из 10–15 цифр",
        ),
        (
            {
                "kind": "individual",
                "name": "Иван",
                "phone": "+79990000000",
                "email": "not-an-email",
            },
            "Укажите корректный email",
        ),
        (
            {
                "kind": "legal_entity",
                "name": "ООО «Ромашка»",
                "inn": "7707083893",
                "email": "bad@example",
            },
            "Укажите корректный email",
        ),
    ],
)
def test_validation_returns_exact_detail_text(
    client: TestClient, db_session: Session, payload: dict[str, object], detail: str
) -> None:
    sign_in(client, db_session)

    response = client.post(API, json=payload)

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": detail}


@pytest.mark.parametrize(
    "extra",
    [
        {"user_id": 1},
        {"organization_id": 1},
        {"unexpected": "поле"},
    ],
)
def test_extra_fields_are_rejected(
    client: TestClient, db_session: Session, extra: dict[str, object]
) -> None:
    sign_in(client, db_session)

    response = client.post(
        API,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000", **extra},
    )

    assert response.status_code == 422, response.text


def test_cards_of_another_organization_are_not_visible(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    created = client.post(
        API,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert created.status_code == 201, created.text
    card_id = created.json()["id"]

    sign_in(client, db_session, email="other@example.com")

    assert client.get(API).json() == []
    foreign = client.get(f"{API}/{card_id}")
    assert foreign.status_code == 404, foreign.text
    assert foreign.json() == {"detail": NOT_FOUND_DETAIL}

    missing = client.get(f"{API}/99999")
    assert missing.status_code == 404, missing.text
    assert missing.json() == {"detail": NOT_FOUND_DETAIL}


def test_disabled_crm_returns_403_exact_detail_and_me_reflects_the_flags(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    set_role(db_session, user.id, "manager")
    existing = client.post(
        API,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert existing.status_code == 201, existing.text
    card_id = existing.json()["id"]

    permissions = client.get("/api/me").json()["permissions"]
    assert permissions["crm_individual_enabled"] is True
    assert permissions["crm_legal_entity_enabled"] is True
    assert "crm_enabled" not in permissions
    patched = client.patch(
        f"{PLATFORM}/manager",
        headers=HEADERS,
        json={"crm_individual_enabled": False, "crm_legal_entity_enabled": False},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["crm_individual_enabled"] is False
    assert patched.json()["crm_legal_entity_enabled"] is False
    permissions = client.get("/api/me").json()["permissions"]
    assert permissions["crm_individual_enabled"] is False
    assert permissions["crm_legal_entity_enabled"] is False

    listed = client.get(API)
    assert listed.status_code == 403, listed.text
    assert listed.json() == {"detail": FORBIDDEN_DETAIL}

    created = client.post(
        API,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert created.status_code == 403, created.text
    assert created.json() == {"detail": FORBIDDEN_DETAIL}

    read = client.get(f"{API}/{card_id}")
    assert read.status_code == 403, read.text
    assert read.json() == {"detail": FORBIDDEN_DETAIL}

    updated = client.patch(f"{API}/{card_id}", json={"is_archived": True})
    assert updated.status_code == 403, updated.text
    assert updated.json() == {"detail": FORBIDDEN_DETAIL}

    enabled = client.patch(
        f"{PLATFORM}/manager",
        headers=HEADERS,
        json={"crm_individual_enabled": True, "crm_legal_entity_enabled": True},
    )
    assert enabled.status_code == 200, enabled.text
    assert client.get(API).status_code == 200


def test_owner_always_keeps_crm_access(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    for role in ("manager", "admin", "commandant"):
        patched = client.patch(
            f"{PLATFORM}/{role}",
            headers=HEADERS,
            json={"crm_individual_enabled": False, "crm_legal_entity_enabled": False},
        )
        assert patched.status_code == 200, patched.text

    permissions = client.get("/api/me").json()["permissions"]
    assert permissions["crm_individual_enabled"] is True
    assert permissions["crm_legal_entity_enabled"] is True
    assert client.get(API).status_code == 200
    created = client.post(
        API,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert created.status_code == 201, created.text


def test_access_rights_list_exposes_crm_kind_rights(client: TestClient) -> None:
    response = client.get(PLATFORM, headers=HEADERS)

    assert response.status_code == 200, response.text
    items = response.json()
    assert [item["role"] for item in items] == ["manager", "admin", "commandant"]
    assert all(item["crm_individual_enabled"] is True for item in items)
    assert all(item["crm_legal_entity_enabled"] is True for item in items)
    assert all("crm_enabled" not in item for item in items)


def test_me_exposes_both_crm_kind_rights_and_old_flag_is_rejected(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)

    permissions = client.get("/api/me").json()["permissions"]
    assert set(permissions) >= {"crm_individual_enabled", "crm_legal_entity_enabled"}
    assert "crm_enabled" not in permissions

    rejected = client.patch(f"{PLATFORM}/manager", headers=HEADERS, json={"crm_enabled": False})
    assert rejected.status_code == 422, rejected.text

    stored = client.get(PLATFORM, headers=HEADERS).json()[0]
    assert stored["crm_individual_enabled"] is True
    assert stored["crm_legal_entity_enabled"] is True


def test_crm_kind_rights_are_toggled_separately(client: TestClient, db_session: Session) -> None:
    user = sign_in(client, db_session)
    set_role(db_session, user.id, "manager")

    patched = client.patch(
        f"{PLATFORM}/manager", headers=HEADERS, json={"crm_individual_enabled": False}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["crm_individual_enabled"] is False
    assert patched.json()["crm_legal_entity_enabled"] is True
    permissions = client.get("/api/me").json()["permissions"]
    assert permissions["crm_individual_enabled"] is False
    assert permissions["crm_legal_entity_enabled"] is True

    patched = client.patch(
        f"{PLATFORM}/manager", headers=HEADERS, json={"crm_legal_entity_enabled": False}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["crm_individual_enabled"] is False
    assert patched.json()["crm_legal_entity_enabled"] is False


def test_member_uses_manager_crm_kind_rights_and_missing_row_allows_both(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    set_role(db_session, user.id, "member")

    # Отсутствующая строка прав — оба права включены.
    permissions = client.get("/api/me").json()["permissions"]
    assert permissions["crm_individual_enabled"] is True
    assert permissions["crm_legal_entity_enabled"] is True

    patched = client.patch(
        f"{PLATFORM}/manager",
        headers=HEADERS,
        json={"crm_individual_enabled": False, "crm_legal_entity_enabled": False},
    )
    assert patched.status_code == 200, patched.text
    permissions = client.get("/api/me").json()["permissions"]
    assert permissions["crm_individual_enabled"] is False
    assert permissions["crm_legal_entity_enabled"] is False


def test_unknown_role_denies_both_crm_kind_rights(db_session: Session) -> None:
    from app.role_permissions import permissions_for

    permissions = permissions_for(db_session, "unknown")
    assert permissions.crm_individual_enabled is False
    assert permissions.crm_legal_entity_enabled is False


def _set_crm_rights(client: TestClient, **rights: bool) -> None:
    patched = client.patch(f"{PLATFORM}/manager", headers=HEADERS, json=rights)
    assert patched.status_code == 200, patched.text


def _other_organization_cards(client: TestClient, db_session: Session) -> dict[str, int]:
    """Карточки чужой организации для проверки 404 при выключенном праве вида."""
    sign_in(client, db_session, email="other@example.com")
    individual = create_valid_card(client, "individual")
    legal = create_valid_card(client, "legal_entity")
    assert login(client, "worker@example.com").status_code == 200
    return {"individual": individual["id"], "legal_entity": legal["id"]}


def test_only_individual_right_filters_list_and_guards_legal_entity(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    set_role(db_session, user.id, "manager")
    individual = create_valid_card(client, "individual")
    legal = create_valid_card(client, "legal_entity")
    archived_individual = create_valid_card(client, "individual")
    assert (
        client.patch(f"{API}/{archived_individual['id']}", json={"is_archived": True}).status_code
        == 200
    )
    assert client.patch(f"{API}/{legal['id']}", json={"is_archived": True}).status_code == 200
    foreign = _other_organization_cards(client, db_session)
    _set_crm_rights(client, crm_individual_enabled=True, crm_legal_entity_enabled=False)

    listed = client.get(API)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [
        individual["id"],
        archived_individual["id"],
    ]
    assert [item["kind"] for item in listed.json()] == ["individual", "individual"]

    # Запрет вида срабатывает до validation: тело заведомо невалидно, но ответ 403.
    created_legal = client.post(
        API,
        json={"kind": "legal_entity", "name": "", "inn": "123"},
    )
    assert created_legal.status_code == 403, created_legal.text
    assert created_legal.json() == {"detail": LEGAL_FORBIDDEN_DETAIL}

    read_legal = client.get(f"{API}/{legal['id']}")
    assert read_legal.status_code == 403, read_legal.text
    assert read_legal.json() == {"detail": LEGAL_FORBIDDEN_DETAIL}

    patch_legal = client.patch(f"{API}/{legal['id']}", json={"name": "Новое имя"})
    assert patch_legal.status_code == 403, patch_legal.text
    assert patch_legal.json() == {"detail": LEGAL_FORBIDDEN_DETAIL}

    restore_legal = client.patch(f"{API}/{legal['id']}", json={"is_archived": False})
    assert restore_legal.status_code == 403, restore_legal.text
    assert restore_legal.json() == {"detail": LEGAL_FORBIDDEN_DETAIL}

    # Разрешённый вид работает: чтение, правка, архив и восстановление.
    assert client.get(f"{API}/{individual['id']}").status_code == 200
    patched = client.patch(f"{API}/{individual['id']}", json={"name": "Иванов Пётр"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Иванов Пётр"
    restored = client.patch(f"{API}/{archived_individual['id']}", json={"is_archived": False})
    assert restored.status_code == 200, restored.text
    assert restored.json()["is_archived"] is False
    created = client.post(
        API,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert created.status_code == 201, created.text

    # Чужая и несуществующая карточка — 404, даже если право её вида выключено.
    foreign_legal = client.get(f"{API}/{foreign['legal_entity']}")
    assert foreign_legal.status_code == 404, foreign_legal.text
    assert foreign_legal.json() == {"detail": NOT_FOUND_DETAIL}
    foreign_patch = client.patch(f"{API}/{foreign['legal_entity']}", json={"name": "Чужая"})
    assert foreign_patch.status_code == 404, foreign_patch.text
    assert foreign_patch.json() == {"detail": NOT_FOUND_DETAIL}
    missing = client.get(f"{API}/99999")
    assert missing.status_code == 404, missing.text
    assert missing.json() == {"detail": NOT_FOUND_DETAIL}


def test_only_legal_entity_right_filters_list_and_guards_individual(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    set_role(db_session, user.id, "manager")
    individual = create_valid_card(client, "individual")
    legal = create_valid_card(client, "legal_entity")
    assert client.patch(f"{API}/{individual['id']}", json={"is_archived": True}).status_code == 200
    foreign = _other_organization_cards(client, db_session)
    _set_crm_rights(client, crm_individual_enabled=False, crm_legal_entity_enabled=True)

    listed = client.get(API)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [legal["id"]]
    assert [item["kind"] for item in listed.json()] == ["legal_entity"]

    created_individual = client.post(
        API,
        json={"kind": "individual", "name": "", "phone": "123"},
    )
    assert created_individual.status_code == 403, created_individual.text
    assert created_individual.json() == {"detail": INDIVIDUAL_FORBIDDEN_DETAIL}

    read_individual = client.get(f"{API}/{individual['id']}")
    assert read_individual.status_code == 403, read_individual.text
    assert read_individual.json() == {"detail": INDIVIDUAL_FORBIDDEN_DETAIL}

    patch_individual = client.patch(f"{API}/{individual['id']}", json={"name": "Новое имя"})
    assert patch_individual.status_code == 403, patch_individual.text
    assert patch_individual.json() == {"detail": INDIVIDUAL_FORBIDDEN_DETAIL}

    restore_individual = client.patch(f"{API}/{individual['id']}", json={"is_archived": False})
    assert restore_individual.status_code == 403, restore_individual.text
    assert restore_individual.json() == {"detail": INDIVIDUAL_FORBIDDEN_DETAIL}

    assert client.get(f"{API}/{legal['id']}").status_code == 200
    patched = client.patch(f"{API}/{legal['id']}", json={"name": "ООО «Ромашка Плюс»"})
    assert patched.status_code == 200, patched.text
    created = client.post(
        API,
        json={
            "kind": "legal_entity",
            "name": "ООО «Новая»",
            "inn": "7707083893",
        },
    )
    assert created.status_code == 201, created.text

    foreign_individual = client.get(f"{API}/{foreign['individual']}")
    assert foreign_individual.status_code == 404, foreign_individual.text
    assert foreign_individual.json() == {"detail": NOT_FOUND_DETAIL}


def test_both_crm_kind_rights_show_and_create_both_kinds(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    set_role(db_session, user.id, "manager")
    _set_crm_rights(client, crm_individual_enabled=True, crm_legal_entity_enabled=True)
    individual = create_valid_card(client, "individual")
    legal = create_valid_card(client, "legal_entity")

    listed = client.get(API)
    assert listed.status_code == 200, listed.text
    assert {item["id"] for item in listed.json()} == {individual["id"], legal["id"]}
    assert {item["kind"] for item in listed.json()} == {"individual", "legal_entity"}
    assert client.get(f"{API}/{individual['id']}").status_code == 200
    assert client.get(f"{API}/{legal['id']}").status_code == 200


def test_audit_masks_crm_name_phone_and_email(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    created = client.post(
        API,
        json={
            "kind": "individual",
            "name": "Иванов Иван",
            "phone": "+7 (921) 555-18-42",
            "email": "ivanov@example.com",
        },
    )
    assert created.status_code == 201, created.text

    db_session.expire_all()
    event = db_session.scalars(
        select(AuditEvent).where(AuditEvent.path == API).order_by(AuditEvent.id.desc()).limit(1)
    ).first()
    assert event is not None

    body = event.request_body
    assert isinstance(body, dict)
    assert body["name"]["_masked"] == "И*** И***"
    assert body["phone"]["_masked"] == "+7***42"
    assert body["email"]["_masked"] == "i***@example.com"
    assert "Иванов Иван" not in str(body)
    assert "ivanov@example.com" not in str(body)

    records = [r for r in (event.changes or []) if r.get("entity") == "crm_cards"]
    name_record = next(r for r in records if r["field"] == "name")
    assert name_record["new"]["_masked"] == "И*** И***"
    assert "Иванов Иван" not in str(event.changes)


def test_patch_updates_fields_of_both_kinds_and_keeps_unspecified(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    individual = create_valid_card(client, "individual")

    patched = client.patch(
        f"{API}/{individual['id']}",
        json={"name": "  Иванов   Пётр "},
    )
    assert patched.status_code == 200, patched.text
    data = patched.json()
    assert data["kind"] == "individual"
    assert data["name"] == "Иванов Пётр"
    assert data["phone"] == individual["phone"]
    assert data["email"] == individual["email"]
    assert data["inn"] is None
    assert data["is_archived"] is False
    assert data["created_at"] == individual["created_at"]
    assert client.get(f"{API}/{individual['id']}").json() == data

    cleared = client.patch(f"{API}/{individual['id']}", json={"email": "   "})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["email"] is None
    assert cleared.json()["name"] == "Иванов Пётр"
    assert cleared.json()["phone"] == individual["phone"]

    legal = create_valid_card(client, "legal_entity")
    renamed = client.patch(
        f"{API}/{legal['id']}",
        json={"name": "ООО «Ромашка Плюс»"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "ООО «Ромашка Плюс»"
    assert renamed.json()["inn"] == legal["inn"]
    assert renamed.json()["phone"] == legal["phone"]
    assert renamed.json()["email"] == legal["email"]

    updated = client.patch(
        f"{API}/{legal['id']}",
        json={
            "phone": "  +7 (495) 999-00-11  ",
            "email": "",
            "inn": "123456789012",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "ООО «Ромашка Плюс»"
    assert updated.json()["phone"] == "+7 (495) 999-00-11"
    assert updated.json()["email"] is None
    assert updated.json()["inn"] == "123456789012"

    no_phone = client.patch(f"{API}/{legal['id']}", json={"phone": None})
    assert no_phone.status_code == 200, no_phone.text
    assert no_phone.json()["phone"] is None


def test_patch_empty_body_returns_card_unchanged(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    card = create_valid_card(client, "legal_entity")

    response = client.patch(f"{API}/{card['id']}", json={})

    assert response.status_code == 200, response.text
    assert response.json() == card


@pytest.mark.parametrize(
    "kind,payload,detail",
    [
        ("individual", {"name": "   "}, "Укажите ФИО или наименование"),
        ("individual", {"name": None}, "Укажите ФИО или наименование"),
        (
            "individual",
            {"name": "x" * 256},
            "ФИО или наименование не длиннее 255 символов",
        ),
        ("individual", {"phone": ""}, "Укажите телефон для физического лица"),
        ("individual", {"phone": None}, "Укажите телефон для физического лица"),
        ("individual", {"phone": "123"}, "Укажите номер телефона из 10–15 цифр"),
        ("legal_entity", {"inn": ""}, "Укажите ИНН для юридического лица"),
        ("legal_entity", {"inn": None}, "Укажите ИНН для юридического лица"),
        ("legal_entity", {"inn": "12345"}, "ИНН должен состоять из 10 или 12 цифр"),
        ("legal_entity", {"inn": "1234567890123"}, "ИНН должен состоять из 10 или 12 цифр"),
        (
            "individual",
            {"inn": "7707083893"},
            "ИНН указывается только для юридического лица",
        ),
        ("individual", {"email": "bad"}, "Укажите корректный email"),
        ("legal_entity", {"email": "bad@example"}, "Укажите корректный email"),
        ("individual", {"is_archived": None}, "Укажите статус архива"),
        ("legal_entity", {"is_archived": None}, "Укажите статус архива"),
    ],
)
def test_patch_validation_returns_exact_detail_text(
    client: TestClient,
    db_session: Session,
    kind: str,
    payload: dict[str, object],
    detail: str,
) -> None:
    sign_in(client, db_session)
    card = create_valid_card(client, kind)

    response = client.patch(f"{API}/{card['id']}", json=payload)

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": detail}
    assert client.get(f"{API}/{card['id']}").json() == card


def test_patch_validation_error_does_not_change_any_field(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    card = create_valid_card(client, "individual")

    response = client.patch(
        f"{API}/{card['id']}",
        json={"name": "Новое имя", "phone": "123"},
    )

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "Укажите номер телефона из 10–15 цифр"}
    assert client.get(f"{API}/{card['id']}").json() == card


@pytest.mark.parametrize(
    "extra",
    [
        {"kind": "legal_entity"},
        {"kind": "individual"},
        {"id": 2},
        {"organization_id": 1},
        {"created_by_id": 1},
        {"unexpected": "поле"},
        {"is_archived": "true"},
        {"is_archived": 1},
    ],
)
def test_patch_rejects_kind_and_extra_fields(
    client: TestClient, db_session: Session, extra: dict[str, object]
) -> None:
    sign_in(client, db_session)
    card = create_valid_card(client, "individual")

    response = client.patch(
        f"{API}/{card['id']}",
        json={"name": "Новое имя", **extra},
    )

    assert response.status_code == 422, response.text
    assert client.get(f"{API}/{card['id']}").json() == card


def test_patch_foreign_and_missing_cards_return_404(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    card = create_valid_card(client, "individual")

    sign_in(client, db_session, email="other@example.com")

    foreign = client.patch(f"{API}/{card['id']}", json={"is_archived": True})
    assert foreign.status_code == 404, foreign.text
    assert foreign.json() == {"detail": NOT_FOUND_DETAIL}

    missing = client.patch(f"{API}/99999", json={"name": "Иван"})
    assert missing.status_code == 404, missing.text
    assert missing.json() == {"detail": NOT_FOUND_DETAIL}


def test_patch_archives_and_restores_card_and_archive_stays_readable(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    card = create_valid_card(client, "individual")

    archived = client.patch(f"{API}/{card['id']}", json={"is_archived": True})
    assert archived.status_code == 200, archived.text
    assert archived.json() == {**card, "is_archived": True}
    read = client.get(f"{API}/{card['id']}")
    assert read.status_code == 200, read.text
    assert read.json() == archived.json()

    restored = client.patch(f"{API}/{card['id']}", json={"is_archived": False})
    assert restored.status_code == 200, restored.text
    assert restored.json() == card
    assert client.get(f"{API}/{card['id']}").json() == card


def test_list_orders_active_first_then_archived_newest_first(
    client: TestClient, db_session: Session
) -> None:
    user = sign_in(client, db_session)
    assert user.active_organization_id is not None
    now = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    rows = [
        CrmCard(
            organization_id=user.active_organization_id,
            created_by_id=user.id,
            kind="individual",
            name="Активная старая",
            phone="+79990000001",
            is_archived=False,
            created_at=now - timedelta(days=2),
        ),
        CrmCard(
            organization_id=user.active_organization_id,
            created_by_id=user.id,
            kind="individual",
            name="Активная новая первая",
            phone="+79990000002",
            is_archived=False,
            created_at=now,
        ),
        CrmCard(
            organization_id=user.active_organization_id,
            created_by_id=user.id,
            kind="legal_entity",
            name="Активная новая вторая",
            inn="7707083893",
            is_archived=False,
            created_at=now,
        ),
        CrmCard(
            organization_id=user.active_organization_id,
            created_by_id=user.id,
            kind="individual",
            name="Архивная старая",
            phone="+79990000003",
            is_archived=True,
            created_at=now - timedelta(days=2),
        ),
        CrmCard(
            organization_id=user.active_organization_id,
            created_by_id=user.id,
            kind="individual",
            name="Архивная новая первая",
            phone="+79990000004",
            is_archived=True,
            created_at=now,
        ),
        CrmCard(
            organization_id=user.active_organization_id,
            created_by_id=user.id,
            kind="legal_entity",
            name="Архивная новая вторая",
            inn="7707083894",
            is_archived=True,
            created_at=now,
        ),
    ]
    db_session.add_all(rows)
    db_session.commit()
    for row in rows:
        db_session.refresh(row)

    response = client.get(API)

    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()] == [
        rows[2].id,
        rows[1].id,
        rows[0].id,
        rows[5].id,
        rows[4].id,
        rows[3].id,
    ]
    assert [item["is_archived"] for item in response.json()] == [
        False,
        False,
        False,
        True,
        True,
        True,
    ]


def test_audit_masks_crm_patch_body_and_changes(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    card = create_valid_card(client, "individual")

    updated = client.patch(
        f"{API}/{card['id']}",
        json={
            "name": "Петров Пётр",
            "phone": "+7 (921) 555-00-11",
            "email": "petrov@example.com",
            "is_archived": True,
        },
    )
    assert updated.status_code == 200, updated.text

    db_session.expire_all()
    event = db_session.scalars(
        select(AuditEvent)
        .where(AuditEvent.method == "PATCH", AuditEvent.path.like(f"{API}%"))
        .order_by(AuditEvent.id.desc())
        .limit(1)
    ).first()
    assert event is not None

    body = event.request_body
    assert isinstance(body, dict)
    assert body["name"]["_masked"] == "П*** П***"
    assert body["phone"]["_masked"] == "+7***11"
    assert body["email"]["_masked"] == "p***@example.com"
    assert "Петров Пётр" not in str(body)
    assert "+7 (921) 555-00-11" not in str(body)
    assert "petrov@example.com" not in str(body)

    records = [r for r in (event.changes or []) if r.get("entity") == "crm_cards"]
    for field, masked in (
        ("name", "П*** П***"),
        ("phone", "+7***11"),
        ("email", "p***@example.com"),
    ):
        record = next(r for r in records if r["field"] == field)
        assert record["new"]["_masked"] == masked
    assert "Петров Пётр" not in str(event.changes)
    assert "+7 (921) 555-00-11" not in str(event.changes)
    assert "petrov@example.com" not in str(event.changes)
