"""Подстановка карточки сотрудника в поля плана заездов.

Проверяется два слоя: `value_for_field` приводит сырое значение к типу поля и
отбрасывает то, что поле не примет, а `employee_arrival_values` собирает ФИО,
личные и общие значения заезда из карточки, строк-источников и присланной формы.
"""

from datetime import date
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.employee_arrival import employee_arrival_values, value_for_field
from app.models.arrival_plan import ArrivalPlan, ArrivalSettings
from app.models.dormitory import Dormitory
from app.models.organization import Organization
from app.models.personnel import Employee
from app.models.resident import Resident
from app.models.table_column import TableColumn
from app.schemas.arrival_settings import ArrivalField
from app.schemas.personnel import EmployeeArrivalInput


def field(**kwargs: Any) -> ArrivalField:
    data: dict[str, Any] = {"id": "custom", "label": "Поле", "type": "text"}
    data.update(kwargs)
    return ArrivalField.model_validate(data)


def settings(fields: list[dict[str, Any]]) -> ArrivalSettings:
    return ArrivalSettings(
        organization_id=1,
        revision=0,
        settings={
            "fields": [
                {
                    "id": "field",
                    "label": "Поле",
                    "type": "text",
                    "scope": "arrival",
                    "options": [],
                    "required": False,
                    "inForm": True,
                    **item,
                }
                for item in fields
            ],
            "display": {"order": ["names"], "visible": []},
        },
        retired_fields={},
    )


def create_employee(db: Session, **values: Any) -> Employee:
    employee = Employee(**values)
    db.add(employee)
    db.commit()
    db.refresh(employee)
    return employee


def create_dormitory(db: Session) -> Dormitory:
    organization = Organization(name=None, inn=None)
    db.add(organization)
    db.commit()
    dormitory = Dormitory(name="Северное", client_name="Клиент", organization_id=organization.id)
    db.add(dormitory)
    db.commit()
    db.refresh(dormitory)
    return dormitory


def payload(dormitory_id: int, values: dict[str, Any] | None = None) -> EmployeeArrivalInput:
    return EmployeeArrivalInput.model_validate(
        {"dormitory_id": dormitory_id, "date": "2026-11-24", "values": values or {}}
    )


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("  Иван  ", "Иван"),
        (7, "7"),
        (7.5, "7.5"),
        # Текстовое поле булево значение не принимает — оно уходит в `checkbox`.
        (True, None),
        (None, None),
        ("", None),
        ("   ", None),
        (["Иван"], None),
    ],
)
def test_value_for_field_returns_the_raw_scalar_or_none(
    raw: Any, expected: str | bool | None
) -> None:
    assert value_for_field(field(type="text"), raw) == expected


def test_value_for_field_validates_by_type() -> None:
    assert value_for_field(field(type="number"), "12") == "12"
    assert value_for_field(field(type="number"), "nan") is None
    assert value_for_field(field(type="date"), "2026-11-24") == "2026-11-24"
    assert value_for_field(field(type="date"), "24.11.2026") is None
    assert value_for_field(field(type="time"), "09:30") == "09:30"
    assert value_for_field(field(type="time"), "9:30") is None
    # Чекбокс принимает только логическое значение: строка "true" — не отметка.
    assert value_for_field(field(type="checkbox"), True) is True
    assert value_for_field(field(type="checkbox"), "true") is None
    # Текст короче предела.
    assert value_for_field(field(type="text"), "ж" * 1001) is None


def test_value_for_field_maps_select_option_by_label() -> None:
    transport = field(type="select", options=["Автобус", "Поезд"])

    assert value_for_field(transport, "Автобус") == "Автобус"
    # Регистр и лишние пробелы — то же значение.
    assert value_for_field(transport, "  автобус ") == "Автобус"
    # Значения нет среди вариантов — поле остаётся пустым.
    assert value_for_field(transport, "Такси") is None


def test_employee_arrival_values_takes_identity_from_the_card(db_session: Session) -> None:
    dormitory = create_dormitory(db_session)
    employee = create_employee(
        db_session,
        full_name="Семёнов Иван Иванович",
        personnel_number="0007",
        phone="+7 912 000 00 01",
    )
    config = settings(
        [
            {"id": "personnel_number", "label": "Табельный номер", "scope": "person"},
            {"id": "phone", "label": "Телефон", "scope": "person"},
            {"id": "transport", "label": "Транспорт", "type": "select", "options": ["Автобус"]},
        ]
    )

    name, personal, common, missing = employee_arrival_values(
        db_session,
        employee,
        [],
        [dormitory.id],
        payload(dormitory.id, {"transport": "Автобус"}),
        config,
        None,
    )

    assert name == "Семёнов Иван Иванович"
    assert personal == {"personnel_number": "0007", "phone": "+7 912 000 00 01"}
    assert common == {"transport": "Автобус"}
    assert missing == []
    # Поля `comment` в настройках нет: форма устарела, значение не сохраняется молча.
    with pytest.raises(HTTPException) as stale:
        employee_arrival_values(
            db_session,
            employee,
            [],
            [dormitory.id],
            payload(dormitory.id, {"comment": "без поля"}),
            config,
            None,
        )
    assert stale.value.status_code == 422
    assert stale.value.detail == "Поля плана изменились. Откройте действие заново."


def test_employee_arrival_values_reads_source_column_and_select_label(
    db_session: Session,
) -> None:
    dormitory = create_dormitory(db_session)
    employee = create_employee(db_session, full_name="Семёнов Иван")
    column = TableColumn(
        dormitory_id=dormitory.id,
        table_key="residents",
        name="Транспорт",
        kind="select",
        position=0,
        options=[{"id": "bus", "label": "Автобус", "archived": False}],
    )
    db_session.add(column)
    db_session.commit()
    db_session.add(
        Resident(
            dormitory_id=dormitory.id,
            employee_id=employee.id,
            full_name="Семёнов Иван",
            custom_values={str(column.id): "bus"},
        )
    )
    db_session.commit()
    config = settings(
        [{"id": "transport", "label": "Транспорт", "type": "select", "options": ["Автобус"]}]
    )

    _, _, common, missing = employee_arrival_values(
        db_session, employee, [employee.id], [dormitory.id], payload(dormitory.id), config, None
    )

    assert common == {"transport": "Автобус"}
    assert missing == []


def test_employee_arrival_values_keeps_arrival_values_already_in_the_plan(
    db_session: Session,
) -> None:
    dormitory = create_dormitory(db_session)
    employee = create_employee(db_session, full_name="Семёнов Иван")
    column = TableColumn(
        dormitory_id=dormitory.id,
        table_key="residents",
        name="Транспорт",
        kind="text",
        position=0,
        options=[],
    )
    db_session.add(column)
    db_session.commit()
    db_session.add(
        Resident(
            dormitory_id=dormitory.id,
            employee_id=employee.id,
            custom_values={str(column.id): "Поезд"},
        )
    )
    db_session.commit()
    config = settings([{"id": "transport", "label": "Транспорт", "required": True}])
    plan = ArrivalPlan(
        dormitory_id=dormitory.id,
        date=date(2026, 11, 24),
        count=1,
        custom_values={"transport": "Поезд"},
    )

    _, _, common, missing = employee_arrival_values(
        db_session, employee, [employee.id], [dormitory.id], payload(dormitory.id), config, plan
    )

    # Обязательное общее поле уже заполнено в плане — подстановка его не трогает.
    assert common == {"transport": "Поезд"}
    assert missing == []


def test_employee_arrival_values_reports_unfilled_required_fields(
    db_session: Session,
) -> None:
    dormitory = create_dormitory(db_session)
    employee = create_employee(db_session, full_name="Семёнов Иван")
    config = settings(
        [
            {
                "id": "shifts",
                "label": "Кол-во смен",
                "type": "number",
                "scope": "person",
                "required": True,
            },
            {"id": "transfer", "label": "Трансфер заказан", "type": "checkbox", "required": True},
        ]
    )

    _, personal, common, missing = employee_arrival_values(
        db_session, employee, [], [dormitory.id], payload(dormitory.id), config, None
    )

    assert personal == {} and common == {}
    assert [item.id for item in missing] == ["shifts", "transfer"]


def test_employee_arrival_values_requires_full_name(db_session: Session) -> None:
    dormitory = create_dormitory(db_session)
    employee = create_employee(db_session, full_name="   ")

    with pytest.raises(HTTPException) as error:
        employee_arrival_values(
            db_session, employee, [], [dormitory.id], payload(dormitory.id), None, None
        )

    assert error.value.status_code == 422
    assert error.value.detail == "Заполните ФИО в карточке сотрудника"
