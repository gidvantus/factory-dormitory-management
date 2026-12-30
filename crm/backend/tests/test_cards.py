"""CRM-карточки: оба вида, изоляция организаций, права видов и тексты 422."""

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.crm import CrmCard, CrmEvent
from tests.conftest import make_headers

API = "/api/crm/cards"
FORBIDDEN_DETAIL = "Доступ к разделу «CRM» отключён для вашей должности"
INDIVIDUAL_FORBIDDEN_DETAIL = "Доступ к карточкам физических лиц отключён для вашей должности"
LEGAL_FORBIDDEN_DETAIL = "Доступ к карточкам юридических лиц отключён для вашей должности"
NOT_FOUND_DETAIL = "Карточка не найдена"
PHONE_CONFLICT = {"detail": "Карточка с этим телефоном уже существует"}

BOTH_PERMS = {"crm_individual_enabled": True, "crm_legal_entity_enabled": True}
INDIVIDUAL_ONLY = {"crm_individual_enabled": True, "crm_legal_entity_enabled": False}
LEGAL_ONLY = {"crm_individual_enabled": False, "crm_legal_entity_enabled": True}
NONE_PERMS = {"crm_individual_enabled": False, "crm_legal_entity_enabled": False}

USER_ID = 17
ORG_ID = 101


def headers(**kwargs: object) -> dict[str, str]:
    values: dict[str, Any] = {"user_id": USER_ID, "organization_id": ORG_ID, "role": "manager"}
    values.update(kwargs)
    return make_headers(**values)


def create_valid_card(
    client: TestClient, kind: str, context: dict[str, str] | None = None
) -> dict[str, object]:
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
    response = client.post(API, json=payload, headers=context or headers())
    assert response.status_code == 201, response.text
    return response.json()


def test_creates_both_kinds_and_returns_them_without_client_owned_fields(
    client: TestClient, db_session: Session
) -> None:
    ctx = headers()

    individual = client.post(
        API,
        headers=ctx,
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
    assert "phone_normalized" not in body
    assert body["email"] == "ivanov@example.com"
    assert body["inn"] is None
    assert body["is_archived"] is False
    assert isinstance(body["created_at"], str)

    legal = client.post(
        API,
        headers=ctx,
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
    assert card.organization_id == ORG_ID
    assert card.created_by_id == USER_ID
    assert card.phone == body["phone"]
    assert card.phone_normalized == "79215551842"

    listed = client.get(API, headers=ctx)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [legal.json()["id"], body["id"]]

    read = client.get(f"{API}/{body['id']}", headers=ctx)
    assert read.status_code == 200, read.text
    assert read.json() == body


@pytest.mark.parametrize("phone", ["8 921 555 18 42", "9215551842", "+7(921)555-18-42"])
def test_duplicate_individual_phone_is_rejected(client: TestClient, phone: str) -> None:
    original = create_valid_card(client, "individual")
    response = client.post(
        API,
        headers=headers(user_id=99),
        json={"kind": "individual", "name": "Дубль", "phone": phone},
    )
    assert response.status_code == 409
    assert response.json() == PHONE_CONFLICT
    assert client.get(API, headers=headers()).json() == [original]


def test_phone_is_reserved_by_archived_individual_only_in_their_organization(
    client: TestClient,
) -> None:
    original = create_valid_card(client, "individual")
    archived = client.patch(
        f"{API}/{original['id']}", headers=headers(), json={"is_archived": True}
    )
    assert archived.status_code == 200
    payload = {"kind": "individual", "name": "Иван", "phone": "89215551842"}
    duplicate = client.post(API, headers=headers(), json=payload)
    assert duplicate.status_code == 409
    assert duplicate.json() == PHONE_CONFLICT
    assert client.get(API, headers=headers()).json() == [archived.json()]

    other = client.post(API, headers=headers(organization_id=ORG_ID + 1), json=payload)
    assert other.status_code == 201
    assert other.json()["phone"] == payload["phone"]


def test_legal_entities_do_not_reserve_or_conflict_with_phones(
    client: TestClient, db_session: Session
) -> None:
    legal = create_valid_card(client, "legal_entity")
    individual = client.post(
        API, headers=headers(), json={"kind": "individual", "name": "Анна", "phone": legal["phone"]}
    )
    assert individual.status_code == 201
    second = create_valid_card(client, "legal_entity")
    updated = client.patch(
        f"{API}/{second['id']}", headers=headers(), json={"phone": "84951234567"}
    )
    assert updated.status_code == 200
    assert updated.json()["phone"] == "84951234567"
    assert db_session.scalars(
        select(CrmCard.phone_normalized).where(CrmCard.kind == "legal_entity")
    ).all() == [None, None]


def test_patch_rejects_another_phone_atomically_but_allows_own(client: TestClient) -> None:
    card = create_valid_card(client, "individual")
    url = f"{API}/{card['id']}"
    ctx = headers()
    occupied = {"kind": "individual", "name": "Пётр", "phone": "9991234567"}
    assert client.post(API, headers=ctx, json=occupied).status_code == 201
    history = client.get(url + "/history", headers=ctx).json()
    response = client.patch(
        url, headers=ctx, json={"name": "Изменение", "phone": "8 (999) 123-45-67"}
    )
    assert response.status_code == 409
    assert response.json() == PHONE_CONFLICT
    assert client.get(url, headers=ctx).json() == card
    assert client.get(url + "/history", headers=ctx).json() == history

    own = client.patch(url, headers=ctx, json={"phone": "921 555-18-42", "name": "Иван"})
    assert own.status_code == 200
    assert own.json() == {**card, "phone": "921 555-18-42", "name": "Иван", "revision": 2}


@pytest.mark.parametrize(
    "phone,normalized",
    [("+1 (212) 555-0101", "12125550101"), ("8 123 456 789 012", "8123456789012")],
)
def test_patch_reserves_new_phone_and_releases_old(
    client: TestClient, db_session: Session, phone: str, normalized: str
) -> None:
    card = create_valid_card(client, "individual")
    updated = client.patch(f"{API}/{card['id']}", headers=headers(), json={"phone": phone})
    assert updated.status_code == 200
    assert updated.json()["phone"] == phone
    assert "phone_normalized" not in updated.json()
    stored = db_session.get(CrmCard, card["id"])
    assert stored and stored.phone_normalized == normalized
    create_valid_card(client, "individual")
    duplicate = client.post(
        API, headers=headers(), json={"kind": "individual", "name": "Дубль", "phone": normalized}
    )
    assert duplicate.status_code == 409
    assert duplicate.json() == PHONE_CONFLICT


def test_unique_index_handles_race_on_create_and_update(
    client: TestClient, db_session: Session
) -> None:
    current = create_valid_card(client, "individual")
    payload = {"kind": "individual", "name": "Пётр", "phone": "9991234567"}
    assert client.post(API, headers=headers(), json=payload).status_code == 201
    cards = client.get(API, headers=headers()).json()
    events = db_session.scalars(select(CrmEvent.id)).all()
    # Оба запроса прошли предварительную проверку до того, как конкурент занял номер.
    with patch("app.api.cards._check_phone_available"):
        created = client.post(API, headers=headers(), json=payload)
        assert created.status_code == 409
        assert created.json() == PHONE_CONFLICT
        updated = client.patch(
            f"{API}/{current['id']}",
            headers=headers(),
            json={"phone": "89991234567", "name": "Анна"},
        )
        assert updated.status_code == 409
        assert updated.json() == PHONE_CONFLICT
    assert client.get(API, headers=headers()).json() == cards
    assert db_session.scalars(select(CrmEvent.id)).all() == events


def test_list_is_ordered_by_created_at_then_id_desc(
    client: TestClient, db_session: Session
) -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    older = CrmCard(
        organization_id=ORG_ID,
        created_by_id=USER_ID,
        kind="individual",
        name="Старая",
        phone="+79990000001",
        created_at=now - timedelta(days=1),
    )
    first_new = CrmCard(
        organization_id=ORG_ID,
        created_by_id=USER_ID,
        kind="individual",
        name="Новая первая",
        phone="+79990000002",
        created_at=now,
    )
    second_new = CrmCard(
        organization_id=ORG_ID,
        created_by_id=USER_ID,
        kind="legal_entity",
        name="Новая вторая",
        inn="7707083893",
        created_at=now,
    )
    db_session.add_all([older, first_new, second_new])
    db_session.commit()
    for row in (older, first_new, second_new):
        db_session.refresh(row)

    response = client.get(API, headers=headers())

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
    client: TestClient, payload: dict[str, object], detail: str
) -> None:
    response = client.post(API, json=payload, headers=headers())

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": detail}


@pytest.mark.parametrize(
    "extra",
    [
        {"user_id": 1},
        {"organization_id": 1},
        {"phone_normalized": None},
        {"unexpected": "поле"},
    ],
)
def test_extra_fields_are_rejected(client: TestClient, extra: dict[str, object]) -> None:
    response = client.post(
        API,
        headers=headers(),
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000", **extra},
    )

    assert response.status_code == 422, response.text


def test_cards_of_another_organization_are_not_visible(client: TestClient) -> None:
    created = client.post(
        API,
        headers=headers(organization_id=ORG_ID),
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert created.status_code == 201, created.text
    card_id = created.json()["id"]

    other = headers(organization_id=ORG_ID + 1, user_id=99)
    assert client.get(API, headers=other).json() == []
    foreign = client.get(f"{API}/{card_id}", headers=other)
    assert foreign.status_code == 404, foreign.text
    assert foreign.json() == {"detail": NOT_FOUND_DETAIL}

    missing = client.get(f"{API}/99999", headers=other)
    assert missing.status_code == 404, missing.text
    assert missing.json() == {"detail": NOT_FOUND_DETAIL}


def test_disabled_section_returns_403_exact_detail_for_every_route(
    client: TestClient,
) -> None:
    card = create_valid_card(client, "individual")
    ctx = headers(permissions=NONE_PERMS)

    listed = client.get(API, headers=ctx)
    assert listed.status_code == 403, listed.text
    assert listed.json() == {"detail": FORBIDDEN_DETAIL}

    created = client.post(
        API,
        headers=ctx,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert created.status_code == 403, created.text
    assert created.json() == {"detail": FORBIDDEN_DETAIL}

    read = client.get(f"{API}/{card['id']}", headers=ctx)
    assert read.status_code == 403, read.text
    assert read.json() == {"detail": FORBIDDEN_DETAIL}

    updated = client.patch(f"{API}/{card['id']}", headers=ctx, json={"is_archived": True})
    assert updated.status_code == 403, updated.text
    assert updated.json() == {"detail": FORBIDDEN_DETAIL}


def test_only_individual_right_filters_list_and_guards_legal_entity(
    client: TestClient,
) -> None:
    ctx = headers(permissions=INDIVIDUAL_ONLY)
    individual = create_valid_card(client, "individual", context=headers(permissions=BOTH_PERMS))
    legal = create_valid_card(client, "legal_entity", context=headers(permissions=BOTH_PERMS))

    listed = client.get(API, headers=ctx)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [individual["id"]]
    assert [item["kind"] for item in listed.json()] == ["individual"]

    created_legal = client.post(
        API,
        headers=ctx,
        json={"kind": "legal_entity", "name": "", "inn": "123"},
    )
    assert created_legal.status_code == 403, created_legal.text
    assert created_legal.json() == {"detail": LEGAL_FORBIDDEN_DETAIL}

    read_legal = client.get(f"{API}/{legal['id']}", headers=ctx)
    assert read_legal.status_code == 403, read_legal.text
    assert read_legal.json() == {"detail": LEGAL_FORBIDDEN_DETAIL}

    patch_legal = client.patch(f"{API}/{legal['id']}", headers=ctx, json={"name": "Имя"})
    assert patch_legal.status_code == 403, patch_legal.text
    assert patch_legal.json() == {"detail": LEGAL_FORBIDDEN_DETAIL}

    archive_legal = client.patch(f"{API}/{legal['id']}", headers=ctx, json={"is_archived": True})
    assert archive_legal.status_code == 403, archive_legal.text
    assert archive_legal.json() == {"detail": LEGAL_FORBIDDEN_DETAIL}

    restore_legal = client.patch(f"{API}/{legal['id']}", headers=ctx, json={"is_archived": False})
    assert restore_legal.status_code == 403, restore_legal.text
    assert restore_legal.json() == {"detail": LEGAL_FORBIDDEN_DETAIL}

    assert client.get(f"{API}/{individual['id']}", headers=ctx).status_code == 200
    patched = client.patch(f"{API}/{individual['id']}", headers=ctx, json={"name": "Иванов Пётр"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Иванов Пётр"
    archived = client.patch(f"{API}/{individual['id']}", headers=ctx, json={"is_archived": True})
    assert archived.status_code == 200, archived.text
    assert archived.json()["is_archived"] is True
    restored = client.patch(f"{API}/{individual['id']}", headers=ctx, json={"is_archived": False})
    assert restored.status_code == 200, restored.text
    assert restored.json()["is_archived"] is False
    created = client.post(
        API,
        headers=ctx,
        json={"kind": "individual", "name": "Иван", "phone": "+79990000000"},
    )
    assert created.status_code == 201, created.text


def test_only_legal_entity_right_filters_list_and_guards_individual(
    client: TestClient,
) -> None:
    ctx = headers(permissions=LEGAL_ONLY)
    individual = create_valid_card(client, "individual", context=headers(permissions=BOTH_PERMS))
    legal = create_valid_card(client, "legal_entity", context=headers(permissions=BOTH_PERMS))
    archived = client.patch(f"{API}/{legal['id']}", headers=ctx, json={"is_archived": True})
    assert archived.status_code == 200, archived.text

    listed = client.get(API, headers=ctx)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [legal["id"]]
    assert [item["kind"] for item in listed.json()] == ["legal_entity"]
    assert listed.json()[0]["is_archived"] is True

    created_individual = client.post(
        API,
        headers=ctx,
        json={"kind": "individual", "name": "", "phone": "123"},
    )
    assert created_individual.status_code == 403, created_individual.text
    assert created_individual.json() == {"detail": INDIVIDUAL_FORBIDDEN_DETAIL}

    read_individual = client.get(f"{API}/{individual['id']}", headers=ctx)
    assert read_individual.status_code == 403, read_individual.text
    assert read_individual.json() == {"detail": INDIVIDUAL_FORBIDDEN_DETAIL}

    patch_individual = client.patch(f"{API}/{individual['id']}", headers=ctx, json={"name": "Имя"})
    assert patch_individual.status_code == 403, patch_individual.text
    assert patch_individual.json() == {"detail": INDIVIDUAL_FORBIDDEN_DETAIL}

    archive_individual = client.patch(
        f"{API}/{individual['id']}", headers=ctx, json={"is_archived": True}
    )
    assert archive_individual.status_code == 403, archive_individual.text
    assert archive_individual.json() == {"detail": INDIVIDUAL_FORBIDDEN_DETAIL}

    restore_individual = client.patch(
        f"{API}/{individual['id']}", headers=ctx, json={"is_archived": False}
    )
    assert restore_individual.status_code == 403, restore_individual.text
    assert restore_individual.json() == {"detail": INDIVIDUAL_FORBIDDEN_DETAIL}

    assert client.get(f"{API}/{legal['id']}", headers=ctx).status_code == 200
    restored = client.patch(f"{API}/{legal['id']}", headers=ctx, json={"is_archived": False})
    assert restored.status_code == 200, restored.text
    assert restored.json()["is_archived"] is False
    created = client.post(
        API,
        headers=ctx,
        json={"kind": "legal_entity", "name": "ООО «Новая»", "inn": "7707083893"},
    )
    assert created.status_code == 201, created.text


def test_both_rights_show_create_and_edit_both_kinds(client: TestClient) -> None:
    ctx = headers(permissions=BOTH_PERMS)
    individual = create_valid_card(client, "individual", context=ctx)
    legal = create_valid_card(client, "legal_entity", context=ctx)

    listed = client.get(API, headers=ctx)
    assert listed.status_code == 200, listed.text
    assert {item["id"] for item in listed.json()} == {individual["id"], legal["id"]}
    assert {item["kind"] for item in listed.json()} == {"individual", "legal_entity"}
    assert client.get(f"{API}/{individual['id']}", headers=ctx).status_code == 200
    assert client.get(f"{API}/{legal['id']}", headers=ctx).status_code == 200
    renamed = client.patch(f"{API}/{legal['id']}", headers=ctx, json={"name": "ООО «Ромашка Плюс»"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "ООО «Ромашка Плюс»"


def test_foreign_and_missing_card_returns_404_before_kind_check(
    client: TestClient,
) -> None:
    own = create_valid_card(client, "legal_entity", context=headers())
    foreign_org = headers(organization_id=ORG_ID + 1, permissions=INDIVIDUAL_ONLY)

    foreign = client.get(f"{API}/{own['id']}", headers=foreign_org)
    assert foreign.status_code == 404, foreign.text
    assert foreign.json() == {"detail": NOT_FOUND_DETAIL}

    foreign_patch = client.patch(f"{API}/{own['id']}", headers=foreign_org, json={"name": "Чужая"})
    assert foreign_patch.status_code == 404, foreign_patch.text
    assert foreign_patch.json() == {"detail": NOT_FOUND_DETAIL}

    missing = client.get(f"{API}/99999", headers=foreign_org)
    assert missing.status_code == 404, missing.text
    assert missing.json() == {"detail": NOT_FOUND_DETAIL}

    missing_patch = client.patch(f"{API}/99999", headers=foreign_org, json={"name": "Нет"})
    assert missing_patch.status_code == 404, missing_patch.text


def test_patch_updates_fields_of_both_kinds_and_keeps_unspecified(
    client: TestClient,
) -> None:
    ctx = headers()
    individual = create_valid_card(client, "individual", context=ctx)

    patched = client.patch(
        f"{API}/{individual['id']}",
        headers=ctx,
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
    assert client.get(f"{API}/{individual['id']}", headers=ctx).json() == data

    cleared = client.patch(f"{API}/{individual['id']}", headers=ctx, json={"email": "   "})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["email"] is None
    assert cleared.json()["name"] == "Иванов Пётр"
    assert cleared.json()["phone"] == individual["phone"]

    legal = create_valid_card(client, "legal_entity", context=ctx)
    renamed = client.patch(
        f"{API}/{legal['id']}",
        headers=ctx,
        json={"name": "ООО «Ромашка Плюс»"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "ООО «Ромашка Плюс»"
    assert renamed.json()["inn"] == legal["inn"]
    assert renamed.json()["phone"] == legal["phone"]
    assert renamed.json()["email"] == legal["email"]

    updated = client.patch(
        f"{API}/{legal['id']}",
        headers=ctx,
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

    no_phone = client.patch(f"{API}/{legal['id']}", headers=ctx, json={"phone": None})
    assert no_phone.status_code == 200, no_phone.text
    assert no_phone.json()["phone"] is None


def test_patch_empty_body_returns_card_unchanged(client: TestClient) -> None:
    ctx = headers()
    card = create_valid_card(client, "legal_entity", context=ctx)

    response = client.patch(f"{API}/{card['id']}", headers=ctx, json={})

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
    kind: str,
    payload: dict[str, object],
    detail: str,
) -> None:
    ctx = headers()
    card = create_valid_card(client, kind, context=ctx)

    response = client.patch(f"{API}/{card['id']}", headers=ctx, json=payload)

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": detail}
    assert client.get(f"{API}/{card['id']}", headers=ctx).json() == card


def test_patch_validation_error_does_not_change_any_field(client: TestClient) -> None:
    ctx = headers()
    card = create_valid_card(client, "individual", context=ctx)

    response = client.patch(
        f"{API}/{card['id']}",
        headers=ctx,
        json={"name": "Новое имя", "phone": "123"},
    )

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "Укажите номер телефона из 10–15 цифр"}
    assert client.get(f"{API}/{card['id']}", headers=ctx).json() == card


@pytest.mark.parametrize(
    "extra",
    [
        {"kind": "legal_entity"},
        {"kind": "individual"},
        {"id": 2},
        {"organization_id": 1},
        {"created_by_id": 1},
        {"phone_normalized": None},
        {"unexpected": "поле"},
        {"is_archived": "true"},
        {"is_archived": 1},
    ],
)
def test_patch_rejects_kind_and_extra_fields(client: TestClient, extra: dict[str, object]) -> None:
    ctx = headers()
    card = create_valid_card(client, "individual", context=ctx)

    response = client.patch(
        f"{API}/{card['id']}",
        headers=ctx,
        json={"name": "Новое имя", **extra},
    )

    assert response.status_code == 422, response.text
    assert client.get(f"{API}/{card['id']}", headers=ctx).json() == card


def test_patch_archives_and_restores_card_and_archive_stays_readable(
    client: TestClient,
) -> None:
    ctx = headers()
    card = create_valid_card(client, "individual", context=ctx)

    archived = client.patch(f"{API}/{card['id']}", headers=ctx, json={"is_archived": True})
    assert archived.status_code == 200, archived.text
    assert archived.json() == {**card, "is_archived": True, "revision": 2}
    read = client.get(f"{API}/{card['id']}", headers=ctx)
    assert read.status_code == 200, read.text
    assert read.json() == archived.json()

    restored = client.patch(f"{API}/{card['id']}", headers=ctx, json={"is_archived": False})
    assert restored.status_code == 200, restored.text
    assert restored.json() == {**card, "revision": 3}
    assert client.get(f"{API}/{card['id']}", headers=ctx).json() == restored.json()


def test_list_orders_active_first_then_archived_newest_first(
    client: TestClient, db_session: Session
) -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    rows = [
        CrmCard(
            organization_id=ORG_ID,
            created_by_id=USER_ID,
            kind="individual",
            name="Активная старая",
            phone="+79990000001",
            is_archived=False,
            created_at=now - timedelta(days=2),
        ),
        CrmCard(
            organization_id=ORG_ID,
            created_by_id=USER_ID,
            kind="individual",
            name="Активная новая первая",
            phone="+79990000002",
            is_archived=False,
            created_at=now,
        ),
        CrmCard(
            organization_id=ORG_ID,
            created_by_id=USER_ID,
            kind="legal_entity",
            name="Активная новая вторая",
            inn="7707083893",
            is_archived=False,
            created_at=now,
        ),
        CrmCard(
            organization_id=ORG_ID,
            created_by_id=USER_ID,
            kind="individual",
            name="Архивная старая",
            phone="+79990000003",
            is_archived=True,
            created_at=now - timedelta(days=2),
        ),
        CrmCard(
            organization_id=ORG_ID,
            created_by_id=USER_ID,
            kind="individual",
            name="Архивная новая первая",
            phone="+79990000004",
            is_archived=True,
            created_at=now,
        ),
        CrmCard(
            organization_id=ORG_ID,
            created_by_id=USER_ID,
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

    response = client.get(API, headers=headers())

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
