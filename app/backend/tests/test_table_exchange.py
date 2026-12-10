"""Обмен таблиц общежитий: импорт отключён (#350), экспорт работает."""

from collections.abc import Callable
from io import BytesIO
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.custom_tab import CustomTabEntry
from app.models.dormitory import Dormitory
from app.models.dormitory_history import DormitoryDataEvent
from app.models.table_import_job import TableImportJob, TableImportProgress
from app.table_import_queue import cancel_unfinished_imports
from tests.conftest import sign_in
from tests.test_reports import create_dormitory


def edit_file(content: bytes, edit: Callable[[Worksheet], None]) -> bytes:
    workbook = load_workbook(BytesIO(content))
    edit(workbook["Данные"])
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def filled(client: TestClient, path: str, rows: list[list[Any]], query: str = "") -> bytes:
    response = client.get(path + "/template" + query)
    assert response.status_code == 200, response.text

    def fill(sheet: Worksheet) -> None:
        for row_index, values in enumerate(rows, 2):
            for col_index, value in enumerate(values, 1):
                sheet.cell(row_index, col_index, value)

    return edit_file(response.content, fill)


def upload(client: TestClient, path: str, content: bytes, query: str = "") -> Any:
    return client.post(
        path + "/import" + query,
        files={
            "file": (
                "Отпуск.xlsx",
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )


def setup(client: TestClient, db: Session, **options: Any) -> tuple[int, dict[str, Any], str]:
    sign_in(client, db)
    dorm = create_dormitory(client)
    tab = client.post(
        f"/api/dormitories/{dorm}/tabs", json={"name": "Отпуск", "options": options}
    ).json()
    if not tab["table_created"]:
        response = client.post(
            f"/api/dormitories/{dorm}/tabs/{tab['id']}/table",
            json={
                "columns": [
                    {"name": "ФИО", "kind": "text"},
                    {"name": "Дата отпуска", "kind": "date"},
                ]
            },
        )
        assert response.status_code == 201, response.text
        tab = response.json()
    return dorm, tab, f"/api/dormitories/{dorm}/data-transfer/{tab['table_key']}"


def workbook_rows(content: bytes) -> list[list[Any]]:
    workbook = load_workbook(BytesIO(content), data_only=False)
    result = [list(row) for row in workbook["Данные"].iter_rows(values_only=True)]
    workbook.close()
    return result


def test_import_and_template_are_forbidden_for_every_table(
    client: TestClient, db_session: Session
) -> None:
    dorm, _tab, path = setup(client, db_session)
    xlsx = b"not really a workbook"
    for table_key in ("residents", "inflow", "outflow", "advance", "settlement", "archive"):
        base = f"/api/dormitories/{dorm}/data-transfer/{table_key}"
        assert client.get(base + "/template").status_code == 403
        assert (
            client.post(
                base + "/import",
                files={
                    "file": (
                        "t.xlsx",
                        xlsx,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                base + "/import/jobs",
                headers={"Idempotency-Key": str(uuid4())},
                files={
                    "file": (
                        "t.xlsx",
                        xlsx,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            ).status_code
            == 403
        )
    assert client.get(path + "/template").status_code == 403
    assert (
        client.post(
            path + "/import/jobs",
            headers={"Idempotency-Key": str(uuid4())},
            files={
                "file": (
                    "t.xlsx",
                    xlsx,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        ).status_code
        == 403
    )


def test_import_job_status_and_cancel_are_forbidden(
    client: TestClient, db_session: Session
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    job_id = uuid4()
    assert client.get(f"{path}/import/jobs/{job_id}").status_code == 403
    assert client.post(f"{path}/import/jobs/{job_id}/cancel").status_code == 403


def test_import_does_not_add_rows(client: TestClient, db_session: Session) -> None:
    _dorm, _tab, path = setup(client, db_session)
    response = client.post(
        path + "/import",
        files={
            "file": (
                "t.xlsx",
                b"data",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert response.status_code == 403
    assert not list(db_session.scalars(select(CustomTabEntry)))


def test_export_still_contains_all_rows(client: TestClient, db_session: Session) -> None:
    _dorm, tab, path = setup(client, db_session)
    columns = client.get(f"/api/dormitories/{_dorm}/tables/{tab['table_key']}/columns").json()
    db_session.add_all(
        [
            CustomTabEntry(
                dormitory_id=_dorm,
                tab_id=tab["id"],
                custom_values={
                    str(columns[0]["id"]): "Иванов",
                    str(columns[1]["id"]): "2026-11-03",
                },
            ),
            CustomTabEntry(
                dormitory_id=_dorm,
                tab_id=tab["id"],
                custom_values={
                    str(columns[0]["id"]): "Петров",
                    str(columns[1]["id"]): "2026-11-04",
                },
            ),
        ]
    )
    db_session.commit()
    exported = client.get(path + "/export?from=2026-01-01&to=2026-01-31")
    assert exported.status_code == 200, exported.text
    assert workbook_rows(exported.content) == [
        ["ФИО", "Дата отпуска"],
        ["Иванов", "2026-11-03"],
        ["Петров", "2026-11-04"],
    ]
    assert "no-store" in exported.headers["cache-control"]


def test_export_does_not_turn_user_text_into_excel_formula(
    client: TestClient, db_session: Session
) -> None:
    dorm, tab, path = setup(client, db_session)
    columns = client.get(f"/api/dormitories/{dorm}/tables/{tab['table_key']}/columns").json()
    db_session.add(
        CustomTabEntry(
            dormitory_id=dorm,
            tab_id=tab["id"],
            custom_values={str(columns[0]["id"]): "=1+1", str(columns[1]["id"]): "2026-11-03"},
        )
    )
    db_session.commit()
    workbook = load_workbook(BytesIO(client.get(path + "/export").content))
    assert workbook["Данные"]["A2"].value == "=1+1"
    assert workbook["Данные"]["A2"].data_type == "s"
    workbook.close()


def test_residents_export_uses_card_name(client: TestClient, db_session: Session) -> None:
    dorm, _tab, _path = setup(client, db_session)
    created = client.post(
        "/api/personnel/employees",
        json={"full_name": "Сидоров Сидор", "personnel_number": "Т-350"},
    )
    assert created.status_code == 201, created.text
    employee_id = created.json()["employee_id"]
    row = client.post(
        "/api/personnel/rows",
        json={
            "dormitory_id": dorm,
            "table_key": "residents",
            "employee_id": employee_id,
            "values": {"shift_start": "2026-11-01", "shift_end": "2026-11-30"},
        },
    )
    assert row.status_code == 201, row.text
    exported = client.get(
        f"/api/dormitories/{dorm}/data-transfer/residents/export?from=2026-01-01&to=2026-01-31"
    )
    assert exported.status_code == 200, exported.text
    rows = workbook_rows(exported.content)
    assert "Сидоров Сидор" in [cell for row in rows[1:] for cell in row if cell]


def test_history_export_still_works(client: TestClient, db_session: Session) -> None:
    dorm, _source, _path = setup(client, db_session)
    archive = client.post(
        f"/api/dormitories/{dorm}/tabs", json={"name": "История", "kind": "archive"}
    ).json()
    source_columns = client.get(
        f"/api/dormitories/{dorm}/tables/{_source['table_key']}/columns"
    ).json()
    created = client.post(
        "/api/personnel/employees",
        json={"full_name": "Иванов Иван", "personnel_number": "Т-351"},
    )
    assert created.status_code == 201, created.text
    row = CustomTabEntry(
        dormitory_id=dorm,
        tab_id=_source["id"],
        employee_id=created.json()["employee_id"],
        custom_values={str(source_columns[0]["id"]): "Иванов"},
    )
    db_session.add(row)
    dormitory = db_session.get(Dormitory, dorm)
    assert dormitory is not None
    db_session.add(
        DormitoryDataEvent(
            dormitory_id=dorm,
            organization_id=dormitory.organization_id,
            actor_id=1,
            actor_name="Тест",
            action="Добавлена запись",
        )
    )
    db_session.commit()
    history_path = f"/api/dormitories/{dorm}/data-transfer/{archive['table_key']}"
    assert client.get(history_path + "/template").status_code == 403
    exported = client.get(history_path + "/export")
    assert exported.status_code == 200, exported.text
    rows = workbook_rows(exported.content)
    assert rows[0] == ["Дата", "Действие", "Автор"] and len(rows) > 1


def test_export_flag_still_blocks_export(client: TestClient, db_session: Session) -> None:
    _dorm, _tab, path = setup(client, db_session, export_enabled=False)
    assert client.get(path + "/export").status_code == 409


def test_export_renders_scalar_types_and_select_labels(
    client: TestClient, db_session: Session
) -> None:
    dorm, tab, path = setup(client, db_session)
    columns_path = f"/api/dormitories/{dorm}/tables/{tab['table_key']}/columns"
    number = client.post(columns_path, json={"name": "Сумма", "kind": "number"}).json()
    flag = client.post(columns_path, json={"name": "Допуск", "kind": "checkbox"}).json()
    pick = client.post(
        columns_path,
        json={
            "name": "Отдел",
            "kind": "select",
            "options": [{"label": "Цех"}],
        },
    ).json()
    columns = client.get(columns_path).json()
    by_name = {column["name"]: column for column in columns}
    option_id = pick["options"][0]["id"]
    db_session.add(
        CustomTabEntry(
            dormitory_id=dorm,
            tab_id=tab["id"],
            custom_values={
                str(by_name["ФИО"]["id"]): "Иванов",
                str(by_name["Дата отпуска"]["id"]): "2026-11-03",
                str(number["id"]): 42,
                str(flag["id"]): True,
                str(pick["id"]): option_id,
            },
        )
    )
    db_session.commit()
    exported = client.get(path + "/export?from=2026-01-01&to=2026-01-31")
    assert exported.status_code == 200, exported.text
    rows = workbook_rows(exported.content)
    header = rows[0]
    row = rows[1]
    assert row[header.index("Сумма")] == "42"
    assert row[header.index("Допуск")] == "Да"
    assert row[header.index("Отдел")] == "Цех"
    assert row[header.index("Дата отпуска")] == "2026-11-03"


def test_unfinished_imports_are_cancelled(client: TestClient, db_session: Session) -> None:
    dorm, tab, _path = setup(client, db_session)
    job = TableImportJob(
        id=uuid4(),
        dormitory_id=dorm,
        table_key=tab["table_key"],
        actor_id=1,
        organization_id=1,
        impersonated=False,
        from_date=None,
        to_date=None,
        checksum="x" * 64,
        content=b"data",
        progress=TableImportProgress(rows_processed=1, rows_total=2),
    )
    db_session.add(job)
    db_session.commit()
    assert cancel_unfinished_imports() == 1
    db_session.expire_all()
    stored = db_session.get(TableImportJob, job.id)
    assert stored is not None and stored.status == "cancelled" and stored.content is None
    progress = db_session.get(TableImportProgress, job.id)
    assert progress is not None and progress.rows_processed == 0


def test_custom_tab_import_flag_is_ignored(client: TestClient, db_session: Session) -> None:
    _dorm, _tab, path = setup(client, db_session, import_enabled=True)
    assert client.get(path + "/template").status_code == 403
    assert (
        client.post(
            path + "/import/jobs",
            headers={"Idempotency-Key": str(uuid4())},
            files={
                "file": (
                    "t.xlsx",
                    b"x",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        ).status_code
        == 403
    )
