"""Устойчивая очередь импорта: отмена, отказы доступа и остановка воркера.

Проверяются ветки, которые не видны из обычного счастливого пути: прогресс
отвечает, просят ли отмену; отменённое задание не пишет строк; изменившийся
доступ переводит задание в `failed` с понятной причиной; временный сбой базы
оставляет задание в очереди; воркер останавливается по событию и не падает от
ошибки чтения очереди.
"""

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import table_import_queue
from app.models.dormitory import Dormitory
from app.models.organization import Organization, OrganizationMember
from app.models.role_permission import RolePermission
from app.models.table_import_job import TableImportJob, TableImportProgress
from app.table_import_queue import (
    ImportResult,
    process_import_queue,
    run_next_import,
    save_progress,
)
from tests.test_table_exchange import filled, setup


def enqueue(client: TestClient, path: str, content: bytes, job_id: UUID) -> None:
    response = client.post(
        path + "/import/jobs",
        headers={"Idempotency-Key": str(job_id)},
        files={"file": ("Отпуск.xlsx", content)},
    )
    assert response.status_code == 202, response.text


def job_of(db: Session, job_id: UUID) -> TableImportJob:
    job = db.get(TableImportJob, job_id, populate_existing=True)
    assert job is not None
    return job


def request_cancel(db: Session, job_id: UUID) -> None:
    db.execute(
        update(TableImportProgress)
        .where(TableImportProgress.job_id == job_id)
        .values(cancel_requested=True)
    )
    db.commit()


def test_save_progress_returns_the_cancel_flag_and_keeps_the_counters(
    client: TestClient, db_session: Session
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    job_id = uuid4()
    enqueue(client, path, filled(client, path, [["Первый", None]]), job_id)

    assert save_progress(db_session, job_id, 3, 10) is False
    db_session.commit()
    progress = db_session.get(TableImportProgress, job_id, populate_existing=True)
    assert progress is not None
    assert (progress.rows_processed, progress.rows_total) == (3, 10)

    request_cancel(db_session, job_id)
    assert save_progress(db_session, job_id, 4, 10) is True


def test_cancelled_job_writes_no_rows_and_marks_the_job(
    client: TestClient, db_session: Session
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    job_id = uuid4()
    enqueue(client, path, filled(client, path, [["Первый", None]]), job_id)
    request_cancel(db_session, job_id)

    assert run_next_import() is True

    job = job_of(db_session, job_id)
    assert job.status == "cancelled"
    assert job.detail is None
    assert job.content is None
    progress = db_session.get(TableImportProgress, job_id, populate_existing=True)
    assert progress is not None and (progress.rows_processed, progress.rows_total) == (0, 0)
    rows = client.get(f"/api/dormitories/{job.dormitory_id}/tabs/{job.table_key[7:]}/rows")
    assert rows.json() == []


def test_unknown_actor_fails_the_job_with_the_access_reason(
    client: TestClient, db_session: Session
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    job_id = uuid4()
    enqueue(client, path, filled(client, path, [["Первый", None]]), job_id)
    db_session.execute(
        update(TableImportJob).where(TableImportJob.id == job_id).values(actor_id=999_999)
    )
    db_session.commit()

    assert run_next_import() is True

    job = job_of(db_session, job_id)
    assert job.status == "failed"
    assert job.detail == "Доступ к организации изменился"


def test_dormitory_moved_to_another_organization_fails_the_job(
    client: TestClient, db_session: Session
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    job_id = uuid4()
    enqueue(client, path, filled(client, path, [["Первый", None]]), job_id)
    job = job_of(db_session, job_id)
    foreign = Organization(name=None, inn=None)
    db_session.add(foreign)
    db_session.commit()
    stored = db_session.get(Dormitory, job.dormitory_id)
    assert stored is not None
    stored.organization_id = foreign.id
    db_session.commit()

    assert run_next_import() is True

    job = job_of(db_session, job_id)
    assert job.status == "failed"
    assert job.detail == "Доступ к общежитию изменился"


def test_cancel_requested_during_the_import_rolls_the_rows_back(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    job_id = uuid4()
    enqueue(client, path, filled(client, path, [["Первый", None]]), job_id)
    original = table_import_queue.apply_table_import

    def cancel_while_importing(*args: Any, **kwargs: Any) -> Any:
        db = args[0]
        db.execute(
            update(TableImportProgress)
            .where(TableImportProgress.job_id == job_id)
            .values(cancel_requested=True)
        )
        return original(*args, **kwargs)

    monkeypatch.setattr(table_import_queue, "apply_table_import", cancel_while_importing)

    assert run_next_import() is True

    job = job_of(db_session, job_id)
    assert job.status == "cancelled"
    assert job.content is None


def test_role_without_dormitories_section_fails_the_job(
    client: TestClient, db_session: Session
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    job_id = uuid4()
    enqueue(client, path, filled(client, path, [["Первый", None]]), job_id)
    job = job_of(db_session, job_id)
    membership = db_session.scalar(
        select(OrganizationMember).where(OrganizationMember.user_id == job.actor_id)
    )
    assert membership is not None
    membership.role = "manager"
    # Импорт у роли разрешён, а раздел «Общежития» — нет: отказ приходит именно
    # из проверки раздела, а не из проверки права на импорт.
    db_session.add(
        RolePermission(
            role="manager", import_enabled=True, export_enabled=True, dormitories_enabled=False
        )
    )
    db_session.commit()

    assert run_next_import() is True

    job = job_of(db_session, job_id)
    assert job.status == "failed"
    assert job.detail == "Доступ к разделу «Общежития» отключён"


def test_empty_template_fails_the_job_with_the_reason(
    client: TestClient, db_session: Session
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    template = client.get(path + "/template")
    assert template.status_code == 200
    job_id = uuid4()
    enqueue(client, path, template.content, job_id)

    assert run_next_import() is True

    job = job_of(db_session, job_id)
    assert job.status == "failed"
    assert job.detail == "В шаблоне нет заполненных данных для импорта"


def test_temporary_database_error_leaves_the_job_pending(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    job_id = uuid4()
    enqueue(client, path, filled(client, path, [["Первый", None]]), job_id)

    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise OperationalError("SELECT 1", {}, Exception("база недоступна"))

    monkeypatch.setattr(table_import_queue, "apply_table_import", fail)

    with pytest.raises(OperationalError):
        run_next_import()

    job = job_of(db_session, job_id)
    assert job.status == "pending"
    assert job.content is not None


def test_http_error_inside_the_import_is_stored_verbatim(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    job_id = uuid4()
    enqueue(client, path, filled(client, path, [["Первый", None]]), job_id)

    def reject(*_args: Any, **_kwargs: Any) -> Any:
        raise HTTPException(422, "Строка 2: проверка из теста")

    monkeypatch.setattr(table_import_queue, "apply_table_import", reject)

    assert run_next_import() is True

    job = job_of(db_session, job_id)
    assert job.status == "failed"
    assert job.detail == "Строка 2: проверка из теста"


def test_non_string_error_detail_falls_back_to_the_generic_text(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    job_id = uuid4()
    enqueue(client, path, filled(client, path, [["Первый", None]]), job_id)

    def reject(*_args: Any, **_kwargs: Any) -> Any:
        raise HTTPException(422, [{"loc": ("body",), "msg": "словарь"}])

    monkeypatch.setattr(table_import_queue, "apply_table_import", reject)

    assert run_next_import() is True

    job = job_of(db_session, job_id)
    assert job.status == "failed"
    assert job.detail == "Не удалось выполнить импорт. Попробуйте загрузить файл снова."


def test_successful_import_result_is_stored_on_the_job(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dorm, _tab, path = setup(client, db_session)
    job_id = uuid4()
    enqueue(client, path, filled(client, path, [["Первый", None]]), job_id)

    def accepted(*_args: Any, **_kwargs: Any) -> Any:
        return ImportResult(rows_added=5, cells_added=2), []

    monkeypatch.setattr(table_import_queue, "apply_table_import", accepted)

    assert run_next_import() is True

    job = job_of(db_session, job_id)
    assert job.status == "completed"
    assert (job.rows_added, job.cells_added) == (5, 2)


def test_process_import_queue_stops_on_the_event(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    stop = asyncio.Event()

    def take_next() -> bool:
        calls.append(1)
        # Остановку ставит сам мок после второго круга: тест не зависит от
        # настенных 50 мс и не падает, если второй поток не успел стартовать.
        if len(calls) == 2:
            stop.set()
        # Первое задание обработано, очередь пуста: цикл идёт на следующий круг.
        return len(calls) == 1

    monkeypatch.setattr(table_import_queue, "run_next_import", take_next)

    async def run() -> None:
        await process_import_queue(stop)

    asyncio.run(run())

    assert len(calls) >= 2


def test_process_import_queue_survives_a_queue_read_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []

    def broken() -> bool:
        calls.append(1)
        raise RuntimeError("очередь недоступна")

    monkeypatch.setattr(table_import_queue, "run_next_import", broken)

    async def run() -> None:
        stop = asyncio.Event()
        asyncio.get_running_loop().call_later(0.05, stop.set)
        await process_import_queue(stop)

    asyncio.run(run())

    assert calls
