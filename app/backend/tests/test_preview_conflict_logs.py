"""Серверные WARNING-логи 409 на preview-эндпоинтах удаления и отмены заселения."""

import logging
import re
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.table_column import TableColumn
from app.personnel import event as record_event
from tests.test_inflow_entry import form, payload, settle, setup

LOG_PREFIX = "preview conflict "


def preview_warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if record.levelno == logging.WARNING and record.getMessage().startswith(LOG_PREFIX)
    ]


def code_of(message: str) -> str:
    match = re.search(r"code=(\S+)", message)
    assert match, message
    return match.group(1)


def create_inflow(client: TestClient, dormitory: int) -> int:
    result = client.post(
        f"/api/dormitories/{dormitory}/inflow/entries",
        json=payload(client, form(client, dormitory), {"full_name": "Иванов Иван"}),
    )
    assert result.status_code == 201, result.text
    return result.json()["id"]


def test_deletion_preview_logs_hidden_inflow_section(
    client: TestClient, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    dormitory, _ = setup(client, db_session)
    row_id = create_inflow(client, dormitory)
    dorm = db_session.get(Dormitory, dormitory)
    assert dorm is not None
    dorm.section_states = {"inflow": "hidden"}
    db_session.commit()

    with caplog.at_level(logging.WARNING, logger="app.api.table_columns"):
        response = client.get(
            f"/api/dormitories/{dormitory}/tables/inflow/rows/{row_id}/deletion/preview"
        )

    assert response.status_code == 409, response.text
    warnings = preview_warnings(caplog)
    assert len(warnings) == 1, caplog.text
    message = warnings[0].getMessage()
    assert message.startswith("preview conflict endpoint=deletion_preview")
    assert f"dormitory_id={dormitory}" in message
    assert "table=inflow" in message
    assert f"row_id={row_id}" in message
    assert "code=deletion.table_not_writable" in message
    assert response.json()["detail"] in message


def test_deletion_preview_logs_archived_delete_column(
    client: TestClient, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    dormitory, _ = setup(client, db_session)
    form(client, dormitory)
    row_id = create_inflow(client, dormitory)
    db_session.execute(
        update(TableColumn)
        .where(
            TableColumn.dormitory_id == dormitory,
            TableColumn.table_key == "inflow",
            TableColumn.builtin_key == "action_delete",
        )
        .values(archived=True)
    )
    db_session.commit()

    with caplog.at_level(logging.WARNING, logger="app.api.table_columns"):
        response = client.get(
            f"/api/dormitories/{dormitory}/tables/inflow/rows/{row_id}/deletion/preview"
        )

    assert response.status_code == 409, response.text
    warnings = preview_warnings(caplog)
    assert len(warnings) == 1, caplog.text
    message = warnings[0].getMessage()
    assert message.startswith("preview conflict endpoint=deletion_preview")
    assert "code=deletion.disabled_column" in message
    assert response.json()["detail"] == "Включите «Удалить строку» в настройках таблицы"
    assert response.json()["detail"] in message


def test_closed_settlement_branches_have_distinct_logged_codes(
    client: TestClient, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    dormitory, _ = setup(client, db_session)
    base = f"/api/dormitories/{dormitory}"
    inflow_id = create_inflow(client, dormitory)
    resident_id = settle(client, dormitory, inflow_id)["row_id"]
    assert client.delete(f"{base}/residents/{resident_id}").status_code == 204

    with caplog.at_level(logging.WARNING, logger="app.api.inflow"):
        first = client.post(f"{base}/inflow/{inflow_id}/settlement/cancel/preview")
        db_session.execute(
            update(PersonnelInflow).where(PersonnelInflow.id == inflow_id).values(employee_id=None)
        )
        db_session.commit()
        second = client.post(f"{base}/inflow/{inflow_id}/settlement/cancel/preview")

    assert first.status_code == 409, first.text
    assert second.status_code == 409, second.text
    warnings = preview_warnings(caplog)
    assert len(warnings) == 2, caplog.text
    messages = [record.getMessage() for record in warnings]
    assert all(
        message.startswith("preview conflict endpoint=settlement_cancel_preview")
        for message in messages
    )
    assert all(f"dormitory_id={dormitory}" in message for message in messages)
    assert all("table=inflow" in message for message in messages)
    assert all(f"row_id={inflow_id}" in message for message in messages)
    assert all(first.json()["detail"] in message for message in messages)
    codes = {code_of(message) for message in messages}
    assert len(codes) == 2, codes
    assert all(code.startswith("settlement.closed.") for code in codes), codes


def test_deletion_preview_logs_ambiguous_departure(
    client: TestClient, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    dormitory, _ = setup(client, db_session)
    base = f"/api/dormitories/{dormitory}"
    inflow_id = create_inflow(client, dormitory)
    resident_id = settle(client, dormitory, inflow_id)["row_id"]
    assert client.delete(f"{base}/residents/{resident_id}").status_code == 204
    inflow = db_session.get(PersonnelInflow, inflow_id)
    assert inflow is not None and inflow.employee_id is not None

    outflow = PersonnelOutflow(
        dormitory_id=dormitory,
        employee_id=None,
        departure_date=date(2026, 10, 22),
        evicted_at=datetime(2026, 10, 23, tzinfo=UTC),
    )
    db_session.add(outflow)
    db_session.flush()
    record_event(
        db_session,
        inflow.employee_id,
        "outflow",
        "Сотрудник выселен",
        None,
        dormitory_id=dormitory,
        source_table="outflow",
        source_id=outflow.id,
        snapshot={"source_resident_id": resident_id},
        happened_on=date(2026, 10, 22),
    )
    db_session.commit()

    with caplog.at_level(logging.WARNING, logger="app.api.table_columns"):
        response = client.get(f"{base}/tables/inflow/rows/{inflow_id}/deletion/preview")

    assert response.status_code == 409, response.text
    warnings = preview_warnings(caplog)
    assert len(warnings) == 1, caplog.text
    message = warnings[0].getMessage()
    assert message.startswith("preview conflict endpoint=deletion_preview")
    assert f"dormitory_id={dormitory}" in message
    assert "table=inflow" in message
    assert f"row_id={inflow_id}" in message
    assert "code=deletion.departure_ambiguous" in message
    detail = "Не удалось однозначно определить проживание, связанное с этой записью оттока"
    assert response.json()["detail"] == detail
    assert detail in message


def test_successful_previews_do_not_log_warnings(
    client: TestClient, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    dormitory, _ = setup(client, db_session)
    base = f"/api/dormitories/{dormitory}"
    inflow_id = create_inflow(client, dormitory)
    resident_id = settle(client, dormitory, inflow_id)["row_id"]

    with caplog.at_level(logging.WARNING):
        deletion = client.get(f"{base}/tables/residents/rows/{resident_id}/deletion/preview")
        cancellation = client.post(f"{base}/inflow/{inflow_id}/settlement/cancel/preview")

    assert deletion.status_code == 200, deletion.text
    assert cancellation.status_code == 200, cancellation.text
    assert preview_warnings(caplog) == []
