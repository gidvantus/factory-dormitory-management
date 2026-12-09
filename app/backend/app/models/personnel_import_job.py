"""Очередь импорта персонала с отчётом о проблемных строках (#339)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, LargeBinary, String, false, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

ImportStatus = Literal["pending", "completed", "failed", "cancelled"]


class PersonnelImportJob(Base):
    __tablename__ = "personnel_import_jobs"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    actor_id: Mapped[int] = mapped_column()
    organization_id: Mapped[int] = mapped_column()
    impersonated: Mapped[bool] = mapped_column(Boolean)
    filename: Mapped[str | None] = mapped_column(String(255))
    checksum: Mapped[str] = mapped_column(String(64))
    content: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    status: Mapped[ImportStatus] = mapped_column(String(16), default="pending")
    detail: Mapped[str | None] = mapped_column()
    total_rows: Mapped[int] = mapped_column(default=0)
    created: Mapped[int] = mapped_column(default=0)
    skipped_existing: Mapped[int] = mapped_column(default=0)
    skipped_duplicate: Mapped[int] = mapped_column(default=0)
    errors: Mapped[int] = mapped_column(default=0)
    conflicts: Mapped[int] = mapped_column(default=0)
    # Строки отчёта: номер строки, ФИО, номер, телефон, причина и ссылка на карточку.
    report: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    progress: Mapped[PersonnelImportProgress | None] = relationship()

    @property
    def cancel_requested(self) -> bool:
        progress = self.progress
        return self.status == "pending" and progress is not None and progress.cancel_requested


class PersonnelImportProgress(Base):
    __tablename__ = "personnel_import_progress"

    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("personnel_import_jobs.id", ondelete="CASCADE"), primary_key=True
    )
    rows_processed: Mapped[int] = mapped_column()
    rows_total: Mapped[int] = mapped_column()
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
