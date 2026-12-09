"""Устойчивая очередь импорта персонала (#339), устроенная как импорт таблиц."""

import asyncio
import logging
from contextlib import suppress
from time import perf_counter
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from app import audit
from app import db as database
from app.access import require_subscribed_user
from app.api.organization import require_organization_membership
from app.models.personnel_import_job import PersonnelImportJob, PersonnelImportProgress
from app.models.user import User
from app.personnel_import import (
    MAX_BYTES,
    apply_personnel_import,
    read_rows,
)
from app.role_permissions import require_import_user
from app.security import require_active_user

logger = logging.getLogger(__name__)
IMPORT_FAILED = "Не удалось выполнить импорт. Попробуйте загрузить файл снова."


class ImportCancelled(Exception):
    """Запрос отмены прерывает обработку и откатывает строки файла."""


def validate_content(content: bytes) -> None:
    """Проверить файл до постановки в очередь: формат, размер и число строк."""
    if not content or len(content) > MAX_BYTES:
        raise HTTPException(422, "Загрузите непустой файл .xlsx размером до 20 МБ")
    read_rows(content)


def lock_progress(db: Session, job_id: UUID) -> PersonnelImportProgress:
    return db.execute(
        select(PersonnelImportProgress)
        .where(PersonnelImportProgress.job_id == job_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()


def save_progress(db: Session, job_id: UUID, processed: int, total: int) -> bool:
    return db.execute(
        update(PersonnelImportProgress)
        .where(PersonnelImportProgress.job_id == job_id)
        .values(rows_processed=processed, rows_total=total)
        .returning(PersonnelImportProgress.cancel_requested)
    ).scalar_one()


def run_next_personnel_import() -> bool:
    with database.SessionLocal() as db:
        job = db.scalar(
            select(PersonnelImportJob)
            .where(PersonnelImportJob.status == "pending")
            .order_by(PersonnelImportJob.created_at, PersonnelImportJob.id)
            .limit(1)
            .with_for_update(skip_locked=True, key_share=True)
        )
        if job is None:
            return False
        job_id = job.id
        publish_live = db.get_bind().dialect.name == "postgresql"
        initial = db.get(PersonnelImportProgress, job_id)
        assert initial is not None
        cancelled = initial.cancel_requested

        latest_progress: tuple[int, int] | None = None
        next_update = 0.0

        def report_progress(processed: int, total: int) -> None:
            nonlocal latest_progress, next_update
            latest_progress = (processed, total)
            if not publish_live:
                return
            now = perf_counter()
            if now < next_update:
                return
            next_update = now + 1
            try:
                # Служебный коммит публикует счётчик без записи в журнал действий.
                with audit.audit_session() as progress_db, progress_db.begin():
                    requested = save_progress(progress_db, job_id, processed, total)
            except SQLAlchemyError as error:
                logger.warning(
                    "Не удалось обновить прогресс импорта персонала %s (%s)",
                    job_id,
                    type(error).__name__,
                )
            else:
                if requested:
                    raise ImportCancelled

        user = db.get(User, job.actor_id)
        try:
            # Откат savepoint отменяет созданные карточки, оставляя блокировку задания.
            with db.begin_nested():
                if cancelled:
                    raise ImportCancelled
                if user is None or user.active_organization_id != job.organization_id:
                    raise HTTPException(403, "Доступ к организации изменился")
                membership = require_organization_membership(require_active_user(user), db)
                require_import_user(require_subscribed_user(user, db), membership, db)
                outcome = apply_personnel_import(
                    db,
                    job.organization_id,
                    job.content or b"",
                    job.actor_id,
                    on_progress=report_progress,
                )
                # Сервер принимает отмену под той же блокировкой, что и завершение.
                progress = lock_progress(db, job_id)
                if progress.cancel_requested:
                    raise ImportCancelled
            job.status = "completed"
            job.total_rows = outcome.total_rows
            job.created = outcome.created
            job.skipped_existing = outcome.skipped_existing
            job.skipped_duplicate = outcome.skipped_duplicate
            job.errors = outcome.errors
            job.conflicts = outcome.conflicts
            job.report = outcome.report
            if latest_progress is not None:
                progress.rows_processed, progress.rows_total = latest_progress
        except ImportCancelled:
            job.status = "cancelled"
        except OperationalError:
            # Временный сбой БД оставляет задание в очереди после отката транзакции.
            raise
        except HTTPException as error:
            job.status = "failed"
            job.detail = error.detail if isinstance(error.detail, str) else IMPORT_FAILED
        except Exception as error:
            logger.error("Импорт персонала %s не выполнен (%s)", job.id, type(error).__name__)
            job.status = "failed"
            job.detail = IMPORT_FAILED

        # Результат и данные фиксируются вместе. При остановке процесса до коммита
        # PostgreSQL снимет блокировку и вернёт задание в очередь.
        if job.status != "completed":
            progress = lock_progress(db, job_id)
            if progress.cancel_requested:
                job.status, job.detail = "cancelled", None
            progress.rows_processed, progress.rows_total = 0, 0
        job.content = None
        db.commit()
        return True


async def process_personnel_import_queue(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            if await asyncio.to_thread(run_next_personnel_import):
                continue
        except Exception as error:
            logger.error(
                "Не удалось прочитать очередь импорта персонала (%s)", type(error).__name__
            )
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=1)
