"""Атомарные изменения схемы и независимость сохранённых шаблонов."""

from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.table_column import TableColumn
from tests.conftest import sign_in
from tests.test_dormitory_structure import custom, table
from tests.test_reports import create_dormitory


def input_columns(columns):
    return [
        {key: col[key] for key in ("id", "name", "kind", "options", "archived")} for col in columns
    ]


def test_standard_add_row_blocks_only_manual_creation_in_selected_tables(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dormitory_id = create_dormitory(client)
    base = f"/api/dormitories/{dormitory_id}"
    resident = client.post(base + "/residents")
    assert resident.status_code == 201, resident.text
    settings = client.get(base + "/settings").json()
    disabled = dict.fromkeys(
        ("residents", "inflow", "outflow", "advance", "archive", "report"), False
    )
    saved = client.put(
        base + "/settings", json={"revision": settings["revision"], "standard_add_row": disabled}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["revision"] != settings["revision"]
    assert client.get(base).json()["standard_add_row"] == disabled

    identity = {"mode": "new", "full_name": "Иванов Иван", "check_token": "0" * 64}
    attempts = [
        (base + "/residents", None),
        (base + "/inflow", None),
        (
            base + "/inflow/entries",
            {"identity": identity, "month": "2026-10-01", "schema_token": "0" * 64},
        ),
        (base + "/outflow", None),
        (base + "/payments/advance", None),
        (base + "/tables/archive/rows", None),
        (base + "/report/rows", {"name": "Тестовая строка"}),
        (
            "/api/personnel/records",
            {"dormitory_id": dormitory_id, "table_key": "residents", "identity": identity},
        ),
        (
            "/api/personnel/records",
            {"dormitory_id": dormitory_id, "table_key": "outflow", "identity": identity},
        ),
    ]
    for path, body in attempts:
        response = client.post(path, json=body)
        assert response.status_code == 409, (path, response.text)
        assert "Добавление строк отключено" in response.json()["detail"]

    # Запись на выплату из действий проживающего и другая подвкладка работают.
    resident_id = resident.json()["id"]
    edited = client.patch(
        f"{base}/residents/{resident_id}?month=2026-10-01",
        json={"full_name": "Иванов Иван", "personnel_number": "123"},
    )
    assert edited.status_code == 200, edited.text
    assert client.post(f"{base}/residents/{resident_id}/payments/advance").status_code == 201
    assert client.post(base + "/payments/settlement").status_code == 201
    restored = client.put(
        base + "/settings",
        json={"revision": saved.json()["revision"], "standard_add_row": {"residents": True}},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["standard_add_row"] == {**disabled, "residents": True}
    assert client.post(base + "/residents").status_code == 201


def test_delete_empty_row_settings_are_local_versioned_and_limited_to_record_tables(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    first, second = create_dormitory(client), create_dormitory(client, "Южное")
    base = f"/api/dormitories/{first}"
    settings = client.get(base + "/settings").json()
    assert settings["standard_delete_empty_row"] == {}
    saved = client.put(
        base + "/settings",
        json={
            "revision": settings["revision"],
            "standard_delete_empty_row": {"residents": True, "settlement": True},
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["revision"] != settings["revision"]
    assert client.get(base).json()["standard_delete_empty_row"] == {
        "residents": True,
        "settlement": True,
    }
    assert client.get(f"/api/dormitories/{second}").json()["standard_delete_empty_row"] == {}
    stale = client.put(base + "/settings", json={"revision": settings["revision"]})
    assert stale.status_code == 409, stale.text
    rejected = client.put(
        base + "/settings",
        json={
            "revision": saved.json()["revision"],
            "standard_delete_empty_row": {"residents": False, "report": True},
        },
    )
    assert rejected.status_code == 422, rejected.text
    assert client.get(base + "/settings").json()["revision"] == saved.json()["revision"]
    disabled = client.put(
        base + "/settings",
        json={
            "revision": saved.json()["revision"],
            "standard_delete_empty_row": {"residents": False},
        },
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["standard_delete_empty_row"] == {"residents": False, "settlement": True}


@pytest.mark.parametrize(
    ("key", "endpoint"),
    [
        ("residents", "residents"),
        ("inflow", "inflow"),
        ("outflow", "outflow"),
        ("advance", "payments/advance"),
        ("settlement", "payments/settlement"),
        ("archive", "tables/archive/rows"),
    ],
)
def test_standard_period_filter_uses_the_selected_date_before_pagination(
    client: TestClient, db_session: Session, key: str, endpoint: str
) -> None:
    sign_in(client, db_session)
    base = f"/api/dormitories/{create_dormitory(client)}"
    snapshot = client.get(base + "/settings").json()
    columns = input_columns(snapshot["tables"][key])
    columns.extend(
        [
            {"name": "Дата события", "kind": "date", "client_id": -1},
            {"name": "Другая дата", "kind": "date"},
        ]
    )
    selection = {"source": "column", "column_id": -1}
    response = client.put(
        base + "/settings",
        json={
            "revision": snapshot["revision"],
            "tables": [{"key": key, "columns": columns}],
            "standard_period_filters": {key: selection},
        },
    )
    assert response.status_code == 200, response.text
    changed = response.json()
    field = changed["standard_period_filters"][key]
    assert field["column_name"] == "Дата события"
    assert field["column_id"] > 0
    assert client.get(base).json()["period_filters"][key] == field
    another_table = "inflow" if key != "inflow" else "outflow"
    assert (
        changed["standard_period_filters"][another_table]
        == snapshot["standard_period_filters"][another_table]
    )

    url = f"{base}/{endpoint}"
    row_ids = [client.post(url).json()["id"] for _ in range(3)]
    other_date = next(col for col in changed["tables"][key] if col["name"] == "Другая дата")
    for row_id, column_id, value in (
        (row_ids[0], field["column_id"], "2026-10-08"),
        (row_ids[1], field["column_id"], "2026-11-08"),
        (row_ids[1], other_date["id"], "2026-10-10"),
    ):
        cell = f"{base}/tables/{key}/rows/{row_id}/cells/{column_id}"
        assert client.put(cell, json={"value": value}).status_code == 200

    params = {"from": "2026-10-01", "to": "2026-10-31", "page": 1}
    if key == "residents":
        params["month"] = "2026-10-01"
    response = client.get(url, params=params)
    assert response.status_code == 200, response.text
    page = response.json()
    rows_key = "residents" if key == "residents" else "rows"
    assert page["total"] == 1
    assert [row["id"] for row in page[rows_key]] == [row_ids[0]]

    response = client.put(
        base + "/settings",
        json={
            "revision": client.get(base + "/settings").json()["revision"],
            "standard_period_filters": {
                key: {**selection, "column_id": field["column_id"], "include_undated": True}
            },
        },
    )
    assert response.status_code == 200, response.text
    page = client.get(url, params=params).json()
    assert page["total"] == 2
    assert {row["id"] for row in page[rows_key]} == {row_ids[0], row_ids[2]}

    response = client.put(
        base + "/settings",
        json={
            "revision": response.json()["revision"],
            "standard_period_filters": {
                another_table: {**selection, "column_id": field["column_id"]}
            },
        },
    )
    assert response.status_code == 422
    response = client.put(
        base + "/settings",
        json={
            "revision": client.get(base + "/settings").json()["revision"],
            "standard_period_filters": {key: {"source": "none"}},
        },
    )
    assert response.status_code == 200, response.text
    assert client.get(url, params=params).json()["total"] == 3


def test_batch_preserves_values_rejects_stale_revision_and_rolls_back(
    client: TestClient, db_session: Session
):
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    base = f"/api/dormitories/{dorm}"
    row = client.post(base + "/residents").json()
    assert (
        client.patch(
            base + f"/residents/{row['id']}?month=2026-10-01", json={"full_name": "Иванов Иван"}
        ).status_code
        == 200
    )
    snapshot = client.get(base + "/settings").json()
    columns = input_columns(snapshot["tables"]["residents"])
    fullname = next(col for col in columns if col["name"] == "ФИО")
    fullname["name"] = "Сотрудник"
    columns.append({"name": "Договор", "kind": "text", "options": [], "archived": False})
    payload = {
        "revision": snapshot["revision"],
        "tables": [{"key": "residents", "columns": columns}],
    }
    response = client.put(base + "/settings", json=payload)
    assert response.status_code == 200, response.text
    assert (
        client.get(base + "/residents?month=2026-10-01").json()["residents"][0]["id"] == row["id"]
    )
    assert client.put(base + "/settings", json=payload).status_code == 409
    assert (
        client.get(base + "/residents?month=2026-10-01").json()["residents"][0]["full_name"]
        == "Иванов Иван"
    )
    current = response.json()
    payload["revision"] = current["revision"]
    payload["tables"][0]["columns"] = input_columns(current["tables"]["residents"])
    payload["tables"][0]["columns"][0]["name"] = "Не должно сохраниться"
    payload["deleted"] = ["residents"]
    assert client.put(base + "/settings", json=payload).status_code == 409
    assert client.get(base + "/settings").json()["revision"] == current["revision"]


def test_batch_creates_tree_and_tables_together_and_guards_links(
    client: TestClient, db_session: Session
):
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    base = f"/api/dormitories/{dorm}"
    snapshot = client.get(base + "/settings").json()
    response = client.put(
        base + "/settings",
        json={
            "revision": snapshot["revision"],
            "tabs": [
                {"key": "new_child", "name": "Документы", "parent_key": "new_root"},
                {"key": "new_root", "name": "Проверки", "parent_key": "residents"},
            ],
            "tables": [{"key": "new_child", "columns": [{"name": "Дата", "kind": "date"}]}],
        },
    )
    assert response.status_code == 200, response.text
    snapshot = response.json()
    child = next(tab for tab in snapshot["tabs"] if tab["name"] == "Документы")
    col = snapshot["tables"][child["table_key"]][0]
    link = client.post(
        base + "/report/rows",
        json={
            "name": "Проверены",
            "link": {
                "table_key": child["table_key"],
                "column_id": col["id"],
                "operator": "not_empty",
                "value": None,
                "date_column_id": col["id"],
            },
        },
    )
    assert link.status_code == 201, link.text
    snapshot = client.get(base + "/settings").json()
    columns = input_columns(snapshot["tables"][child["table_key"]])
    columns[0]["archived"] = True
    response = client.put(
        base + "/settings",
        json={
            "revision": snapshot["revision"],
            "tables": [{"key": child["table_key"], "columns": columns}],
        },
    )
    assert response.status_code == 409 and "Проверены" in response.text


def test_structure_template_is_frozen_and_remaps_links_without_records(
    client: TestClient, db_session: Session
):
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    base = f"/api/dormitories/{dorm}"
    tab = custom(client, dorm, "Документы", parent_section="residents")
    columns = table(client, dorm, tab)
    status = next(col for col in columns if col["name"] == "Статус")
    day = next(col for col in columns if col["name"] == "Дата")
    rule = {
        "table_key": tab["table_key"],
        "column_id": status["id"],
        "operator": "equals",
        "value": status["options"][0]["id"],
        "date_column_id": day["id"],
    }
    response = client.post(base + "/report/rows", json={"name": "Готовые", "link": rule})
    assert response.status_code == 201, response.text
    settings = client.get(base + "/settings").json()
    start_date = next(
        col for col in settings["tables"]["residents"] if col["builtin_key"] == "shift_start"
    )
    response = client.put(
        base + "/settings",
        json={
            "revision": settings["revision"],
            "standard_period_filters": {
                "residents": {"source": "column", "column_id": start_date["id"]}
            },
            "standard_add_row": {"report": False},
            "standard_delete_empty_row": {"residents": True},
        },
    )
    assert response.status_code == 200, response.text
    client.post(base + "/residents")
    client.post(base + f"/tabs/{tab['id']}/rows")
    saved = client.post(
        "/api/dormitory-templates", json={"dormitory_id": dorm, "name": "Структура"}
    )
    assert saved.status_code == 201, saved.text
    template_id = saved.json()["id"]
    snapshot = client.get(f"/api/dormitory-templates/{template_id}").json()
    original = deepcopy(snapshot)
    changed_source = client.patch(
        base + f"/tables/{tab['table_key']}/columns/{status['id']}",
        json={"name": "Изменён", "kind": "select", "options": status["options"]},
    )
    assert changed_source.status_code == 200, changed_source.text
    assert client.get(f"/api/dormitory-templates/{template_id}").json() == original
    created = client.post(
        "/api/dormitories",
        json={"name": "Копия", "client_name": "Клиент", "structure_template_id": template_id},
    )
    assert created.status_code == 201, created.text
    target_base = f"/api/dormitories/{created.json()['id']}"
    target = client.get(target_base + "/settings").json()
    assert target["standard_add_row"] == {"report": False}
    assert target["standard_delete_empty_row"] == {"residents": True}
    copied = next(item for item in target["tabs"] if item["name"] == "Документы")
    copied_status = next(
        col for col in target["tables"][copied["table_key"]] if col["name"] == "Статус"
    )
    copied_rule = next(row["link"] for row in target["rules"] if row["name"] == "Готовые")
    assert copied_rule["table_key"] == copied["table_key"] != tab["table_key"]
    assert copied_rule["column_id"] == copied_status["id"] != status["id"]
    assert copied_rule["value"] == copied_status["options"][0]["id"] != rule["value"]
    copied_date = next(
        col for col in target["tables"]["residents"] if col["builtin_key"] == "shift_start"
    )
    assert (
        target["standard_period_filters"]["residents"]["column_id"]
        == copied_date["id"]
        != start_date["id"]
    )
    assert client.get(target_base + "/residents?month=2026-10-01").json()["residents"] == []
    assert client.get(target_base + f"/tabs/{copied['id']}/rows").json() == []
    assert client.delete(f"/api/dormitory-templates/{template_id}").status_code == 204
    assert client.get(target_base + "/settings").status_code == 200


def test_partial_template_detaches_subtab_and_rejects_missing_link_source_atomically(
    client: TestClient, db_session: Session
):
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    tab = custom(client, dorm, "Документы", parent_section="residents")
    columns = table(client, dorm, tab)
    day = next(col for col in columns if col["name"] == "Дата")
    base = f"/api/dormitories/{dorm}"
    assert (
        client.post(
            base + "/report/rows",
            json={
                "name": "Документы оформлены",
                "link": {
                    "table_key": tab["table_key"],
                    "column_id": day["id"],
                    "operator": "not_empty",
                    "value": None,
                    "date_column_id": day["id"],
                },
            },
        ).status_code
        == 201
    )
    saved = client.post(
        "/api/dormitory-templates", json={"dormitory_id": dorm, "name": "Выбор"}
    ).json()
    payload = {
        "name": "Копия",
        "client_name": "Клиент",
        "structure_template_id": saved["id"],
        "structure_template_keys": [tab["table_key"]],
    }
    created = client.post("/api/dormitories", json=payload)
    assert created.status_code == 201, created.text
    target = created.json()
    assert target["section_states"]["residents"] == "deleted"
    copied = client.get(f"/api/dormitories/{target['id']}/tabs").json()[0]
    assert copied["parent_id"] is None and copied["parent_section"] is None
    before = client.get("/api/dormitories").json()
    payload["structure_template_keys"] = ["report"]
    response = client.post("/api/dormitories", json=payload)
    assert response.status_code == 422 and "Документы оформлены" in response.text
    assert client.get("/api/dormitories").json() == before


def test_used_by_lists_dependent_columns_in_insertion_order(
    client: TestClient, db_session: Session
) -> None:
    """`used_by` не зависит от порядка столбцов на экране (#310, Б3).

    Снимок читает столбцы общежития одним запросом в порядке `position, id`, а
    раньше `fill_dependencies` шёл по порядку вставки. Порядок названий в
    `used_by` входит в `revision`, поэтому перестановка столбцов на экране не
    должна его менять: зависимые столбцы перечисляются по `id`, как в прежней
    выборке без `ORDER BY`.
    """
    sign_in(client, db_session)
    dormitory_id = create_dormitory(client)
    base = f"/api/dormitories/{dormitory_id}"
    source = custom(client, dormitory_id, "Источник")
    created = client.post(
        f"{base}/tabs/{source['id']}/table",
        json={"columns": [{"name": "Ключ", "kind": "text"}]},
    )
    assert created.status_code == 201, created.text
    source_column = client.get(f"{base}/tables/{source['table_key']}/columns").json()[0]

    target = custom(client, dormitory_id, "Приёмник")
    fill = {
        "mode": "pick",
        "source": source["table_key"],
        "field": str(source_column["id"]),
    }
    created = client.post(
        f"{base}/tabs/{target['id']}/table",
        json={
            "columns": [
                {"name": "Первый", "kind": "text", "fill": fill},
                {"name": "Второй", "kind": "text", "fill": fill},
            ]
        },
    )
    assert created.status_code == 201, created.text
    columns = client.get(f"{base}/tables/{target['table_key']}/columns").json()
    first = next(column for column in columns if column["name"] == "Первый")
    second = next(column for column in columns if column["name"] == "Второй")
    # «Второй» создан позже, значит у него больший `id`; ставим его первым на экране.
    for column, position in ((first, 1), (second, 0)):
        db_session.execute(
            update(TableColumn).where(TableColumn.id == column["id"]).values(position=position)
        )
    db_session.commit()

    settings = client.get(f"{base}/settings").json()
    source_settings = next(
        column
        for column in settings["tables"][source["table_key"]]
        if column["id"] == source_column["id"]
    )
    assert source_settings["used_by"] == ["Ячейки «Первый»", "Ячейки «Второй»"]


def test_table_fill_dependencies_lists_columns_in_insertion_order(
    client: TestClient, db_session: Session
) -> None:
    """`delete_block_reason` заполнения не зависит от порядка на экране (#310, Б1).

    `table_fill_dependencies` собирает имена зависимых столбцов в текст
    `delete_block_reason` вкладки-источника. Раньше их давал один `SELECT` без
    `ORDER BY` (порядок вставки); снимок читает столбцы блоками по таблицам в
    порядке `position, id`. Перестановка столбцов на экране не должна менять
    текст: имена перечисляются по `id`.
    """
    sign_in(client, db_session)
    dormitory_id = create_dormitory(client)
    base = f"/api/dormitories/{dormitory_id}"
    source = custom(client, dormitory_id, "Источник")
    created = client.post(
        f"{base}/tabs/{source['id']}/table",
        json={"columns": [{"name": "Ключ", "kind": "text"}]},
    )
    assert created.status_code == 201, created.text
    source_column = client.get(f"{base}/tables/{source['table_key']}/columns").json()[0]

    fill = {
        "mode": "pick",
        "source": source["table_key"],
        "field": str(source_column["id"]),
    }
    targets = []
    for name in ("Первый", "Второй"):
        target = custom(client, dormitory_id, name)
        created = client.post(
            f"{base}/tabs/{target['id']}/table",
            json={"columns": [{"name": name, "kind": "text", "fill": fill}]},
        )
        assert created.status_code == 201, created.text
        column = client.get(f"{base}/tables/{target['table_key']}/columns").json()[0]
        targets.append((name, column))
    # «Второй» создан позже, значит у него больший `id`; ставим его первым на экране.
    for name, column in targets:
        db_session.execute(
            update(TableColumn)
            .where(TableColumn.id == column["id"])
            .values(position=0 if name == "Второй" else 10)
        )
    db_session.commit()

    metadata = client.get(f"{base}/tabs").json()
    reason = next(item for item in metadata if item["id"] == source["id"])["delete_block_reason"]
    assert reason == "Вкладка используется для заполнения ячеек: Первый, Второй"
