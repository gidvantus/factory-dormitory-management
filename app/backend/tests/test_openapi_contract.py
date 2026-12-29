"""Контракт `/openapi.json`: схема объявляет те статусы, которые роут реально возвращает.

Проверка закрывает регрессию с приёмки: `schemathesis run <стенд>/openapi.json
--checks status_code_conformance` находил необъявленные ответы —
401 у `GET /api/me`, 401 у `POST /api/auth/login`, 409 и 400 у
`POST /api/auth/register`. Роуты отвечали верно, но не передавали `responses=`,
поэтому схема неполна.

Тест держит простое правило: если сценарий возвращает код, этот код есть в схеме.
"""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.conftest import create_user, login, organizations_for, register_user

PAYLOAD = {
    "email": "worker@example.com",
    "full_name": "Иванов Иван Иванович",
    "consent": True,
    "terms_accepted": True,
}

# Тело с корректной ASCII-обвязкой, но недопустимой UTF-8 последовательностью:
# json.loads падает не на JSONDecodeError, а на UnicodeDecodeError, и FastAPI
# отвечает 400 «There was an error parsing the body», а не 422.
BROKEN_JSON_HEADERS = {"Content-Type": "application/json"}
BROKEN_JSON_BODY = b'{"email": "\xff"}'


def documented_statuses(client: TestClient, path: str, method: str) -> set[str]:
    """Коды ответов, объявленные для операции в опубликованной схеме."""
    schema = client.get("/openapi.json").json()
    return set(schema["paths"][path][method]["responses"])


def test_me_401_is_documented(client: TestClient) -> None:
    response = client.get("/api/me")

    assert response.status_code == 401
    assert "401" in documented_statuses(client, "/api/me", "get")


def test_login_401_is_documented(client: TestClient) -> None:
    register_user(client)

    response = client.post(
        "/api/auth/login", json={"email": PAYLOAD["email"], "password": "неверный-пароль"}
    )

    assert response.status_code == 401
    assert "401" in documented_statuses(client, "/api/auth/login", "post")


def test_register_409_is_documented(client: TestClient) -> None:
    register_user(client)

    response = client.post("/api/auth/register", json=PAYLOAD)

    assert response.status_code == 409
    assert "409" in documented_statuses(client, "/api/auth/register", "post")


def test_register_422_is_documented(client: TestClient) -> None:
    """Отказ без согласия — тоже 422, и он объявлен в схеме."""
    response = client.post(
        "/api/auth/register",
        json={
            "email": PAYLOAD["email"],
            "full_name": PAYLOAD["full_name"],
            "consent": False,
            "terms_accepted": True,
        },
    )

    assert response.status_code == 422
    assert "422" in documented_statuses(client, "/api/auth/register", "post")


def test_register_broken_json_400_is_documented(client: TestClient) -> None:
    """Тело, которое не декодируется, — это 400 от FastAPI, а не 422 от валидатора."""
    response = client.post(
        "/api/auth/register", content=BROKEN_JSON_BODY, headers=BROKEN_JSON_HEADERS
    )

    assert response.status_code == 400
    assert "400" in documented_statuses(client, "/api/auth/register", "post")


def test_login_broken_json_400_is_documented(client: TestClient) -> None:
    response = client.post("/api/auth/login", content=BROKEN_JSON_BODY, headers=BROKEN_JSON_HEADERS)

    assert response.status_code == 400
    assert "400" in documented_statuses(client, "/api/auth/login", "post")


def test_organization_patch_broken_json_400_is_documented(
    client: TestClient, db_session: Session
) -> None:
    """Та же регрессия, что у `register`/`login`, но у новой ручки организации.

    Schemathesis находил 400 «There was an error parsing the body» на
    `PATCH /api/organization`, которого не было в опубликованной схеме.
    """
    user = create_user(db_session, email="owner@example.com")
    organizations_for(db_session, user)
    assert login(client, user.email).status_code == 200

    response = client.patch(
        "/api/organization", content=BROKEN_JSON_BODY, headers=BROKEN_JSON_HEADERS
    )

    assert response.status_code == 400
    assert "400" in documented_statuses(client, "/api/organization", "patch")


def test_organization_patch_documents_every_status_it_returns(
    client: TestClient, db_session: Session
) -> None:
    """404 «не привязан», 403 «нельзя править», 409 и 422 — всё в схеме."""
    documented = documented_statuses(client, "/api/organization", "patch")

    assert {"400", "401", "403", "404", "409", "422"} <= documented


def test_organization_get_documents_not_found(
    client: TestClient,
) -> None:
    documented = documented_statuses(client, "/api/organization", "get")

    assert {"401", "403", "404"} <= documented


def test_organization_members_documents_every_status_it_returns(
    client: TestClient,
) -> None:
    """Список участников: 401 без cookie, 403 у неактивного, 404 без организации."""
    documented = documented_statuses(client, "/api/organization/members", "get")

    assert {"401", "403", "404"} <= documented


def test_organization_invitations_documents_every_status_it_returns(
    client: TestClient,
) -> None:
    """201 и всё, что ручка приглашения возвращает по ошибкам."""
    documented = documented_statuses(client, "/api/organization/invitations", "post")

    assert {"201", "400", "401", "403", "404", "409", "422"} <= documented


def test_organization_invitations_broken_json_400_is_documented(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session, email="owner@example.com")
    organizations_for(db_session, user)
    assert login(client, user.email).status_code == 200

    response = client.post(
        "/api/organization/invitations", content=BROKEN_JSON_BODY, headers=BROKEN_JSON_HEADERS
    )

    assert response.status_code == 400
    assert "400" in documented_statuses(client, "/api/organization/invitations", "post")


def test_organization_invitation_resend_documents_every_status_it_returns(
    client: TestClient,
) -> None:
    """Повторная отправка приглашения: 200, 401, 403, 404, 409 и 429."""
    documented = documented_statuses(
        client,
        "/api/organization/members/{member_id}/invitation/resend",
        "post",
    )

    assert {"200", "401", "403", "404", "409", "429"} <= documented


def test_organization_member_role_patch_documents_every_status_it_returns(
    client: TestClient,
) -> None:
    """Смена роли: 200, 400 на битое тело, 401/403/404/422 по отказам."""
    documented = documented_statuses(client, "/api/organization/members/{member_id}", "patch")

    assert {"200", "400", "401", "403", "404", "422"} <= documented


def test_organization_member_role_patch_broken_json_400_is_documented(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session, email="owner@example.com")
    organizations_for(db_session, user)
    assert login(client, user.email).status_code == 200

    response = client.patch(
        "/api/organization/members/1", content=BROKEN_JSON_BODY, headers=BROKEN_JSON_HEADERS
    )

    assert response.status_code == 400
    assert "400" in documented_statuses(client, "/api/organization/members/{member_id}", "patch")


def test_success_statuses_stay_documented(client: TestClient) -> None:
    assert "201" in documented_statuses(client, "/api/auth/register", "post")
    assert "200" in documented_statuses(client, "/api/auth/login", "post")
    assert "200" in documented_statuses(client, "/api/me", "get")


def test_member_deactivation_documents_every_status_it_returns(client: TestClient) -> None:
    """Новые ручки деактивации и активации: 200, 401, 403, 404 и 409."""
    for status in ("200", "401", "403", "404", "409"):
        assert status in documented_statuses(
            client, "/api/organization/members/{member_id}/deactivate", "post"
        )
        assert status in documented_statuses(
            client, "/api/organization/members/{member_id}/activate", "post"
        )


def test_login_documents_403_for_disabled_member(client: TestClient) -> None:
    assert "403" in documented_statuses(client, "/api/auth/login", "post")


def test_patch_me_documents_403_for_disabled_member(client: TestClient) -> None:
    assert "403" in documented_statuses(client, "/api/me", "patch")


def test_invitation_resend_documents_deactivated_conflict(client: TestClient) -> None:
    assert "409" in documented_statuses(
        client, "/api/organization/members/{member_id}/invitation/resend", "post"
    )


# --- Тарифы (issue #26, #34) -------------------------------------------------
#
# Тарифы теперь только читают: ручки создания, правки, удаления, выбора тарифа
# организацией и кабинетного `GET /manage` сняты вместе с редактором прайса,
# поэтому контракт остаётся у двух чтений — публичного списка и тарифа
# организации. Отсутствие снятых путей в схеме проверяет `test_tariffs.py`.


def test_tariffs_public_list_is_anonymous_and_documented(client: TestClient) -> None:
    """Публичная ручка: 200 есть в схеме, а 401 у неё не документируется."""
    documented = documented_statuses(client, "/api/tariffs", "get")

    assert "200" in documented
    assert "401" not in documented


def test_tariffs_current_read_documents_every_status_it_returns(client: TestClient) -> None:
    """Тариф организации: 200 у участника, 401 без cookie, 403 и 404 по доступу."""
    documented = documented_statuses(client, "/api/tariffs/current", "get")

    assert {"200", "401", "403", "404"} <= documented


# --- Импорт вкладки «Размещение персонала» (issue #38) ---------------------------------------


def test_places_import_template_documents_every_status_it_returns(client: TestClient) -> None:
    """Шаблон .xlsx: 200, 401 без cookie, 403 у неактивного, 404 и 422 по месяцу."""
    documented = documented_statuses(
        client, "/api/dormitories/{dormitory_id}/hostels/import/template", "get"
    )

    assert {"200", "401", "403", "404", "422"} <= documented


def test_places_import_upload_documents_every_status_it_returns(client: TestClient) -> None:
    """Загрузка файла: 200 у разбора без ошибок, 422 у разбора с ошибками."""
    documented = documented_statuses(
        client, "/api/dormitories/{dormitory_id}/hostels/import", "post"
    )

    assert {"200", "401", "403", "404", "409", "413", "415", "422"} <= documented


def test_places_import_confirm_documents_every_status_it_returns(client: TestClient) -> None:
    """Применение: 200, 401, 403, 404 у чужого задания и 409 у уже применённого."""
    documented = documented_statuses(
        client, "/api/dormitories/{dormitory_id}/hostels/import/{import_id}/confirm", "post"
    )

    assert {"200", "401", "403", "404", "409"} <= documented


# --- Счета организации (issue #49) --------------------------------------------
#
# Счёт живёт у организации, а не в публичной таблице `documents`: контракт
# описывает покупку, чтение списка и одного счёта, смену статуса и два файла.


def test_purchase_invoice_documents_every_status_it_returns(client: TestClient) -> None:
    """Покупка: 201 у нового счёта, 200 у уже выставленного, 409 и 404 по отказам."""
    documented = documented_statuses(client, "/api/billing/invoices", "post")

    assert {"200", "201", "400", "401", "403", "404", "409", "422"} <= documented


def test_invoice_list_documents_every_status_it_returns(client: TestClient) -> None:
    documented = documented_statuses(client, "/api/billing/invoices", "get")

    assert {"200", "401", "403", "404"} <= documented


def test_invoice_read_documents_every_status_it_returns(client: TestClient) -> None:
    documented = documented_statuses(client, "/api/billing/invoices/{invoice_id}", "get")

    assert {"200", "401", "403", "404"} <= documented


def test_invoice_status_change_documents_every_status_it_returns(client: TestClient) -> None:
    """Смена статуса: 409 у запрещённого перехода, 422 у статуса не по схеме."""
    documented = documented_statuses(client, "/api/billing/invoices/{invoice_id}", "patch")

    assert {"200", "400", "401", "403", "404", "409", "422"} <= documented


def test_invoice_file_documents_every_status_it_returns(client: TestClient) -> None:
    documented = documented_statuses(client, "/api/billing/invoices/{invoice_id}/file", "get")

    assert {"200", "401", "403", "404"} <= documented


def test_invoice_act_file_documents_every_status_it_returns(client: TestClient) -> None:
    """Акт до оплаты — 404, поэтому код объявлен у файла акта."""
    documented = documented_statuses(client, "/api/billing/invoices/{invoice_id}/act-file", "get")

    assert {"200", "401", "403", "404"} <= documented


def test_purchase_broken_json_400_is_documented(client: TestClient, db_session: Session) -> None:
    """Та же регрессия, что у `register`/`login`, но у ручки покупки."""
    user = create_user(db_session, email="owner@example.com")
    organizations_for(db_session, user)
    assert login(client, user.email).status_code == 200

    response = client.post(
        "/api/billing/invoices", content=BROKEN_JSON_BODY, headers=BROKEN_JSON_HEADERS
    )

    assert response.status_code == 400
    assert "400" in documented_statuses(client, "/api/billing/invoices", "post")


def test_invoice_status_broken_json_400_is_documented(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session, email="owner@example.com")
    organizations_for(db_session, user)
    assert login(client, user.email).status_code == 200

    response = client.patch(
        "/api/billing/invoices/1", content=BROKEN_JSON_BODY, headers=BROKEN_JSON_HEADERS
    )

    assert response.status_code == 400
    assert "400" in documented_statuses(client, "/api/billing/invoices/{invoice_id}", "patch")


# --- Правила уведомлений (issue #109) -----------------------------------------
#
# Конструктор правил: список, каталог, создание, правка, удаление и предпросмотр.
# Отказы 401 (нет cookie), 403 (нет права на решение), 404 (чужое общежитие или
# правило) и 422 (тексты проверки правила) — часть контракта с клиентом.

RULES_PATH = "/api/dormitories/{dormitory_id}/telegram-rules"
RULE_PATH = RULES_PATH + "/{rule_id}"


def test_notification_rules_list_documents_every_status_it_returns(client: TestClient) -> None:
    assert {"200", "401", "403", "404"} <= documented_statuses(client, RULES_PATH, "get")


def test_notification_rules_create_documents_every_status_it_returns(client: TestClient) -> None:
    assert {"201", "400", "401", "403", "404", "422"} <= documented_statuses(
        client, RULES_PATH, "post"
    )


def test_notification_rule_update_documents_every_status_it_returns(client: TestClient) -> None:
    assert {"200", "400", "401", "403", "404", "422"} <= documented_statuses(
        client, RULE_PATH, "put"
    )


def test_notification_rule_delete_documents_every_status_it_returns(client: TestClient) -> None:
    assert {"204", "401", "403", "404"} <= documented_statuses(client, RULE_PATH, "delete")


def test_notification_rules_catalog_documents_every_status_it_returns(
    client: TestClient,
) -> None:
    assert {"200", "401", "403", "404"} <= documented_statuses(
        client, RULES_PATH + "/catalog", "get"
    )


def test_notification_rules_preview_documents_every_status_it_returns(
    client: TestClient,
) -> None:
    assert {"200", "400", "401", "403", "404", "422"} <= documented_statuses(
        client, RULES_PATH + "/preview", "post"
    )


def test_notification_rules_broken_json_400_is_documented(
    client: TestClient, db_session: Session
) -> None:
    """Та же регрессия, что у `register`/`login`, но у новой ручки правил."""
    user = create_user(db_session, email="owner@example.com")
    organizations_for(db_session, user)
    assert login(client, user.email).status_code == 200

    response = client.post(
        RULES_PATH.replace("{dormitory_id}", "1"),
        content=BROKEN_JSON_BODY,
        headers=BROKEN_JSON_HEADERS,
    )

    assert response.status_code == 400
    assert "400" in documented_statuses(client, RULES_PATH, "post")
