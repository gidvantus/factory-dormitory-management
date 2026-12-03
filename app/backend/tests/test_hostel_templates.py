"""Шаблон «Размещения персонала»: снимок строк и сопоставление связей в новом общежитии.

Проверяется перенос шаблона между общежитиями: снимок источника описывает, откуда
берётся число, а `match_source` находит те же таблицу, столбцы и варианты выбора в
общежитии получателя. Ошибки сопоставления возвращаются `422` с русским текстом, а
`template_rows` не роняет весь шаблон из-за одной битой строки: строка остаётся без
связи, а причина попадает в предупреждения.
"""

from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.hostel_templates import match_source, snapshot_rows, template_rows
from app.models.custom_tab import CustomTab
from app.models.dormitory import Dormitory
from app.models.organization import Organization
from app.models.report import ReportRow
from app.models.table_column import TableColumn
from app.schemas.hostel import HostelReportLink, HostelRow, HostelTableLink, StayDateSource
from app.table_data import snapshot_table


def create_dormitory(db: Session, name: str = "Северное") -> Dormitory:
    # Организация нужна явно: без неё фикстура conftest завела бы её внутри
    # `flush` и получила вложенный flush.
    organization = Organization(name=None, inn=None)
    db.add(organization)
    db.commit()
    dormitory = Dormitory(name=name, client_name="Клиент", organization_id=organization.id)
    db.add(dormitory)
    db.commit()
    db.refresh(dormitory)
    return dormitory


def add_tab(
    db: Session,
    dormitory: Dormitory,
    name: str,
    *,
    parent_id: int | None = None,
    parent_section: str | None = None,
    is_group: bool = False,
) -> CustomTab:
    tab = CustomTab(
        dormitory_id=dormitory.id,
        name=name,
        parent_id=parent_id,
        parent_section=parent_section,
        is_group=is_group,
        table_created=not is_group,
    )
    db.add(tab)
    db.commit()
    db.refresh(tab)
    return tab


def add_column(
    db: Session,
    dormitory: Dormitory,
    table_key: str,
    name: str,
    *,
    kind: str = "text",
    builtin_key: str | None = None,
    options: list[dict[str, Any]] | None = None,
    archived: bool = False,
) -> TableColumn:
    column = TableColumn(
        dormitory_id=dormitory.id,
        table_key=table_key,
        name=name,
        kind=kind,
        builtin_key=builtin_key,
        position=0,
        options=options or [],
        archived=archived,
    )
    db.add(column)
    db.commit()
    db.refresh(column)
    return column


def add_report_row(
    db: Session, dormitory: Dormitory, name: str, metric_key: str | None = None
) -> ReportRow:
    row = ReportRow(dormitory_id=dormitory.id, name=name, metric_key=metric_key, position=0)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def error_status(exc: pytest.ExceptionInfo[HTTPException]) -> int:
    return exc.value.status_code


def test_snapshot_rows_skips_archived_and_describes_table_and_report_sources(
    db_session: Session,
) -> None:
    dormitory = create_dormitory(db_session)
    tab = add_tab(db_session, dormitory, "Список")
    column = add_column(db_session, dormitory, tab.table_key, "ФИО")
    report_row = add_report_row(db_session, dormitory, "Проживает", "residents")

    rows = [
        HostelRow(key="old_row", name="Архивная", archived=True),
        HostelRow(
            key="table_row",
            name="Из таблицы",
            link=HostelTableLink(
                table_key=tab.table_key, column_id=column.id, operator="not_empty"
            ),
        ),
        HostelRow(
            key="report_row",
            name="Из отчёта",
            link=HostelReportLink(table_key="report", row_id=report_row.id),
        ),
    ]

    snapshot = snapshot_rows(db_session, dormitory.id, rows)

    assert [item["row"]["key"] for item in snapshot] == ["table_row", "report_row"]
    table_source = snapshot[0]["source"]
    assert table_source["tab_name"] == "Список"
    assert [item["id"] for item in table_source["columns"]] == [column.id]
    assert snapshot[1]["source"] == {"report_row": "Проживает", "metric": "residents"}


def test_snapshot_rows_snapshots_stay_date_sources(db_session: Session) -> None:
    dormitory = create_dormitory(db_session)
    name_column = add_column(db_session, dormitory, "residents", "ФИО")
    start = add_column(db_session, dormitory, "residents", "Начало", kind="date")
    end = add_column(db_session, dormitory, "residents", "Окончание", kind="date")
    link = HostelTableLink(
        table_key="residents",
        column_id=name_column.id,
        operator="not_empty",
        count_mode="stay",
        scope="hostel",
        stay_start=StayDateSource(table_key="residents", column_id=start.id),
        stay_end=StayDateSource(table_key="residents", column_id=end.id),
    )

    snapshot = snapshot_rows(
        db_session, dormitory.id, [HostelRow(key="stay", name="Проживают", link=link)]
    )

    source = snapshot[0]["source"]
    assert source["rule"]["table_key"] == "residents"
    assert source["stay_start"]["rule"]["column_id"] == start.id
    assert source["stay_end"]["rule"]["column_id"] == end.id


def test_match_source_resolves_custom_chain_and_matches_builtin_key(
    db_session: Session,
) -> None:
    source = create_dormitory(db_session, "Северное")
    destination = create_dormitory(db_session, "Южное")
    source_group = add_tab(db_session, source, "Группа", is_group=True)
    source_tab = add_tab(db_session, source, "Список", parent_id=source_group.id)
    source_column = add_column(
        db_session, source, source_tab.table_key, "Телефон", builtin_key="phone"
    )
    snapshot = snapshot_table(db_session, source.id, source_tab.table_key, {})
    destination_group = add_tab(db_session, destination, "Группа", is_group=True)
    destination_tab = add_tab(db_session, destination, "Список", parent_id=destination_group.id)
    # Имя другое, но builtin_key тот же: сопоставление идёт по ключу, а не по подписи.
    destination_column = add_column(
        db_session, destination, destination_tab.table_key, "Мобильный", builtin_key="phone"
    )

    result = match_source(
        db_session,
        destination.id,
        HostelTableLink(
            table_key=source_tab.table_key, column_id=source_column.id, operator="not_empty"
        ),
        snapshot,
    )

    assert result.table_key == destination_tab.table_key
    assert result.column_id == destination_column.id
    assert result.operator == "not_empty"


def test_match_source_matches_column_by_name_ignoring_case(db_session: Session) -> None:
    source = create_dormitory(db_session, "Северное")
    destination = create_dormitory(db_session, "Южное")
    source_tab = add_tab(db_session, source, "Список")
    source_column = add_column(db_session, source, source_tab.table_key, "Т/н")
    snapshot = snapshot_table(db_session, source.id, source_tab.table_key, {})
    destination_tab = add_tab(db_session, destination, "Список")
    destination_column = add_column(db_session, destination, destination_tab.table_key, "т/н")

    result = match_source(
        db_session,
        destination.id,
        HostelTableLink(
            table_key=source_tab.table_key, column_id=source_column.id, operator="not_empty"
        ),
        snapshot,
    )

    assert result.column_id == destination_column.id


def test_match_source_reports_missing_tab_and_missing_column(db_session: Session) -> None:
    source = create_dormitory(db_session, "Северное")
    destination = create_dormitory(db_session, "Южное")
    source_tab = add_tab(db_session, source, "Список")
    column = add_column(db_session, destination, source_tab.table_key, "Другое имя")

    with pytest.raises(HTTPException) as missing_tab:
        match_source(
            db_session,
            destination.id,
            HostelTableLink(table_key=source_tab.table_key, column_id=1, operator="not_empty"),
            {
                "parent_tabs": [],
                "tab_name": "Нет такой",
                "columns": [],
                "parent_section": None,
                "rule": {},
            },
        )
    assert error_status(missing_tab) == 422
    assert missing_tab.value.detail == "Создайте вкладку «Нет такой» или выберите другую таблицу"

    destination_tab = add_tab(db_session, destination, "Список")
    destination_column = add_column(db_session, destination, destination_tab.table_key, "Имя")
    snapshot = {
        "parent_tabs": [],
        "tab_name": "Список",
        "parent_section": None,
        "rule": {},
        "columns": [
            {
                "id": 77,
                "builtin_key": None,
                "name": "Т/н",
                "kind": "text",
                "options": [],
            }
        ],
    }
    with pytest.raises(HTTPException) as missing_column:
        match_source(
            db_session,
            destination.id,
            HostelTableLink(table_key=source_tab.table_key, column_id=77, operator="not_empty"),
            snapshot,
        )
    assert missing_column.value.detail == "В таблице получателя нет столбца «Т/н»"
    assert column.id != destination_column.id


def test_match_source_remaps_select_value_by_label_and_rejects_lost_option(
    db_session: Session,
) -> None:
    source = create_dormitory(db_session, "Северное")
    destination = create_dormitory(db_session, "Южное")
    source_tab = add_tab(db_session, source, "Список")
    source_column = add_column(
        db_session,
        source,
        source_tab.table_key,
        "Транспорт",
        kind="select",
        options=[{"id": "old", "label": "Автобус", "archived": False}],
    )
    destination_tab = add_tab(db_session, destination, "Список")
    destination_column = add_column(
        db_session,
        destination,
        destination_tab.table_key,
        "Транспорт",
        kind="select",
        options=[
            {"id": "new", "label": "Автобус", "archived": False},
            {"id": "gone", "label": "Поезд", "archived": True},
        ],
    )
    snapshot = snapshot_table(db_session, source.id, source_tab.table_key, {})
    link = HostelTableLink(table_key=source_tab.table_key, column_id=source_column.id, value="old")

    remapped = match_source(db_session, destination.id, link, snapshot)

    assert remapped.value == "new"
    assert remapped.column_id == destination_column.id

    # Вариант с той же подписью, но удалённый в получателе, — не замена.
    with pytest.raises(HTTPException) as lost:
        match_source(
            db_session,
            destination.id,
            link.model_copy(update={"value": "old"}),
            {
                **snapshot,
                "columns": [
                    {
                        "id": source_column.id,
                        "builtin_key": None,
                        "name": "Транспорт",
                        "kind": "select",
                        "options": [{"id": "gone", "label": "Поезд", "archived": False}],
                    }
                ],
            },
        )
    assert lost.value.detail == "Выберите значение столбца «Транспорт» в новом общежитии"


def test_match_source_remaps_date_column(db_session: Session) -> None:
    source = create_dormitory(db_session, "Северное")
    destination = create_dormitory(db_session, "Южное")
    source_tab = add_tab(db_session, source, "Список")
    source_name = add_column(db_session, source, source_tab.table_key, "ФИО")
    source_date = add_column(db_session, source, source_tab.table_key, "Дата заезда", kind="date")
    snapshot = snapshot_table(db_session, source.id, source_tab.table_key, {})
    destination_tab = add_tab(db_session, destination, "Список")
    add_column(db_session, destination, destination_tab.table_key, "ФИО")
    destination_date = add_column(
        db_session, destination, destination_tab.table_key, "Дата заезда", kind="date"
    )

    result = match_source(
        db_session,
        destination.id,
        HostelTableLink(
            table_key=source_tab.table_key,
            column_id=source_name.id,
            operator="not_empty",
            date_column_id=source_date.id,
        ),
        snapshot,
    )

    assert result.date_column_id == destination_date.id


def test_template_rows_keeps_good_links_and_warns_about_broken_ones(
    db_session: Session,
) -> None:
    source = create_dormitory(db_session, "Северное")
    destination = create_dormitory(db_session, "Южное")
    source_group = add_tab(db_session, source, "Список")
    source_column = add_column(db_session, source, source_group.table_key, "ФИО")
    lost_column = add_column(db_session, source, source_group.table_key, "Должность")
    snapshot = snapshot_table(db_session, source.id, source_group.table_key, {})
    destination_tab = add_tab(db_session, destination, "Список")
    destination_column = add_column(db_session, destination, destination_tab.table_key, "ФИО")
    good = HostelRow(
        key="good",
        name="Действующая",
        link=HostelTableLink(
            table_key=source_group.table_key, column_id=source_column.id, operator="not_empty"
        ),
    )
    broken = HostelRow(
        key="broken",
        name="Битая",
        link=HostelTableLink(
            table_key=source_group.table_key, column_id=lost_column.id, operator="not_empty"
        ),
    )

    rows, warnings = template_rows(
        db_session,
        destination.id,
        [
            {"row": good.model_dump(mode="json"), "source": snapshot},
            {"row": broken.model_dump(mode="json"), "source": snapshot},
        ],
    )

    assert [row.key for row in rows] == ["good", "broken"]
    assert isinstance(rows[0].link, HostelTableLink)
    assert rows[0].link is not None and rows[0].link.column_id == destination_column.id
    assert rows[1].link is None
    assert set(warnings) == {"broken"}
    assert warnings["broken"] == "В таблице получателя нет столбца «Должность»"


def test_template_rows_finds_report_row_by_metric_and_by_name(db_session: Session) -> None:
    dormitory = create_dormitory(db_session)
    by_metric = add_report_row(db_session, dormitory, "Проживает", "residents")
    by_name = add_report_row(db_session, dormitory, "Свободных мест")
    stored = [
        {
            "row": HostelRow(
                key="by_metric",
                name="По метрике",
                link=HostelReportLink(table_key="report", row_id=1),
            ).model_dump(mode="json"),
            "source": {"report_row": "Проживает", "metric": "residents"},
        },
        {
            "row": HostelRow(
                key="by_name",
                name="По имени",
                link=HostelReportLink(table_key="report", row_id=1),
            ).model_dump(mode="json"),
            "source": {"report_row": "Свободных мест", "metric": None},
        },
    ]

    rows, warnings = template_rows(db_session, dormitory.id, stored)

    assert warnings == {}
    assert rows[0].link == HostelReportLink(table_key="report", row_id=by_metric.id)
    assert rows[1].link == HostelReportLink(table_key="report", row_id=by_name.id)


def test_template_rows_warns_when_report_row_is_missing(db_session: Session) -> None:
    dormitory = create_dormitory(db_session)

    rows, warnings = template_rows(
        db_session,
        dormitory.id,
        [
            {
                "row": HostelRow(
                    key="missing",
                    name="Пропавшая",
                    link=HostelReportLink(table_key="report", row_id=1),
                ).model_dump(mode="json"),
                "source": {"report_row": "Удалённая строка", "metric": None},
            }
        ],
    )

    assert rows[0].link is None
    assert warnings == {"missing": "В общем отчёте нет строки «Удалённая строка»"}
