"""Сохранение, серверный расчёт, доступ и конфликты настоящих маршрутов конструктора."""

from copy import deepcopy
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.personnel_builder import dependencies, number
from app.report_formula import FormulaError
from app.schemas.personnel_builder import BuilderState, Rule
from tests.conftest import add_colleague, login, sign_in
from tests.test_reports import create_dormitory

BASE = "/api/personnel/builder"


def column(
    id: str, name: str, kind: str = "number", rule: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {"id": id, "name": name, "kind": kind, **({"rule": rule} if rule else {})}


def formula(text: str, refs: dict[str, str]) -> dict[str, Any]:
    return {"mode": "formula", "expression": text, "refs": refs}


def link(source: str, field: str, **values: Any) -> dict[str, Any]:
    return {
        "mode": "link",
        "link": {"sourceId": source, "valueField": field, "operation": "sum", **values},
    }


def table(
    id: str, name: str, columns: list[dict[str, Any]], rows: list[dict[str, Any]]
) -> dict[str, Any]:
    return {"id": id, "name": name, "kind": "table", "columns": columns, "rows": rows}


def state(*tabs: dict[str, Any]) -> dict[str, Any]:
    return {"version": 3, "tabs": list(tabs), "defaultTab": "workspace"}


def payroll() -> dict[str, Any]:
    return state(
        table(
            "work",
            "Работа",
            [
                column("hours", "Часы"),
                column("rate", "Ставка"),
                column(
                    "pay",
                    "Оплата",
                    rule=formula("=([Часы]*[Ставка])+500", {"Часы": "hours", "Ставка": "rate"}),
                ),
            ],
            [{"id": "one", "values": {"hours": "8", "rate": "400"}}],
        )
    )


def test_storage_revision_and_canonical_empty_start(
    client: TestClient, db_session: Session
) -> None:
    assert client.get(BASE).status_code == 401
    sign_in(client, db_session)
    assert client.get(BASE).json() == {"revision": 0, "state": state()}
    data = payroll()
    data["tabs"][0]["columns"][2]["rule"]["displayPercent"] = True
    payload = {"revision": 0, "state": data}
    saved = client.put(BASE, json=payload)
    assert saved.status_code == 200, saved.text
    assert saved.json()["revision"] == 1
    assert saved.json()["state"]["tabs"][0]["columns"][2]["rule"]["displayPercent"] is True
    assert client.get(BASE).json() == saved.json()
    conflict = client.put(BASE, json=payload)
    assert conflict.status_code == 409
    assert client.get(BASE).json() == saved.json()


def test_colleagues_share_builder_with_revision_conflict(
    client: TestClient, db_session: Session
) -> None:
    owner = sign_in(client, db_session)
    assert owner.active_organization_id is not None
    colleague = add_colleague(db_session, owner.active_organization_id)
    first = client.put(BASE, json={"revision": 0, "state": payroll()})
    assert first.status_code == 200, first.text
    assert login(client, colleague.email).status_code == 200
    assert client.get(BASE).json() == first.json()
    changed = payroll()
    changed["tabs"][0]["rows"][0]["values"]["hours"] = "10"
    assert client.put(BASE, json={"revision": 1, "state": changed}).status_code == 200
    assert login(client, owner.email).status_code == 200
    stale = client.put(BASE, json={"revision": 1, "state": payroll()})
    assert stale.status_code == 409
    assert client.get(BASE).json()["state"]["tabs"][0]["rows"][0]["values"]["hours"] == "10"


def test_group_rules_are_templates_and_children_have_independent_sources(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    parent = payroll()["tabs"][0]
    parent["isGroup"] = True
    parent["columns"].append(column("total", "Итог группы", rule=link("tab:work", "hours")))
    child = deepcopy(parent)
    child.update(id="child", name="Расчёт подразделения", parentId="work", isGroup=False)
    child["columns"][-1]["rule"] = link("tab:child", "hours")
    parent["rows"] = []
    data = state(parent, child)
    saved = client.put(BASE, json={"revision": 0, "state": data})
    assert saved.status_code == 200, saved.text
    result = client.post(f"{BASE}/evaluate", json={"state": data, "tabId": "child"})
    assert result.status_code == 200, result.text
    assert result.json()["columns"]["one"] == {"pay": {"value": 3700}, "total": {"value": 8}}


def test_formula_preview_multistep_division_and_rename(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    data = payroll()

    def calculate() -> dict[str, Any]:
        response = client.post(
            f"{BASE}/evaluate",
            json={"state": data, "tabId": "work", "rowId": "one", "columnId": "pay"},
        )
        assert response.status_code == 200, response.text
        return response.json()["cell"]

    assert calculate() == {"value": 3700}
    data["tabs"][0]["columns"][0]["name"] = "Отработано"
    data["tabs"][0]["rows"][0]["values"]["hours"] = "10"
    assert calculate() == {"value": 4500}
    data["tabs"][0]["columns"][2]["rule"] = formula("=1/0", {})
    assert calculate()["error"] == "Деление на ноль"
    data["tabs"][0]["columns"][2]["rule"] = formula("=__import__('os')", {})
    assert client.put(BASE, json={"revision": 0, "state": data}).status_code == 422


def test_relations_aggregate_filter_cycles_and_dependencies(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    rates = table(
        "rates",
        "Ставки",
        [column("amount", "Сумма")],
        [{"id": "a", "values": {"amount": "350"}}, {"id": "b", "values": {"amount": "400"}}],
    )
    work = table(
        "work",
        "Итог",
        [
            column(
                "result",
                "Результат",
                rule=link(
                    "tab:rates",
                    "amount",
                    filters=[{"field": "amount", "operator": "from", "value": "360"}],
                ),
            )
        ],
        [{"id": "one", "values": {}}],
    )
    data = state(rates, work)
    response = client.post(f"{BASE}/evaluate", json={"state": data, "tabId": "work"})
    assert response.status_code == 200, response.text
    assert response.json()["columns"]["one"]["result"] == {"value": 400}
    saved = client.put(BASE, json={"revision": 0, "state": data})
    assert saved.status_code == 200, saved.text
    rates["columns"][0]["archived"] = True
    assert client.put(BASE, json={"revision": 1, "state": data}).status_code == 422
    rates["columns"][0]["archived"] = False
    rates["columns"][0]["rule"] = link("tab:work", "result")
    cycle = client.put(BASE, json={"revision": 1, "state": data})
    assert cycle.status_code == 422 and "Циклическая" in cycle.text


def test_calendar_per_day_and_stable_row_dependencies(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    days = table(
        "days",
        "План и факт",
        [column("name", "Показатель", "text")],
        [
            {
                "id": "plan",
                "name": "План",
                "values": {},
                "dayValues": {"2026-11-01": "8", "2026-11-02": "9"},
            },
            {
                "id": "fact",
                "name": "Факт",
                "values": {},
                "dayValues": {"2026-11-01": "7", "2026-11-02": "11"},
            },
            {
                "id": "delta",
                "name": "Разница",
                "values": {},
                "rule": formula("=[Факт]-[План]", {"Факт": "fact", "План": "plan"}),
            },
        ],
    )
    days["tableOptions"] = {"table_format": "calendar", "period_mode": "month"}
    data = state(days)
    result = client.post(
        f"{BASE}/evaluate",
        json={"state": data, "tabId": "days", "from": "2026-11-01", "to": "2026-11-02"},
    )
    assert result.status_code == 200, result.text
    assert result.json()["days"]["delta"] == {
        "2026-11-01": {"value": -1},
        "2026-11-02": {"value": 2},
    }
    days["rows"] = days["rows"][1:]
    assert client.put(BASE, json={"revision": 0, "state": data}).status_code == 422


def test_organization_isolation_and_foreign_source_denied(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    dorm = create_dormitory(client)
    assert client.put(BASE, json={"revision": 0, "state": payroll()}).status_code == 200
    sign_in(client, db_session, email="another-builder@example.com")
    assert client.get(BASE).json()["state"]["tabs"] == []
    catalog = client.get(f"{BASE}/sources")
    assert catalog.status_code == 200, catalog.text
    assert not any(source["id"].endswith(f":{dorm}") for source in catalog.json()["sources"])
    foreign = state(
        table(
            "foreign",
            "Чужой источник",
            [column("count", "Число", rule=link(f"report:{dorm}", "$value", sourceRowId="1"))],
            [],
        )
    )
    result = client.put(BASE, json={"revision": 0, "state": foreign})
    assert result.status_code == 422 and "недоступен" in result.text


def test_ambiguous_lookup_and_preserved_manual_values(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    data = payroll()
    source = deepcopy(data["tabs"][0])
    source["id"], source["name"] = "source", "Источник"
    source["rows"].append({"id": "two", "values": {"hours": "2", "rate": "100"}})
    data["tabs"].insert(0, source)
    data["tabs"][1]["columns"][2]["rule"] = link("tab:source", "pay", operation="lookup")
    result = client.post(f"{BASE}/evaluate", json={"state": data, "tabId": "work"})
    assert result.status_code == 200, result.text
    assert "найдено 2" in result.json()["columns"]["one"]["pay"]["error"]
    data["tabs"][1]["columns"][0]["archived"] = True
    data["tabs"][1]["columns"][2]["rule"] = formula("=5", {})
    saved = client.put(BASE, json={"revision": 0, "state": data})
    assert saved.status_code == 200, saved.text
    assert saved.json()["state"]["tabs"][1]["rows"][0]["values"]["hours"] == "8"


def rejected(client: TestClient, data: dict[str, Any], fragment: str) -> None:
    response = client.put(BASE, json={"revision": 0, "state": data})
    assert response.status_code == 422, response.text
    assert fragment in response.text


def cell(client: TestClient, data: dict[str, Any], **payload: Any) -> dict[str, Any]:
    response = client.post(f"{BASE}/evaluate", json={"state": data, **payload})
    assert response.status_code == 200, response.text
    return response.json()["cell"]


def test_structure_validation_rejects_bad_tabs(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)

    rejected(
        client,
        state(table("workspace", "Работа", [column("a", "А")], [])),
        "Идентификаторы подвкладок",
    )
    rejected(
        client,
        state(table("t1", "Сотрудники", [column("a", "А")], [])),
        "Названия подвкладок",
    )
    rejected(
        client,
        state(
            table("t1", "Одна", [column("a", "А")], []),
            table("t2", "одна", [column("a", "А")], []),
        ),
        "Названия подвкладок",
    )
    rejected(
        client,
        state(
            table("t1", "Одна ёлка", [column("a", "А")], []),
            table("t2", "одна елка", [column("a", "А")], []),
        ),
        "Названия подвкладок",
    )
    rejected(
        client,
        state(
            table("parent", "Группа", [column("a", "А")], []),
            table("child", "Дочерняя", [column("a", "А")], []),
        )
        | {
            "tabs": [
                {**table("parent", "Группа", [column("a", "А")], []), **{"parentId": None}},
                {**table("child", "Дочерняя", [column("a", "А")], []), "parentId": "parent"},
            ]
        },
        "Вложенная таблица",
    )
    rejected(
        client,
        state(
            {**table("group", "Группа", [], []), "kind": "blocks", "isGroup": True},
        ),
        "Группа должна содержать таблицы",
    )
    rejected(
        client,
        state(
            {
                **table("t1", "Работа", [column("a", "А")], []),
                "criteria": {"dormitory": 999, "days": 7},
            }
        ),
        "Одно из общежитий недоступно",
    )
    rejected(
        client,
        state(table("t1", "Работа", [column("a", "А"), column("a", "Б")], [])),
        "Идентификаторы столбцов и строк",
    )
    rejected(
        client,
        state(table("t1", "Работа", [column("a", ""), column("b", "")], [])),
        "заполните разные названия столбцов",
    )
    rejected(
        client,
        state(table("t1", "Работа", [], [])),
        "заполните разные названия столбцов",
    )
    rejected(
        client,
        state(table("t1", "Работа", [column("a", "  ")], [])),
        "заполните разные названия столбцов",
    )
    rejected(
        client,
        state(
            {
                **table("t1", "Работа", [column("a", "А")], []),
                "tableOptions": {"table_format": "list", "period_mode": "range"},
                "dateColumnId": "ghost",
            }
        ),
        "действующий столбец даты",
    )
    rejected(
        client,
        state(table("t1", "Работа", [column("a", "А")], [{"id": "r", "values": {"ghost": "1"}}])),
        "неизвестный столбец",
    )
    rejected(
        client,
        state(
            table(
                "t1",
                "Работа",
                [column("a", "А", "employee")],
                [{"id": "r", "values": {"a": "unknown-employee"}}],
            )
        ),
        "Сотрудник недоступен",
    )
    rejected(
        client,
        state(
            table(
                "t1",
                "Работа",
                [column("a", "Дата", "date")],
                [{"id": "r", "values": {"a": "31.02.2026"}}],
            )
        ),
        "Проверьте дату ячейки",
    )
    rejected(
        client,
        state(
            table(
                "t1",
                "Работа",
                [column("a", "Статус", "select")],
                [{"id": "r", "values": {"a": "Нет"}}],
            )
        ),
        "Вариант списка не найден",
    )
    rejected(
        client,
        state(
            table(
                "t1",
                "Работа",
                [{**column("a", "А"), "required": True}],
                [{"id": "r", "values": {}}],
            )
        ),
        "Заполните поле",
    )
    rejected(
        client,
        state({**table("t1", "Блоки", [], []), "kind": "blocks"}),
        "рабочий блок",
    )
    rejected(
        client,
        state(
            table(
                "t1",
                "Работа",
                [{**column("a", "Число"), "required": True}],
                [{"id": "r", "values": {"a": "не число"}}],
            )
        ),
        "не является числом",
    )
    rejected(
        client,
        state(table("t1", "Работа", [column("a", "А", rule=formula("=[Б]", {}))], [])),
        "Не найдена ссылка формулы",
    )
    rejected(
        client,
        state(table("t1", "Работа", [column("a", "А", rule=link("tab:ghost", "x"))], [])),
        "Источник связи не найден",
    )
    source = table("src", "Источник", [column("amount", "Сумма")], [])
    rejected(
        client,
        state(source, table("t1", "Работа", [column("a", "А", rule=link("tab:src", "ghost"))], [])),
        "Столбец источника не найден",
    )
    rejected(
        client,
        state(
            source,
            table(
                "t1",
                "Работа",
                [column("a", "А", rule=link("tab:src", "amount", dateField="amount"))],
                [],
            ),
        ),
        "нужен столбец даты",
    )
    rejected(
        client,
        state(
            source,
            table(
                "t1",
                "Работа",
                [
                    column(
                        "a",
                        "А",
                        rule=link(
                            "tab:src",
                            "amount",
                            filters=[{"field": "amount", "operator": "contains", "value": "  "}],
                        ),
                    )
                ],
                [],
            ),
        ),
        "Заполните значения условий связи",
    )
    rejected(
        client,
        state(
            source,
            table(
                "t1",
                "Работа",
                [
                    column(
                        "a",
                        "А",
                        rule=link(
                            "tab:src",
                            "amount",
                            match={"sourceField": "amount", "localColumnId": "ghost"},
                        ),
                    )
                ],
                [],
            ),
        ),
        "Столбец сопоставления не найден",
    )
    calendar = table(
        "cal",
        "Календарь",
        [column("name", "Название", "text")],
        [{"id": "p", "values": {"name": "План"}}],
    )
    calendar["tableOptions"] = {"table_format": "calendar", "period_mode": "month"}
    rejected(
        client,
        state(
            calendar,
            table(
                "t1",
                "Работа",
                [column("a", "А", rule=link("tab:cal", "$value", sourceRowId="ghost"))],
                [],
            ),
        ),
        "Строка источника не найдена",
    )
    rejected(
        client,
        state(
            table("t1", "Работа", [column("a", "А")], []),
            table("t1", "Другая", [column("a", "А")], []),
        ),
        "Идентификаторы подвкладок",
    )
    rejected(
        client,
        state(
            table(
                "t1",
                "Работа",
                [column("a", "А")],
                [{"id": "r", "values": {"a": "1"}}, {"id": "r", "values": {}}],
            )
        ),
        "Идентификаторы столбцов и строк",
    )
    rejected(
        client,
        state(
            table(
                "t1",
                "Работа",
                [column("a", "Флаг", "checkbox")],
                [{"id": "r", "values": {"a": "да"}}],
            )
        ),
        "Для чекбокса требуется логическое значение",
    )
    rejected(
        client,
        state({**table("t1", "Работа", [column("a", "А")], []), "archived": True})
        | {"defaultTab": "t1"},
        "Вкладка для открытия первой",
    )
    rejected(
        client,
        state() | {"defaultTab": "ghost"},
        "Вкладка для открытия первой",
    )


def linked_books() -> dict[str, Any]:
    source = table(
        "src",
        "Источник",
        [
            column("name", "Имя", "text"),
            column("amount", "Сумма"),
            column("flag", "Флаг", "checkbox"),
            column("note", "Заметка", "text"),
            column("blank", "Пусто", "text"),
            column("day", "Дата", "date"),
        ],
        [
            {
                "id": "a",
                "values": {
                    "name": "Иванов Алексей",
                    "amount": "10",
                    "flag": True,
                    "note": "есть",
                    "day": "2026-11-02",
                },
            },
            {
                "id": "b",
                "values": {"name": "Петров", "amount": "20", "flag": False, "day": "2026-11-02"},
            },
        ],
    )
    return state(source)


def test_link_filters_match_checkbox_date_and_empty(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    data = linked_books()
    data["tabs"].append(
        table(
            "out",
            "Итог",
            [
                column("who", "Кто", "text"),
                column(
                    "result",
                    "Результат",
                    rule={
                        "mode": "link",
                        "link": {
                            "sourceId": "tab:src",
                            "valueField": "amount",
                            "operation": "sum",
                            "match": {"sourceField": "name", "localColumnId": "who"},
                            "filters": [
                                {"field": "note", "operator": "not_empty"},
                                {"field": "blank", "operator": "empty"},
                                {"field": "name", "operator": "contains", "value": "иван"},
                            ],
                            "dateField": "day",
                        },
                    },
                ),
                column(
                    "checked",
                    "Отмеченные",
                    rule=link(
                        "tab:src",
                        "amount",
                        filters=[{"field": "flag", "operator": "equals", "value": "Да"}],
                    ),
                ),
            ],
            [{"id": "r", "values": {"who": "иванов алексей"}}],
        )
    )
    response = client.post(
        f"{BASE}/evaluate",
        json={"state": data, "tabId": "out", "from": "2026-11-01", "to": "2026-11-03"},
    )
    assert response.status_code == 200, response.text
    values = response.json()["columns"]["r"]
    # Совпадение по имени, непустая заметка, пустой столбец и дата внутри периода.
    assert values["result"] == {"value": 10}
    # Чекбокс сравнивается с «Да»/«Нет» как с логическим значением.
    assert values["checked"] == {"value": 10}

    outside = client.post(
        f"{BASE}/evaluate",
        json={"state": data, "tabId": "out", "from": "2026-12-01", "to": "2026-12-02"},
    )
    assert outside.status_code == 200, outside.text
    assert outside.json()["columns"]["r"]["result"] == {"value": 0}


def test_link_operations_count_min_max_average_and_empty_modes(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)

    def result(operation: str, empty: str = "zero", value: str = "amount") -> dict[str, Any]:
        local = linked_books()
        local["tabs"].append(
            table(
                "out",
                "Итог",
                [
                    column(
                        "result",
                        "Результат",
                        rule={
                            "mode": "link",
                            "link": {
                                "sourceId": "tab:src",
                                "valueField": value,
                                "operation": operation,
                                "filters": [
                                    {"field": "name", "operator": "contains", "value": "zzz"}
                                ],
                                "empty": empty,
                            },
                        },
                    )
                ],
                [{"id": "r", "values": {}}],
            )
        )
        return cell(client, local, tabId="out", rowId="r", columnId="result")

    assert result("count") == {"value": 0}
    assert result("sum", "error") == {
        "value": None,
        "error": "Подходящих записей не найдено",
    }
    assert result("lookup", "blank") == {"value": ""}
    # Непустое условие на пустом столбце отбрасывает все строки.
    blank_required = linked_books()
    blank_required["tabs"].append(
        table(
            "out",
            "Итог",
            [
                column(
                    "result",
                    "Результат",
                    rule=link(
                        "tab:src",
                        "amount",
                        operation="count",
                        filters=[{"field": "blank", "operator": "not_empty"}],
                    ),
                )
            ],
            [{"id": "r", "values": {}}],
        )
    )
    assert cell(client, blank_required, tabId="out", rowId="r", columnId="result") == {"value": 0}

    sums = linked_books()
    sums["tabs"].append(
        table(
            "out",
            "Итог",
            [
                column("sum", "Сумма", rule=link("tab:src", "amount", operation="sum")),
                column("avg", "Среднее", rule=link("tab:src", "amount", operation="average")),
                column("min", "Минимум", rule=link("tab:src", "amount", operation="min")),
                column("max", "Максимум", rule=link("tab:src", "amount", operation="max")),
                column("rows", "Количество", rule=link("tab:src", "", operation="count")),
            ],
            [{"id": "r", "values": {}}],
        )
    )
    values = client.post(f"{BASE}/evaluate", json={"state": sums, "tabId": "out"}).json()[
        "columns"
    ]["r"]
    assert values["sum"] == {"value": 30}
    assert values["avg"] == {"value": 15}
    assert values["min"] == {"value": 10}
    assert values["max"] == {"value": 20}
    assert values["rows"] == {"value": 2}


def test_calendar_source_row_and_day_values(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    calendar = table(
        "cal",
        "Календарь",
        [column("name", "Название", "text")],
        [
            {
                "id": "p",
                "values": {"name": "План"},
                "dayValues": {"2026-11-01": "8", "2026-11-02": "9"},
            },
            {"id": "f", "values": {"name": "Факт"}},
        ],
    )
    calendar["tableOptions"] = {"table_format": "calendar", "period_mode": "month"}
    data = state(
        calendar,
        table(
            "out",
            "Итог",
            [
                column(
                    "total",
                    "Итого",
                    rule=link("tab:cal", "$value", operation="sum", sourceRowId="p"),
                )
            ],
            [{"id": "r", "values": {}}],
        ),
    )

    result = client.post(
        f"{BASE}/evaluate",
        json={"state": data, "tabId": "out", "from": "2026-11-01", "to": "2026-11-02"},
    )

    assert result.status_code == 200, result.text
    assert result.json()["columns"]["r"]["total"] == {"value": 17}
    catalog = client.get(f"{BASE}/sources").json()
    assert catalog["sources"]


def test_required_and_manual_checks_skip_computed_cells(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    data = state(
        table(
            "t1",
            "Работа",
            [
                column("a", "А", rule=formula("=1", {})),
                {**column("b", "Б", "text"), "required": True},
                column("d", "Дата", "date"),
            ],
            [{"id": "r", "values": {"b": "", "d": ""}}],
        )
    )

    assert client.put(BASE, json={"revision": 0, "state": data}).status_code == 422
    data["tabs"][0]["rows"][0]["values"]["b"] = "есть"
    data["tabs"][0]["rows"][0]["values"]["d"] = "2026-11-02"
    assert client.put(BASE, json={"revision": 0, "state": data}).status_code == 200


def test_lookup_takes_the_only_record(client: TestClient, db_session: Session) -> None:
    sign_in(client, db_session)
    data = linked_books()
    data["tabs"].append(
        table(
            "out",
            "Итог",
            [
                column(
                    "single",
                    "Одно значение",
                    rule=link(
                        "tab:src",
                        "amount",
                        operation="lookup",
                        filters=[{"field": "amount", "operator": "equals", "value": "10"}],
                    ),
                ),
                column(
                    "many",
                    "Несколько",
                    rule=link("tab:src", "amount", operation="lookup"),
                ),
            ],
            [{"id": "r", "values": {}}],
        )
    )

    values = client.post(f"{BASE}/evaluate", json={"state": data, "tabId": "out"}).json()[
        "columns"
    ]["r"]

    assert values["single"] == {"value": "10"}
    assert "найдено 2" in values["many"]["error"]


def test_evaluate_reports_missing_tab_row_and_empty_table(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, db_session)
    data = payroll()
    data["tabs"].append({**table("hidden", "Архивная", [column("a", "А")], []), "archived": True})

    for payload, fragment in [
        ({"tabId": "ghost"}, "Таблица не найдена"),
        ({"tabId": "hidden"}, "Таблица не найдена"),
        ({"tabId": "work", "rowId": "ghost"}, "Запись не найдена"),
    ]:
        response = client.post(f"{BASE}/evaluate", json={"state": data, **payload})
        assert response.status_code == 404, payload
        assert response.json()["detail"] == fragment

    empty = state(table("empty", "Пустая", [column("a", "А")], []))
    response = client.post(
        f"{BASE}/evaluate", json={"state": empty, "tabId": "empty", "columnId": "a"}
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Добавьте запись для проверки"


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, Decimal(0)),
        ("", Decimal(0)),
        (True, Decimal(1)),
        ("Да", Decimal(1)),
        ("Нет", Decimal(0)),
        (" 1,5 ", Decimal("1.5")),
        ("1e3", Decimal("1e3")),
    ],
)
def test_number_parses_cells(value: Any, expected: Decimal) -> None:
    assert number(value) == expected


@pytest.mark.parametrize("value", ["abc", "NaN", "Infinity", "  "])
def test_number_rejects_garbage(value: str) -> None:
    with pytest.raises(FormulaError):
        number(value)


def test_dependencies_of_a_link_list_source_columns_and_rows() -> None:
    link = {
        "sourceId": "tab:source",
        "operation": "sum",
        "valueField": "c1",
        "dateField": "d1",
        "sourceRowId": "r1",
        "match": {"sourceField": "c1", "localColumnId": "local"},
        "filters": [{"field": "c1", "operator": "equals", "value": "1"}],
    }
    builder = BuilderState.model_validate(
        state(
            {
                **table("t1", "Таблица", [column("local", "Ключ")], []),
                "tableOptions": {"table_format": "calendar", "period_mode": "range"},
            },
            {
                **table(
                    "source",
                    "Источник",
                    [column("c1", "Число"), column("d1", "Дата")],
                    [],
                ),
                "tableOptions": {"table_format": "calendar", "period_mode": "range"},
            },
        )
    )
    target = builder.tabs[0]
    tabs = {item.id: item for item in builder.tabs}
    rule = Rule.model_validate({"mode": "link", "link": link})

    assert dependencies(target, "column", rule, tabs) == [
        "t1:column:local",
        "source:column:c1",
        "source:column:d1",
        "source:row:r1",
    ]
    assert dependencies(target, "column", None, tabs) == []
