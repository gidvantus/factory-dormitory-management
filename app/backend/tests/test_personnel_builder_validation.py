"""Проверка структуры конструктора и разбор чисел — прямые вызовы слоя.

Маршруты покрывают счастливый путь; здесь — ветки отказов `validate_state`,
которые иначе видны только в отчёте покрытия: чужие и повторные идентификаторы,
вложенность, типы ячеек, ссылки и зависимости.
"""

from decimal import Decimal
from typing import Any

import pytest
from fastapi import HTTPException

from app.personnel_builder import dependencies, number, validate_state
from app.report_formula import FormulaError
from app.schemas.personnel_builder import BuilderState, Rule


class Env:
    """Минимальный источник: каталог, реестр сотрудников и доступные общежития."""

    def __init__(self) -> None:
        self.dorms = {1: object(), 2: object()}
        self.personnel = {
            "employees": [{"id": "e1", "member_ids": ["e2"]}],
            "today": "2026-11-02",
        }
        self._catalog = [
            {
                "id": "people",
                "name": "Реестр сотрудников",
                "kind": "people",
                "fields": [
                    {"id": "$employee", "name": "Сотрудник", "kind": "employee"},
                    {"id": "full_name", "name": "ФИО", "kind": "text"},
                ],
            },
            {
                "id": "tab:source",
                "name": "Источник",
                "kind": "table",
                "fields": [
                    {"id": "c1", "name": "Число", "kind": "number"},
                    {"id": "d1", "name": "Дата", "kind": "date"},
                ],
                "rows": [{"id": "r1", "name": "Строка"}],
            },
        ]

    def catalog(self) -> list[dict[str, Any]]:
        return self._catalog

    def records(self, *_args: Any) -> list[dict[str, list[Any]]]:
        return []


def column(column_id: str = "c1", **values: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"id": column_id, "name": "Число", "kind": "number"}
    data.update(values)
    return data


def tab(tab_id: str = "t1", name: str = "Таблица", **values: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": tab_id,
        "name": name,
        "kind": "table",
        "columns": [column()],
        "rows": [{"id": "r1", "values": {"c1": "1"}}],
    }
    data.update(values)
    return data


def build(*tabs: dict[str, Any], default_tab: str = "workspace") -> BuilderState:
    return BuilderState.model_validate(
        {"version": 3, "tabs": list(tabs), "defaultTab": default_tab}
    )


def reject(tabs: list[dict[str, Any]], fragment: str, code: int = 422) -> None:
    with pytest.raises(HTTPException) as error:
        validate_state(build(*tabs), Env())
    assert error.value.status_code == code
    assert fragment in str(error.value.detail)


def test_tab_ids_are_unique_and_do_not_take_builtin_names() -> None:
    reject([tab("t1"), tab("t1", "Другая")], "Идентификаторы подвкладок")
    reject([tab("workspace")], "Идентификаторы подвкладок")


def test_tab_names_are_unique_and_do_not_take_reserved_names() -> None:
    # «ё» и регистр — то же название.
    reject([tab("t1", "Одна ёлка"), tab("t2", "одна елка")], "Названия подвкладок")
    reject([tab("t1", "Сотрудники")], "Названия подвкладок")


def test_nested_table_needs_a_group_of_the_same_level() -> None:
    reject([tab("child", "Дочка", parentId="missing")], "Вложенная таблица")
    reject(
        [tab("parent", "Родитель"), tab("child", "Дочка", parentId="parent")],
        "Вложенная таблица",
    )
    group = tab("group", "Группа", isGroup=True)
    block = tab(
        "blocks",
        "Блоки",
        kind="blocks",
        isGroup=True,
        blocks=[{"id": "b1", "title": "Блок", "kind": "residents", "scope": []}],
    )
    validate_state(build(group, tab("plain", "Обычная")), Env())
    reject([block], "Группа должна содержать таблицы")


def test_scope_must_belong_to_the_organization() -> None:
    reject(
        [tab(criteria={"scope": [999]})],
        "Одно из общежитий недоступно",
    )


def test_column_and_row_ids_are_unique() -> None:
    reject(
        [tab(columns=[column("c1"), column("c1")])],
        "Идентификаторы столбцов и строк",
    )
    reject(
        [tab(rows=[{"id": "r1", "values": {"c1": "1"}}, {"id": "r1", "values": {}}])],
        "Идентификаторы столбцов и строк",
    )


def test_column_titles_are_required_and_unique() -> None:
    reject([tab(columns=[])], "заполните разные названия столбцов")
    reject([tab(columns=[column(name="  ")])], "заполните разные названия столбцов")
    reject(
        [tab(columns=[column("c1", name="Оплата"), column("c2", name="оплата")])],
        "заполните разные названия столбцов",
    )


def test_period_requires_a_real_date_column() -> None:
    reject(
        [
            tab(
                dateColumnId="c1",
                tableOptions={"table_format": "list", "period_mode": "range"},
            )
        ],
        "Выберите действующий столбец даты",
    )


def test_cell_values_are_checked_against_columns_and_types() -> None:
    reject([tab(rows=[{"id": "r1", "values": {"missing": "1"}}])], "неизвестный столбец")
    reject(
        [
            tab(
                columns=[column("c1", kind="employee", name="Сотрудник")],
                rows=[{"id": "r1", "values": {"c1": "foreign"}}],
            )
        ],
        "Сотрудник недоступен",
    )
    reject(
        [tab(columns=[column(kind="checkbox")], rows=[{"id": "r1", "values": {"c1": "да"}}])],
        "Для чекбокса требуется логическое значение",
    )
    with pytest.raises(FormulaError, match="не является числом"):
        validate_state(
            build(tab(rows=[{"id": "r1", "values": {"c1": "не число"}}])),
            Env(),
        )
    reject(
        [
            tab(
                columns=[column(kind="date", name="Дата")],
                rows=[{"id": "r1", "values": {"c1": "2026-13-01"}}],
            )
        ],
        "Проверьте дату ячейки",
    )
    reject(
        [
            tab(
                columns=[column(kind="select", name="Смена", options=["День"])],
                rows=[{"id": "r1", "values": {"c1": "Ночь"}}],
            )
        ],
        "Вариант списка не найден",
    )


def test_required_cell_cannot_be_empty() -> None:
    reject(
        [
            tab(
                columns=[column("c1", name="Оплата", required=True)],
                rows=[{"id": "r1", "values": {"c1": ""}}],
            )
        ],
        "Заполните поле «Оплата»",
    )


def test_blocks_tab_needs_at_least_one_block() -> None:
    reject([tab(kind="blocks")], "Выберите хотя бы один рабочий блок")


def test_formula_references_must_match_the_expression() -> None:
    reject(
        [
            tab(
                columns=[
                    column(
                        "total",
                        name="Итог",
                        rule={"mode": "formula", "expression": "=[Число]", "refs": {}},
                    )
                ],
                rows=[{"id": "r1", "values": {}}],
            )
        ],
        "Не найдена ссылка формулы",
    )


def test_link_rules_are_checked_field_by_field() -> None:
    def linked(**link: Any) -> list[dict[str, Any]]:
        rule = {"mode": "link", "link": {"sourceId": "tab:source", "operation": "sum"}}
        rule["link"].update(link)
        return [
            tab(
                columns=[column("c1", name="Число"), column("total", name="Итог", rule=rule)],
                rows=[{"id": "r1", "values": {"c1": "1"}}],
            ),
            tab(
                "source",
                "Источник",
                columns=[column("c1", name="Число"), column("d1", name="Дата")],
                rows=[{"id": "r1", "values": {}}],
                tableOptions={"table_format": "calendar", "period_mode": "range"},
            ),
        ]

    missing_source = column(
        "total",
        rule={"mode": "link", "link": {"sourceId": "nope", "operation": "count"}},
    )
    reject([tab(columns=[missing_source], rows=[])], "Источник связи не найден")
    reject(linked(valueField="nope"), "Столбец источника не найден")
    reject(linked(valueField="c1", sourceRowId="nope"), "Строка источника не найдена")
    reject(
        linked(
            valueField="c1",
            sourceRowId="r1",
            match={"sourceField": "c1", "localColumnId": "nope"},
        ),
        "Столбец сопоставления не найден",
    )
    reject(
        linked(valueField="c1", sourceRowId="r1", dateField="c1"),
        "Для отбора по дате нужен столбец даты",
    )
    reject(
        linked(
            valueField="c1",
            sourceRowId="r1",
            filters=[{"field": "c1", "operator": "equals", "value": " "}],
        ),
        "Заполните значения условий связи",
    )


def test_cycles_are_reported() -> None:
    tabs = [
        tab(
            columns=[
                column(
                    "a",
                    name="A",
                    rule={"mode": "formula", "expression": "=[B]", "refs": {"B": "b"}},
                ),
                column(
                    "b",
                    name="B",
                    rule={"mode": "formula", "expression": "=[A]", "refs": {"A": "a"}},
                ),
            ],
            rows=[],
        )
    ]
    with pytest.raises(HTTPException) as cycle:
        validate_state(build(*tabs), Env())
    assert cycle.value.status_code == 422
    assert "Циклическая зависимость" in str(cycle.value.detail)


def test_default_tab_must_be_available() -> None:
    with pytest.raises(HTTPException) as unavailable:
        validate_state(build(tab("t1", archived=True), default_tab="t1"), Env())
    assert unavailable.value.status_code == 422
    assert "Вкладка для открытия первой" in str(unavailable.value.detail)
    # Встроенный раздел открывать можно всегда.
    validate_state(build(tab("t1")), Env())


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
    state = build(
        tab(
            columns=[column("local", name="Ключ")],
            rows=[],
            tableOptions={"table_format": "calendar", "period_mode": "range"},
        ),
        tab(
            "source",
            "Источник",
            columns=[column("c1", name="Число"), column("d1", name="Дата")],
            rows=[],
            tableOptions={"table_format": "calendar", "period_mode": "range"},
        ),
    )
    target = state.tabs[0]
    rule = Rule.model_validate({"mode": "link", "link": link})
    tabs = {item.id: item for item in state.tabs}

    assert dependencies(target, "column", rule, tabs) == [
        "t1:column:local",
        "source:column:c1",
        "source:column:d1",
        "source:row:r1",
    ]
    assert dependencies(target, "column", None, tabs) == []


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
