"""Правила страницы персонала: разбор значений, поля и условия по столбцам.

Модуль — перенос клиентских правил отбора, поэтому проверяется по одному правилу:
сравнение значений всеми операторами, значения поля у человека в пределах области,
условия табличных столбцов (одна строка на таблицу) и условия блоков.
"""

from typing import Any

from app.personnel_page import (
    ColumnRule,
    ListCriteria,
    ListField,
    add_days,
    block_criteria,
    column_predicate,
    employee_field_values,
    has_active_column_rules,
    list_fields,
    matches_values,
    normalize,
    number,
    scalar,
    source_values,
)


def column(
    identifier: int = 1,
    *,
    dormitory_id: int = 1,
    table_key: str = "residents",
    builtin_key: str | None = None,
    name: str = "Поле",
    kind: str = "text",
    options: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": identifier,
        "dormitory_id": dormitory_id,
        "table_key": table_key,
        "builtin_key": builtin_key,
        "name": name,
        "kind": kind,
        "options": options or [],
    }


def person(**patch: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "employee-1",
        "full_name": "Иванов Иван",
        "personnel_number": "7",
        "phone": "+7 912 000 00 01",
        "variants": {},
        "current": [],
        "sources": [],
    }
    data.update(patch)
    return data


def test_normalize_ignores_case_yo_and_extra_spaces() -> None:
    assert normalize("  Ёлкин   Пётр ") == "елкин петр"
    assert normalize("ИВАНОВ") == "иванов"
    assert normalize("") == ""


def test_scalar_converts_booleans_numbers_and_rejects_other_types() -> None:
    assert scalar(True) == "Да"
    assert scalar(False) == "Нет"
    assert scalar(5.0) == "5"
    assert scalar(5.5) == "5.5"
    assert scalar(7) == "7"
    assert scalar("  текст ") == "текст"
    assert scalar(None) == ""
    assert scalar(["текст"]) == ""


def test_number_accepts_comma_and_rejects_infinity_and_text() -> None:
    assert number("1,5") == 1.5
    assert number("2") == 2.0
    assert number("abc") is None
    assert number("inf") is None


def test_add_days_crosses_month_and_year_and_keeps_broken_date() -> None:
    assert add_days("2026-12-31", 1) == "2027-01-01"
    assert add_days("2026-01-31", 1) == "2026-02-01"
    assert add_days("2028-02-28", 1) == "2028-02-29"
    assert add_days("2026-01-01T10:30", 2) == "2026-01-03"
    assert add_days("не дата", 1) == "не дата"


def test_list_fields_takes_only_columns_of_the_allowed_dormitories() -> None:
    fields = list_fields(
        [
            column(1, dormitory_id=1, builtin_key="phone", name="Телефон"),
            column(2, dormitory_id=1, name="  Должность ", kind="select"),
            column(3, dormitory_id=2, builtin_key="phone", name="Телефон"),
        ],
        ListCriteria(),
    )

    assert "residence_status" in fields and fields["residence_status"].kind == "select"
    phone = fields["source:residents:phone:text"]
    # Один и тот же столбец двух общежитий области — одно поле с двумя колонками.
    assert [item["id"] for item in phone.columns] == [1, 3]
    position = fields["source:residents:должность:select"]
    assert position.id == "source:residents:должность:select"
    assert fields["full_name"].table is None

    # Общежитие вне области отбрасывается на входе.
    scoped = list_fields(
        [
            column(1, dormitory_id=1, builtin_key="phone"),
            column(3, dormitory_id=2, builtin_key="phone"),
        ],
        ListCriteria(scope=(1,)),
    )
    assert [item["id"] for item in scoped["source:residents:phone:text"].columns] == [1]


def test_source_values_reads_builtin_and_custom_cells_and_maps_select_labels() -> None:
    field = ListField(
        "source:residents:Статус:select",
        "select",
        "residents",
        (
            column(
                1,
                builtin_key="status",
                name="Статус",
                kind="select",
                options=[{"id": "s1", "label": "Активен", "archived": False}],
            ),
            column(
                2,
                name="Статус",
                kind="select",
                options=[{"id": "s2", "label": "Отпуск", "archived": False}],
            ),
            column(3, dormitory_id=2, name="Статус", kind="select"),
        ),
    )
    source = {
        "dormitory_id": 1,
        "table_key": "residents",
        "values": {"status": "s1", "custom_values": {"2": "s2"}},
    }

    assert source_values(field, source) == ["Активен", "Отпуск"]


def test_employee_field_values_covers_standard_and_table_fields() -> None:
    dormitories = [{"id": 1, "name": "Северное"}]
    criteria = ListCriteria(scope=(1,))
    source = {"dormitory_id": 1, "table_key": "residents", "values": {"shift_start": "2026-11-01"}}
    person_row = person(
        current=[source],
        sources=[source],
        variants={"full_name": ["Иванов И.", "Иванов Иван Иванович"]},
    )

    assert employee_field_values(
        person_row, ListField("residence_status", "select"), dormitories, criteria
    ) == ["Проживает"]
    assert employee_field_values(
        person_row, ListField("dormitory", "select"), dormitories, criteria
    ) == ["Северное"]
    assert employee_field_values(
        person_row, ListField("full_name", "text"), dormitories, criteria
    ) == ["Иванов Иван", "Иванов И.", "Иванов Иван Иванович"]
    assert employee_field_values(
        person_row, ListField("shift_start", "date"), dormitories, criteria
    ) == ["2026-11-01"]
    empty = person(current=[], sources=[])
    assert employee_field_values(
        empty, ListField("residence_status", "select"), dormitories, criteria
    ) == ["Вне общежитий"]
    # Столбец таблицы читается только из строк своей таблицы и области.
    table_field = ListField("source:residents:Статус:text", "text", "residents", (column(1),))
    other = {"dormitory_id": 2, "table_key": "residents", "values": {"custom_values": {"1": "x"}}}
    assert (
        employee_field_values(
            person(current=[other], sources=[other]), table_field, dormitories, criteria
        )
        == []
    )


def test_matches_values_supports_every_operator() -> None:
    text = ListField("full_name", "text")
    rank = ListField("source:residents:rank:number", "number", "residents", (column(1),))
    phone = ListField("phone", "text")

    assert matches_values(["Иванов Иван"], ColumnRule("full_name", "contains", "иван"), text)
    assert not matches_values(["Иванов Иван"], ColumnRule("full_name", "contains", "петров"), text)
    assert matches_values(["Иванов Иван"], ColumnRule("full_name", "equals", "иванов иван"), text)
    assert matches_values(["Иванов Иван"], ColumnRule("full_name", "from", "з"), text)
    assert matches_values(["Иванов Иван"], ColumnRule("full_name", "to", "я"), text)
    assert matches_values([], ColumnRule("full_name", "empty"), text)
    assert not matches_values(["Иванов"], ColumnRule("full_name", "empty"), text)
    assert matches_values(["Иванов"], ColumnRule("full_name", "filled"), text)
    assert matches_values(["5"], ColumnRule("rank", "equals", "5,0"), rank)
    assert matches_values(["5"], ColumnRule("rank", "from", "4"), rank)
    assert matches_values(["5"], ColumnRule("rank", "to", "6"), rank)
    # Нечисловое значение числового столбца условие не выполняет.
    assert not matches_values(["пять"], ColumnRule("rank", "equals", "5"), rank)
    # Телефон ищется по цифрам: ввод «+7 912» находит записанный номер.
    assert matches_values(["+7 912 000 00 01"], ColumnRule("phone", "contains", "+7 912"), phone)


def test_column_predicate_filters_standard_and_table_fields() -> None:
    columns = [
        column(1, builtin_key="status", name="Статус"),
        column(2, name="Комментарий"),
    ]
    dormitories = [{"id": 1, "name": "Северное"}]
    source = {
        "dormitory_id": 1,
        "table_key": "residents",
        "values": {"status": "готов", "custom_values": {"2": "ночная"}},
    }
    criteria = ListCriteria(
        scope=(1,),
        column_filters=(
            ColumnRule("dormitory", "contains", "север"),
            ColumnRule("source:residents:status:text", "equals", "готов"),
        ),
    )

    predicate = column_predicate(criteria, columns, dormitories)

    assert predicate(person(current=[source], sources=[source]))
    # Условие по несуществующему полю отбрасывает строку целиком.
    unknown = column_predicate(
        ListCriteria(column_filters=(ColumnRule("нет-такого", "filled"),)), columns, dormitories
    )
    assert not unknown(person(current=[source], sources=[source]))
    # Условие по столбцу таблицы требует строку именно этой таблицы.
    wrong_table = ListCriteria(
        column_filters=(ColumnRule("source:residents:status:text", "filled"),)
    )
    other = {**source, "table_key": "inflow"}
    assert not column_predicate(wrong_table, columns, dormitories)(
        person(current=[source], sources=[other])
    )
    # Условие по стандартному полю без совпадения отбрасывает строку.
    not_matching = ListCriteria(column_filters=(ColumnRule("dormitory", "equals", "южное"),))
    assert not column_predicate(not_matching, columns, dormitories)(
        person(current=[source], sources=[source])
    )


def test_has_active_column_rules_ignores_empty_value_conditions() -> None:
    assert not has_active_column_rules(ListCriteria())
    assert not has_active_column_rules(
        ListCriteria(column_filters=(ColumnRule("full_name", "equals", "   "),))
    )
    assert has_active_column_rules(ListCriteria(column_filters=(ColumnRule("full_name", "empty"),)))
    assert has_active_column_rules(
        ListCriteria(column_filters=(ColumnRule("full_name", "contains", "иван"),))
    )


def test_block_criteria_builds_saved_and_default_lists() -> None:
    saved = {
        "id": "list-1",
        "filter": "ending",
        "scope": [1, 2],
        "days": 9,
        "period": {"from": "2026-11-01", "to": "2026-11-30"},
        "query": "иван",
        "column_filters": [{"field": "full_name", "operator": "contains", "value": "ив"}],
    }
    criteria, missing = block_criteria(
        {"kind": "saved", "saved_list_id": "list-1", "scope": [], "days": 5},
        None,
        [saved],
    )

    assert missing is False
    assert criteria.filter == "ending"
    assert criteria.scope == (1, 2)
    assert criteria.days == 9
    assert criteria.period == ("2026-11-01", "2026-11-30")
    assert criteria.query == "иван"
    assert criteria.column_filters == (ColumnRule("full_name", "contains", "ив"),)

    lost, lost_missing = block_criteria(
        {"kind": "saved", "saved_list_id": "удалённый", "scope": [], "days": 4},
        7,
        [],
    )
    assert lost_missing is True
    assert lost.filter == "all" and lost.dormitory == 7 and lost.days == 4
    assert lost.period is None

    residents, _ = block_criteria({"kind": "residents", "scope": [3], "days": 5}, None, [])
    assert residents.filter == "current" and residents.scope == (3,)
    contacts, _ = block_criteria({"kind": "contacts", "scope": [], "days": 5}, None, [])
    assert contacts.filter == "current" and contacts.scope == ()
    plans, _ = block_criteria({"kind": "plans", "scope": [], "days": 7}, 2, [])
    assert plans.filter == "ending" and plans.dormitory == 2 and plans.days == 7


def test_allowed_and_scoped_follow_the_area() -> None:
    assert not ListCriteria().allowed(None)
    assert ListCriteria().allowed(1)
    assert not ListCriteria(dormitory=2).allowed(1)
    assert ListCriteria(scope=(1, 3)).allowed(3)
    assert not ListCriteria(scope=(1, 3)).allowed(2)
    assert not ListCriteria().scoped
    assert ListCriteria(dormitory=1).scoped
    assert ListCriteria(scope=(1,)).scoped
