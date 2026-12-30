"""Ручки коннекторов Avito Job: CRUD, роли, изоляция, 422/409/503 и /test."""

from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import avito, crypto
from app.models.crm import CrmCard, CrmConnector, CrmConnectorApplication
from tests.conftest import make_headers

API = "/api/crm/connectors"
FORBIDDEN_DETAIL = "Настраивать интеграции могут только владелец и администратор"
NOT_FOUND_DETAIL = "Коннектор не найден"
DUPLICATE_DETAIL = "Коннектор с таким Client ID уже добавлен"
DISABLED_DETAIL = "Коннектор отключён"
NO_KEY_DETAIL = "Шифрование ключей интеграций не настроено: не задан CRM_CONNECTORS_SECRET_KEY"

ORG_ID = 101
SECRET = "super-secret-client-value"


def headers(**kwargs: object) -> dict[str, str]:
    values: dict[str, Any] = {
        "user_id": 17,
        "organization_id": ORG_ID,
        "role": "owner",
    }
    values.update(kwargs)
    return make_headers(**values)


def payload(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "name": "ООО «Ромашка»",
        "client_id": "client-1",
        "client_secret": SECRET,
    }
    data.update(overrides)
    return data


def create(
    client: TestClient, ctx: dict[str, str] | None = None, **overrides: object
) -> dict[str, Any]:
    response = client.post(API, headers=ctx or headers(), json=payload(**overrides))
    assert response.status_code == 201, response.text
    return dict(response.json())


def test_create_list_read_secret_hidden_and_encrypted(
    client: TestClient, db_session: Session
) -> None:
    created = create(client)
    assert created["name"] == "ООО «Ромашка»"
    assert created["client_id"] == "client-1"
    assert created["fetch_limit"] == 100
    assert created["is_active"] is True
    assert created["last_sync_at"] is None
    assert created["last_error"] is None
    assert "client_secret" not in created
    assert "client_secret_encrypted" not in created
    assert "provider" not in created

    row = db_session.scalar(select(CrmConnector).where(CrmConnector.id == created["id"]))
    assert row is not None
    assert row.organization_id == ORG_ID
    assert row.created_by_id == 17
    assert row.client_secret_encrypted != SECRET
    assert SECRET not in row.client_secret_encrypted
    assert crypto.decrypt_secret(row.client_secret_encrypted) == SECRET

    listed = client.get(API, headers=headers())
    assert listed.status_code == 200, listed.text
    items = listed.json()
    assert [item["id"] for item in items] == [created["id"]]
    assert "client_secret" not in items[0]


def test_list_sorted_active_first_then_id_and_isolated(client: TestClient) -> None:
    first = create(client, client_id="first", is_active=False)
    second = create(client, client_id="second", is_active=True)
    third = create(client, client_id="third", is_active=True)

    listed = client.get(API, headers=headers()).json()
    assert [item["id"] for item in listed] == [second["id"], third["id"], first["id"]]

    other = headers(organization_id=ORG_ID + 1)
    assert client.get(API, headers=other).json() == []
    for method, path in (
        ("patch", f"{API}/{second['id']}"),
        ("delete", f"{API}/{second['id']}"),
        ("post", f"{API}/{second['id']}/test"),
        ("post", f"{API}/{second['id']}/sync"),
    ):
        kwargs: dict[str, Any] = {"headers": other}
        if method == "patch":
            kwargs["json"] = {"name": "Чужой"}
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 404, response.text
        assert response.json() == {"detail": NOT_FOUND_DETAIL}


def test_role_manager_or_member_gets_403(client: TestClient) -> None:
    for role in ("manager", "commandant", "member"):
        response = client.get(API, headers=headers(role=role))
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": FORBIDDEN_DETAIL}
    admin = client.get(API, headers=headers(role="admin"))
    assert admin.status_code == 200


def test_section_permission_is_checked_before_role(client: TestClient) -> None:
    ctx = headers(
        role="owner",
        permissions={"crm_individual_enabled": False, "crm_legal_entity_enabled": False},
    )
    response = client.get(API, headers=ctx)
    assert response.status_code == 403
    assert response.json() == {"detail": "Доступ к разделу «CRM» отключён для вашей должности"}


def test_duplicate_client_id_409_and_other_org_allowed(client: TestClient) -> None:
    create(client, client_id="same")
    duplicate = client.post(API, headers=headers(), json=payload(client_id="same"))
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": DUPLICATE_DETAIL}
    other = client.post(
        API, headers=headers(organization_id=ORG_ID + 1), json=payload(client_id="same")
    )
    assert other.status_code == 201, other.text


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"client_id": "c", "client_secret": "s"}, "Укажите название компании"),
        ({"name": " ", "client_id": "c", "client_secret": "s"}, "Укажите название компании"),
        ({"name": "n", "client_secret": "s"}, "Укажите Client ID"),
        ({"name": "n", "client_id": "c"}, "Укажите Client Secret"),
        ({"name": "n", "client_id": "c", "client_secret": "  "}, "Укажите Client Secret"),
        (
            {"name": "x" * 256, "client_id": "c", "client_secret": "s"},
            "Название компании не длиннее 255 символов",
        ),
        (
            {"name": "n", "client_id": "x" * 256, "client_secret": "s"},
            "Client ID не длиннее 255 символов",
        ),
        (
            {"name": "n", "client_id": "c", "client_secret": "x" * 513},
            "Client Secret не длиннее 512 символов",
        ),
        (
            {"name": "n", "client_id": "c", "client_secret": "s", "fetch_limit": 0},
            "Количество откликов за один запуск — от 1 до 500",
        ),
        (
            {"name": "n", "client_id": "c", "client_secret": "s", "fetch_limit": 501},
            "Количество откликов за один запуск — от 1 до 500",
        ),
    ],
)
def test_create_validation_texts(client: TestClient, body: dict[str, object], detail: str) -> None:
    response = client.post(API, headers=headers(), json=body)
    assert response.status_code == 422, response.text
    assert response.json() == {"detail": detail}


def test_extra_fields_and_organization_id_rejected(client: TestClient) -> None:
    for extra in ({"organization_id": 999}, {"unexpected": 1}):
        response = client.post(API, headers=headers(), json=payload(**extra))
        assert response.status_code == 422, response.text


def test_patch_partial_keeps_secret_on_empty_and_updates_fields(
    client: TestClient, db_session: Session
) -> None:
    created = create(client)
    url = f"{API}/{created['id']}"

    renamed = client.patch(url, headers=headers(), json={"name": "Новое имя"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Новое имя"
    assert renamed.json()["client_id"] == "client-1"
    assert "client_secret" not in renamed.json()
    row = db_session.scalar(select(CrmConnector).where(CrmConnector.id == created["id"]))
    assert row is not None
    assert crypto.decrypt_secret(row.client_secret_encrypted) == SECRET

    empty_secret = client.patch(
        url,
        headers=headers(),
        json={"client_secret": "", "fetch_limit": 50, "is_active": False},
    )
    assert empty_secret.status_code == 200, empty_secret.text
    assert empty_secret.json()["fetch_limit"] == 50
    assert empty_secret.json()["is_active"] is False
    db_session.expire_all()
    row = db_session.scalar(select(CrmConnector).where(CrmConnector.id == created["id"]))
    assert row is not None
    assert crypto.decrypt_secret(row.client_secret_encrypted) == SECRET

    new_secret = client.patch(url, headers=headers(), json={"client_secret": "new-secret"})
    assert new_secret.status_code == 200, new_secret.text
    db_session.expire_all()
    row = db_session.scalar(select(CrmConnector).where(CrmConnector.id == created["id"]))
    assert row is not None
    assert crypto.decrypt_secret(row.client_secret_encrypted) == "new-secret"

    second = create(client, client_id="client-2")
    conflict = client.patch(
        f"{API}/{second['id']}", headers=headers(), json={"client_id": "client-1"}
    )
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": DUPLICATE_DETAIL}


def test_patch_validation_and_404(client: TestClient) -> None:
    created = create(client)
    url = f"{API}/{created['id']}"
    invalid = client.patch(url, headers=headers(), json={"name": " "})
    assert invalid.status_code == 422
    assert invalid.json() == {"detail": "Укажите название компании"}
    missing = client.patch(f"{API}/999999", headers=headers(), json={"name": "X"})
    assert missing.status_code == 404
    assert missing.json() == {"detail": NOT_FOUND_DETAIL}


def test_delete_removes_connector_and_links_but_keeps_card(
    client: TestClient, db_session: Session
) -> None:
    created = create(client)
    card = CrmCard(
        organization_id=ORG_ID,
        kind="individual",
        name="Иванов Иван",
        phone="+79990000001",
        phone_normalized="79990000001",
        email=None,
        inn=None,
        custom_values={},
        revision=1,
        is_archived=False,
    )
    db_session.add(card)
    db_session.flush()
    link = CrmConnectorApplication(
        connector_id=created["id"],
        external_id="app-1",
        card_id=card.id,
        external_updated_at=datetime.now(UTC),
    )
    db_session.add(link)
    db_session.commit()

    deleted = client.delete(f"{API}/{created['id']}", headers=headers())
    assert deleted.status_code == 204
    assert deleted.content == b""
    db_session.expire_all()
    assert db_session.get(CrmConnector, created["id"]) is None
    assert db_session.scalars(select(CrmConnectorApplication)).all() == []
    assert db_session.get(CrmCard, card.id) is not None


def test_sync_queues_only_active_connector(client: TestClient, db_session: Session) -> None:
    active = create(client, client_id="active")
    inactive = create(client, client_id="inactive", is_active=False)

    queued = client.post(f"{API}/{active['id']}/sync", headers=headers())
    assert queued.status_code == 202, queued.text
    assert queued.json() == {"queued": True}
    db_session.expire_all()
    row = db_session.get(CrmConnector, active["id"])
    assert row is not None and row.sync_requested_at is not None

    disabled = client.post(f"{API}/{inactive['id']}/sync", headers=headers())
    assert disabled.status_code == 409
    assert disabled.json() == {"detail": DISABLED_DETAIL}


def test_missing_encryption_key_returns_503(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, settings_cache: None
) -> None:
    created = create(client)
    monkeypatch.setenv("CRM_CONNECTORS_SECRET_KEY", "")
    from app.config import get_settings

    get_settings.cache_clear()

    for method, path, body in (
        ("post", API, payload(client_id="new")),
        ("patch", f"{API}/{created['id']}", {"name": "X"}),
        ("post", f"{API}/{created['id']}/test", None),
    ):
        kwargs: dict[str, Any] = {"headers": headers()}
        if body is not None:
            kwargs["json"] = body
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 503, response.text
        assert response.json() == {"detail": NO_KEY_DETAIL}
    listed = client.get(API, headers=headers())
    assert listed.status_code == 200


def _application(**overrides: object) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "app-1",
        "state": "new",
        "created_at": "2026-12-30T09:00:00+03:00",
        "updated_at": "2026-12-30T10:00:00+03:00",
        "vacancy_id": 1,
        "applicant": {
            "data": {
                "name": "Иванов Иван Иванович",
                "full_name": {
                    "first_name": "Иван",
                    "last_name": "Иванов",
                    "patronymic": "Иванович",
                },
            }
        },
        "contacts": {"phones": [{"value": "79990000002", "status": "received"}]},
    }
    data.update(overrides)
    return data


class FakeAvitoClient:
    ids: ClassVar[list[dict[str, Any]]] = []
    applications: ClassVar[dict[str, dict[str, Any]]] = {}
    calls: ClassVar[list[tuple[str, object]]] = []
    error: ClassVar[Exception | None] = None
    deadline: ClassVar[float | None] = None

    def __init__(self, *args: object, **kwargs: object) -> None:
        FakeAvitoClient.deadline = kwargs.get("deadline")  # type: ignore[assignment]

    def get_ids(self, updated_at_from: object, cursor: str | None = None) -> list[dict[str, Any]]:
        FakeAvitoClient.calls.append(("get_ids", (updated_at_from, cursor)))
        if FakeAvitoClient.error is not None:
            raise FakeAvitoClient.error
        return FakeAvitoClient.ids

    def get_by_ids(self, ids: list[str]) -> list[dict[str, Any]]:
        FakeAvitoClient.calls.append(("get_by_ids", ids))
        if FakeAvitoClient.error is not None:
            raise FakeAvitoClient.error
        return [FakeAvitoClient.applications[i] for i in ids if i in FakeAvitoClient.applications]


def reset_fake() -> None:
    FakeAvitoClient.ids = []
    FakeAvitoClient.applications = {}
    FakeAvitoClient.calls = []
    FakeAvitoClient.error = None
    FakeAvitoClient.deadline = None


def test_test_endpoint_saves_one_application_and_card(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_fake()
    FakeAvitoClient.ids = [{"id": "app-1"}]
    FakeAvitoClient.applications = {"app-1": _application()}
    monkeypatch.setattr(avito, "AvitoClient", FakeAvitoClient)
    created = create(client)

    response = client.post(f"{API}/{created['id']}/test", headers=headers())
    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        "imported": 1,
        "card_id": response.json()["card_id"],
        "detail": "Отклик сохранён в CRM",
    }
    assert isinstance(response.json()["card_id"], int)
    cards = db_session.scalars(select(CrmCard)).all()
    assert len(cards) == 1
    card = cards[0]
    assert card.kind == "individual"
    assert card.name == "Иванов Иван Иванович"
    assert card.phone == "79990000002"
    assert card.phone_normalized == "79990000002"
    assert card.email is None
    assert card.created_by_id is None
    assert FakeAvitoClient.calls[0][0] == "get_ids"
    assert str(FakeAvitoClient.calls[0][1][0]) == "2000-01-01"
    assert FakeAvitoClient.deadline is not None
    links = db_session.scalars(select(CrmConnectorApplication)).all()
    assert len(links) == 1
    assert links[0].card_id == card.id
    assert "client_secret" not in response.json()


def test_test_endpoint_no_applications(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    reset_fake()
    monkeypatch.setattr(avito, "AvitoClient", FakeAvitoClient)
    created = create(client)
    response = client.post(f"{API}/{created['id']}/test", headers=headers())
    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        "imported": 0,
        "card_id": None,
        "detail": "Доступ к Avito подтверждён, откликов нет",
    }


def test_test_endpoint_reports_skipped_application(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_fake()
    FakeAvitoClient.ids = [{"id": "app-1"}]
    FakeAvitoClient.applications = {
        "app-1": _application(contacts={"phones": [{"value": "123", "status": "received"}]})
    }
    monkeypatch.setattr(avito, "AvitoClient", FakeAvitoClient)
    created = create(client)

    response = client.post(f"{API}/{created['id']}/test", headers=headers())
    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        "imported": 0,
        "card_id": None,
        "detail": "Отклик найден, но пропущен: нет корректного телефона",
    }


def test_test_endpoint_survives_concurrent_worker_insert(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_fake()
    FakeAvitoClient.ids = [{"id": "app-1"}]
    FakeAvitoClient.applications = {"app-1": _application()}
    monkeypatch.setattr(avito, "AvitoClient", FakeAvitoClient)
    created = create(client)
    # Воркер успел записать отклик, пока /test ещё не проверил карточку.
    connector = db_session.get(CrmConnector, created["id"])
    assert connector is not None
    from app import connector_sync

    connector_sync.sync_connector(db_session, connector)

    real_find = connector_sync._find_connector_card
    calls = {"count": 0}

    def racy_find(db: Session, organization_id: int, phone_normalized: str) -> CrmCard | None:
        calls["count"] += 1
        if calls["count"] == 1:
            return None
        return real_find(db, organization_id, phone_normalized)

    monkeypatch.setattr(connector_sync, "_find_connector_card", racy_find)
    response = client.post(f"{API}/{created['id']}/test", headers=headers())
    assert response.status_code == 200, response.text
    assert response.json()["imported"] == 1
    assert response.json()["detail"] == "Отклик сохранён в CRM"
    assert len(db_session.scalars(select(CrmCard)).all()) == 1


def test_test_endpoint_maps_avito_errors(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_fake()
    monkeypatch.setattr(avito, "AvitoClient", FakeAvitoClient)
    created = create(client)
    url = f"{API}/{created['id']}/test"
    for error, detail in (
        (avito.AvitoError(avito.TOKEN_DETAIL), avito.TOKEN_DETAIL),
        (avito.AvitoError(avito.NETWORK_DETAIL), avito.NETWORK_DETAIL),
        (avito.AvitoRateLimitError(avito.RATE_LIMIT_DETAIL), avito.RATE_LIMIT_DETAIL),
        (avito.AvitoTimeoutError(avito.TIMEOUT_DETAIL), avito.TIMEOUT_DETAIL),
        (avito.AvitoError(avito.AVITO_ERROR_DETAIL), avito.AVITO_ERROR_DETAIL),
    ):
        reset_fake()
        FakeAvitoClient.error = error
        response = client.post(url, headers=headers())
        assert response.status_code == 422, response.text
        assert response.json() == {"detail": detail}


def test_existing_card_found_by_normalized_phone_in_test(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_fake()
    FakeAvitoClient.ids = [{"id": "app-1"}]
    FakeAvitoClient.applications = {"app-1": _application()}
    monkeypatch.setattr(avito, "AvitoClient", FakeAvitoClient)
    existing = CrmCard(
        organization_id=ORG_ID,
        kind="individual",
        name="Ручное имя",
        phone="8 (999) 000-00-02",
        phone_normalized="79990000002",
        email="kept@example.com",
        inn=None,
        custom_values={"stage": "В работе"},
        revision=3,
        is_archived=True,
    )
    db_session.add(existing)
    db_session.commit()
    created = create(client)

    response = client.post(f"{API}/{created['id']}/test", headers=headers())
    assert response.status_code == 200, response.text
    assert response.json()["imported"] == 1
    assert response.json()["card_id"] == existing.id
    db_session.expire_all()
    cards = db_session.scalars(select(CrmCard)).all()
    assert len(cards) == 1
    card = cards[0]
    assert card.name == "Ручное имя"
    assert card.email == "kept@example.com"
    assert card.custom_values == {"stage": "В работе"}
    assert card.is_archived is True


def test_sync_requested_at_moves_after_worker_tick(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_fake()
    FakeAvitoClient.ids = [{"id": "app-1"}]
    FakeAvitoClient.applications = {"app-1": _application()}
    monkeypatch.setattr(avito, "AvitoClient", FakeAvitoClient)
    created = create(client)
    assert client.post(f"{API}/{created['id']}/sync", headers=headers()).status_code == 202

    from app import connector_sync

    outcome = connector_sync.sync_connector(db_session, db_session.get(CrmConnector, created["id"]))
    assert outcome.imported == 1
    db_session.expire_all()
    row = db_session.get(CrmConnector, created["id"])
    assert row is not None
    assert row.sync_requested_at is None
    assert row.last_sync_at is not None
    assert row.last_error is None
    assert row.last_sync_at.replace(tzinfo=UTC) > datetime.now(UTC) - timedelta(minutes=1)
