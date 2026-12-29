"""Курирующий комендант общежития: назначение, снятие, права и кандидаты."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory
from app.models.organization import OrganizationMember
from app.models.personnel import Employee
from app.models.role_permission import RolePermission
from app.models.user import User
from tests.conftest import add_colleague, create_user, login, organizations_for, sign_in

PAYLOAD = {"name": "Северное", "client_name": "Стройкомплект"}
CURATOR_LIST_KEYS = {"id", "full_name", "email"}


def _create_dormitory(client: TestClient) -> dict[str, object]:
    response = client.post("/api/dormitories", json=PAYLOAD)
    assert response.status_code == 201, response.text
    return response.json()


def _add_inactive_commandant(db_session: Session, organization_id: int, email: str) -> User:
    user = create_user(db_session, email=email, is_active=False)
    db_session.add(
        OrganizationMember(organization_id=organization_id, user_id=user.id, role="commandant")
    )
    user.active_organization_id = organization_id
    db_session.commit()
    db_session.refresh(user)
    return user


def test_assign_curator_is_shown_in_list_and_details(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session, email="owner@example.com")
    dormitory = _create_dormitory(client)
    assert dormitory["curator"] is None

    commandant = add_colleague(
        db_session, owner.active_organization_id or 0, email="com@example.com", role="commandant"
    )
    response = client.put(
        f"/api/dormitories/{dormitory['id']}/curator", json={"curator_id": commandant.id}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["curator"] == {
        "id": commandant.id,
        "full_name": commandant.full_name,
        "email": "com@example.com",
    }
    assert set(body["curator"]) == CURATOR_LIST_KEYS

    db_session.expire_all()
    stored = db_session.get(Dormitory, dormitory["id"])
    assert stored is not None
    assert stored.curator_id == commandant.id
    assert client.get(f"/api/dormitories/{dormitory['id']}").json()["curator"] == body["curator"]
    assert client.get("/api/dormitories").json()[0]["curator"] == body["curator"]


def test_replace_and_clear_curator(client: TestClient, db_session: Session) -> None:
    owner = sign_in(client, db_session, email="owner@example.com")
    dormitory = _create_dormitory(client)
    first = add_colleague(
        db_session, owner.active_organization_id or 0, email="first@example.com", role="commandant"
    )
    second = add_colleague(
        db_session, owner.active_organization_id or 0, email="second@example.com", role="commandant"
    )
    url = f"/api/dormitories/{dormitory['id']}/curator"

    assert client.put(url, json={"curator_id": first.id}).json()["curator"]["id"] == first.id
    assert client.put(url, json={"curator_id": second.id}).json()["curator"]["id"] == second.id
    cleared = client.put(url, json={"curator_id": None})
    assert cleared.status_code == 200
    assert cleared.json()["curator"] is None
    assert client.get(f"/api/dormitories/{dormitory['id']}").json()["curator"] is None


def test_foreign_organization_and_non_commandant_are_rejected(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session, email="owner@example.com")
    dormitory = _create_dormitory(client)
    url = f"/api/dormitories/{dormitory['id']}/curator"

    # Участник чужой организации.
    stranger = create_user(db_session, email="stranger@example.com")
    organizations_for(db_session, stranger)
    foreign = client.put(url, json={"curator_id": stranger.id})
    assert foreign.status_code == 422
    assert foreign.json()["detail"] == "Выберите коменданта этой организации"

    # Участник своей организации, но не комендант.
    admin = add_colleague(
        db_session, owner.active_organization_id or 0, email="admin@example.com", role="admin"
    )
    wrong_role = client.put(url, json={"curator_id": admin.id})
    assert wrong_role.status_code == 422
    assert wrong_role.json()["detail"] == "Выберите коменданта этой организации"

    # Комендант, ещё не принявший приглашение.
    invited = _add_inactive_commandant(
        db_session, owner.active_organization_id or 0, "invited@example.com"
    )
    assert client.put(url, json={"curator_id": invited.id}).status_code == 422

    # Отказы не назначили никого.
    assert client.get(f"/api/dormitories/{dormitory['id']}").json()["curator"] is None


@pytest.mark.parametrize(
    ("role", "code"),
    [
        ("owner", 200),
        ("admin", 200),
        ("manager", 200),
        ("commandant", 403),
        ("member", 403),
    ],
)
def test_curator_roles(client: TestClient, db_session: Session, role: str, code: int) -> None:
    user = create_user(db_session, email=f"{role}-actor@example.com")
    organization, _ = organizations_for(db_session, user, role=role)
    assert login(client, user.email).status_code == 200
    dormitory = _create_dormitory(client)
    if role == "commandant":
        # Комендант-актор — куратор своего дома: иначе он его не увидит.
        stored = db_session.get(Dormitory, dormitory["id"])
        assert stored is not None
        stored.curator_id = user.id
        db_session.commit()
    commandant = add_colleague(
        db_session, organization.id, email=f"{role}-com@example.com", role="commandant"
    )
    response = client.put(
        f"/api/dormitories/{dormitory['id']}/curator", json={"curator_id": commandant.id}
    )
    assert response.status_code == code
    if code == 403:
        assert response.json()["detail"] == "Недостаточно прав"
        # Назначение не прошло: куратором остался сам актор (для команданта).
        curator = client.get(f"/api/dormitories/{dormitory['id']}").json()["curator"]
        if role == "commandant":
            assert curator is not None
            assert curator["id"] == user.id
        else:
            assert curator is None
    else:
        assert response.json()["curator"]["id"] == commandant.id


def test_role_change_masks_curator_on_read(client: TestClient, db_session: Session) -> None:
    owner = sign_in(client, db_session, email="owner@example.com")
    dormitory = _create_dormitory(client)
    commandant = add_colleague(
        db_session, owner.active_organization_id or 0, email="com@example.com", role="commandant"
    )
    url = f"/api/dormitories/{dormitory['id']}/curator"
    assert client.put(url, json={"curator_id": commandant.id}).status_code == 200

    membership = db_session.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == owner.active_organization_id,
            OrganizationMember.user_id == commandant.id,
        )
    )
    assert membership is not None
    membership.role = "manager"
    db_session.commit()
    db_session.expire_all()

    assert client.get(f"/api/dormitories/{dormitory['id']}").json()["curator"] is None
    assert client.get("/api/dormitories").json()[0]["curator"] is None
    # Ссылка в строке осталась — маска живёт на чтении, а не переписывает данные.
    stored = db_session.get(Dormitory, dormitory["id"])
    assert stored is not None
    assert stored.curator_id == commandant.id


def test_curator_candidates_only_active_commandants_of_organization(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session, email="owner@example.com")
    organization_id = owner.active_organization_id or 0
    dormitory = _create_dormitory(client)

    first = add_colleague(db_session, organization_id, email="a-com@example.com", role="commandant")
    second = add_colleague(
        db_session, organization_id, email="b-com@example.com", role="commandant"
    )
    add_colleague(db_session, organization_id, email="manager@example.com", role="manager")
    _add_inactive_commandant(db_session, organization_id, "invited@example.com")

    outsider = create_user(db_session, email="outsider@example.com")
    other_organization, _ = organizations_for(db_session, outsider)
    add_colleague(db_session, other_organization.id, email="alien@example.com", role="commandant")

    response = client.get(f"/api/dormitories/{dormitory['id']}/curator-candidates")
    assert response.status_code == 200, response.text
    candidates = response.json()
    assert {item["id"] for item in candidates} == {first.id, second.id}
    assert all(item["is_active"] is True for item in candidates)


def test_empty_candidates_and_contract_validation(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session, email="owner@example.com")
    dormitory = _create_dormitory(client)
    base = f"/api/dormitories/{dormitory['id']}"

    assert client.get(f"{base}/curator-candidates").json() == []

    assert client.put(f"{base}/curator", json={}).status_code == 422
    assert client.put(f"{base}/curator", json={"curator_id": 1, "extra": 1}).status_code == 422
    assert client.put(f"{base}/curator", json={"curator_id": 999999}).status_code == 422
    assert (
        client.put("/api/dormitories/999999/curator", json={"curator_id": None}).status_code == 404
    )
    assert client.get("/api/dormitories/999999/curator-candidates").status_code == 404


def test_curator_routes_require_authentication(client: TestClient) -> None:
    assert client.put("/api/dormitories/1/curator", json={"curator_id": None}).status_code == 401
    assert client.get("/api/dormitories/1/curator-candidates").status_code == 401


def test_commandant_sees_only_curated_dormitories(client: TestClient, db_session: Session) -> None:
    owner = sign_in(client, db_session, email="owner@example.com")
    organization_id = owner.active_organization_id or 0
    home = _create_dormitory(client)
    foreign = client.post(
        "/api/dormitories", json={"name": "Южное", "client_name": "Стройкомплект"}
    ).json()
    commandant = add_colleague(
        db_session, organization_id, email="com@example.com", role="commandant"
    )
    assigned = client.put(
        f"/api/dormitories/{home['id']}/curator", json={"curator_id": commandant.id}
    )
    assert assigned.status_code == 200, assigned.text

    # Owner, admin и manager по-прежнему видят всю организацию.
    all_ids = {home["id"], foreign["id"]}
    assert {item["id"] for item in client.get("/api/dormitories").json()} == all_ids
    for colleague_role in ("admin", "manager"):
        colleague = add_colleague(
            db_session,
            organization_id,
            email=f"{colleague_role}@example.com",
            role=colleague_role,
        )
        assert login(client, colleague.email).status_code == 200
        assert {item["id"] for item in client.get("/api/dormitories").json()} == all_ids

    assert login(client, "com@example.com").status_code == 200
    listed = client.get("/api/dormitories")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [home["id"]]
    lookup = client.get("/api/dormitories/lookup")
    assert lookup.status_code == 200
    assert [item["id"] for item in lookup.json()] == [home["id"]]

    own = client.get(f"/api/dormitories/{home['id']}")
    assert own.status_code == 200
    refused = client.get(f"/api/dormitories/{foreign['id']}")
    assert refused.status_code == 404
    assert refused.json() == {"detail": "Общежитие не найдено"}
    # Чужой подпуть прячется тем же гейтом, что и карточка.
    assert client.get(f"/api/dormitories/{foreign['id']}/settings").status_code == 404

    # PATCH у коменданта закрыт раньше принадлежности — гейтом действия (403).
    db_session.add(
        RolePermission(
            organization_id=organization_id,
            role="commandant",
            dormitory_manage_enabled=False,
            hostel_manage_enabled=False,
            table_settings_enabled=False,
        )
    )
    db_session.commit()
    patched = client.patch(f"/api/dormitories/{foreign['id']}", json={"name": "Другое"})
    assert patched.status_code == 403
    assert patched.json() == {"detail": "Нет права на управление общежитием"}


def test_commandant_searches_shared_base_and_cannot_add_occupied_employee(
    client: TestClient, db_session: Session
) -> None:
    from tests.test_personnel import create

    owner = sign_in(client, db_session, email="owner@example.com")
    organization_id = owner.active_organization_id or 0
    home = _create_dormitory(client)
    foreign = client.post(
        "/api/dormitories", json={"name": "Южное", "client_name": "Стройкомплект"}
    ).json()
    home_row = create(client, home["id"], fields={"full_name": "Иванов Иван Иванович", "phone": ""})
    foreign_row = create(
        client, foreign["id"], fields={"full_name": "Петров Пётр Петрович", "phone": ""}
    )
    # Карточка из другого общежития только с историческим оттоком: она свободна.
    free_row = create(
        client,
        foreign["id"],
        table="outflow",
        fields={"full_name": "Сидоров Олег Олегович", "phone": ""},
    )
    # Карточка из «Персонала» без единой строки: её тоже видно и можно привязать.
    unbound_card = client.post(
        "/api/personnel/employees",
        json={"full_name": "Новиков Илья", "personnel_number": "Т-777"},
    ).json()["employee_id"]
    # Карточка чужой организации не показывается никогда.
    stranger = create_user(db_session, email="stranger@example.com")
    foreign_organization, _ = organizations_for(db_session, stranger)
    alien_card = Employee(full_name="Алиен Извне", organization_id=foreign_organization.id)
    db_session.add(alien_card)
    db_session.commit()
    commandant = add_colleague(
        db_session, organization_id, email="com@example.com", role="commandant"
    )
    assert (
        client.put(
            f"/api/dormitories/{home['id']}/curator", json={"curator_id": commandant.id}
        ).status_code
        == 200
    )
    assert login(client, "com@example.com").status_code == 200

    own_lookup = client.get("/api/personnel/lookup", params={"query": "Иванов"})
    assert own_lookup.status_code == 200, own_lookup.text
    assert [item["full_name"] for item in own_lookup.json()["items"]] == ["Иванов Иван Иванович"]
    assert own_lookup.json()["items"][0]["occupied"] is None

    foreign_lookup = client.get(
        "/api/personnel/lookup", params={"query": "Петров", "dormitory_id": home["id"]}
    )
    assert foreign_lookup.status_code == 200, foreign_lookup.text
    [petrov] = foreign_lookup.json()["items"]
    assert petrov["id"] == foreign_row["employee_id"]
    assert petrov["occupied"] == {
        "dormitories": [{"id": foreign["id"], "name": "Южное"}],
        "message": "Сотрудник занят: проживает в общежитии «Южное»",
    }
    without_target = client.get("/api/personnel/lookup", params={"query": "Петров"})
    assert without_target.json()["items"][0]["occupied"] is None

    free_lookup = client.get(
        "/api/personnel/lookup", params={"query": "Сидоров", "dormitory_id": home["id"]}
    )
    assert free_lookup.status_code == 200, free_lookup.text
    assert [item["id"] for item in free_lookup.json()["items"]] == [free_row["employee_id"]]
    assert free_lookup.json()["items"][0]["occupied"] is None

    assert client.get("/api/personnel/lookup", params={"query": "Алиен"}).json()["items"] == []
    assert (
        client.get("/api/personnel/lookup", params={"query": "Новиков"}).json()["items"][0]["id"]
        == unbound_card
    )

    own_check = client.post("/api/personnel/check", json={"full_name": "Иванов Иван Иванович"})
    assert own_check.status_code == 200, own_check.text
    assert [item["id"] for item in own_check.json()["candidates"]] == [home_row["employee_id"]]

    foreign_check = client.post("/api/personnel/check", json={"full_name": "Петров Пётр Петрович"})
    assert foreign_check.status_code == 200, foreign_check.text
    assert [item["id"] for item in foreign_check.json()["candidates"]] == [
        foreign_row["employee_id"]
    ]
    free_check = client.post("/api/personnel/check", json={"full_name": "Сидоров Олег Олегович"})
    assert [item["id"] for item in free_check.json()["candidates"]] == [free_row["employee_id"]]
    unbound_check = client.post("/api/personnel/check", json={"full_name": "Новиков Илья"})
    assert [item["id"] for item in unbound_check.json()["candidates"]] == [unbound_card]
    alien_check = client.post("/api/personnel/check", json={"full_name": "Алиен Извне"})
    assert alien_check.json()["candidates"] == []

    def existing(employee_id: str, full_name: str, token: str) -> dict[str, Any]:
        return {
            "full_name": full_name,
            "mode": "existing",
            "employee_id": employee_id,
            "check_token": token,
        }

    occupied_message = "Сотрудник занят: проживает в общежитии «Южное»"
    foreign_token = foreign_check.json()["check_token"]
    refused = client.post(
        "/api/personnel/records",
        json={
            "dormitory_id": home["id"],
            "table_key": "residents",
            "identity": existing(foreign_row["employee_id"], "Петров Пётр Петрович", foreign_token),
        },
    )
    assert refused.status_code == 409, refused.text
    assert refused.json() == {"detail": occupied_message}
    refused_link = client.post(
        "/api/personnel/link",
        json={
            "dormitory_id": home["id"],
            "table_key": "residents",
            "row_id": home_row["row_id"],
            "identity": existing(foreign_row["employee_id"], "Петров Пётр Петрович", foreign_token),
        },
    )
    assert refused_link.status_code == 409, refused_link.text
    assert refused_link.json() == {"detail": occupied_message}
    refused_row = client.post(
        "/api/personnel/rows",
        json={
            "dormitory_id": home["id"],
            "table_key": "residents",
            "employee_id": foreign_row["employee_id"],
        },
    )
    assert refused_row.status_code == 409, refused_row.text
    assert refused_row.json() == {"detail": occupied_message}

    # Свободная карточка из другого общежития (только исторический отток)
    # привязывается к строке своего дома.
    accepted_row = client.post(
        "/api/personnel/rows",
        json={
            "dormitory_id": home["id"],
            "table_key": "residents",
            "employee_id": free_row["employee_id"],
        },
    )
    assert accepted_row.status_code == 201, accepted_row.text

    # Своя карточка — успех по-прежнему.
    accepted = client.post(
        "/api/personnel/records",
        json={
            "dormitory_id": home["id"],
            "table_key": "residents",
            "identity": existing(
                home_row["employee_id"], "Иванов Иван Иванович", own_check.json()["check_token"]
            ),
        },
    )
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["employee_id"] == home_row["employee_id"]

    # Карточка без строк из «Персонала» проходит.
    unbound = client.post(
        "/api/personnel/records",
        json={
            "dormitory_id": home["id"],
            "table_key": "residents",
            "identity": existing(unbound_card, "Новиков Илья", unbound_check.json()["check_token"]),
        },
    )
    assert unbound.status_code == 201, unbound.text

    # Карточка чужой организации не проходит независимо от известного UUID.
    alien = client.post(
        "/api/personnel/records",
        json={
            "dormitory_id": home["id"],
            "table_key": "residents",
            "identity": existing(alien_card.id, "Алиен Извне", alien_check.json()["check_token"]),
        },
    )
    assert alien.status_code == 404, alien.text
    assert alien.json() == {"detail": "Карточка сотрудника не найдена"}

    # Владелец видит того же сотрудника в проверке по всей организации.
    assert login(client, "owner@example.com").status_code == 200
    visible = client.post("/api/personnel/check", json={"full_name": "Петров Пётр Петрович"})
    assert [item["id"] for item in visible.json()["candidates"]] == [foreign_row["employee_id"]]


def test_commandant_without_curatorship_sees_empty_list(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session, email="owner@example.com")
    dormitory = _create_dormitory(client)
    add_colleague(
        db_session, owner.active_organization_id or 0, email="com@example.com", role="commandant"
    )

    assert login(client, "com@example.com").status_code == 200
    assert client.get("/api/dormitories").json() == []
    assert client.get("/api/dormitories/lookup").json() == []
    # Неназначенный комендант не открывает и карточку дома организации.
    assert client.get(f"/api/dormitories/{dormitory['id']}").status_code == 404
