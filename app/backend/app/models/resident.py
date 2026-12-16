"""Проживающие в общежитии."""

from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.table_column import CustomValuesMixin


class Resident(CustomValuesMixin, Base):
    __tablename__ = "residents"
    # Как в PostgreSQL, закрытый период сохраняет свой ID в истории после удаления строки.
    __table_args__ = ({"sqlite_autoincrement": True},)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[str | None] = mapped_column(ForeignKey("employees.id"), index=True)
    dormitory_id: Mapped[int] = mapped_column(
        ForeignKey("dormitories.id", ondelete="CASCADE"), index=True
    )
    gender: Mapped[str | None] = mapped_column(String(64), active_history=True)
    personnel_number: Mapped[str | None] = mapped_column(String(40))
    full_name: Mapped[str | None] = mapped_column(String(255))
    hostel_id: Mapped[int | None] = mapped_column(
        ForeignKey("hostels.id", ondelete="SET NULL"), index=True, active_history=True
    )
    shift_start: Mapped[date | None] = mapped_column(Date)
    shift_count: Mapped[int | None] = mapped_column(Integer)
    shift_end: Mapped[date | None] = mapped_column(Date)
    phone: Mapped[str | None] = mapped_column(String(30))
    medical_book: Mapped[str | None] = mapped_column(String(12))
    notes: Mapped[str | None] = mapped_column(Text)
    history_started_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ResidentHistory(Base):
    """Завершённый период в общежитии или хостеле."""

    __tablename__ = "resident_history"
    __table_args__ = (
        CheckConstraint("starts_on < ends_on", name="ck_resident_history_dates"),
        Index("ix_resident_history_dormitory_dates", "dormitory_id", "ends_on", "starts_on"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dormitory_id: Mapped[int] = mapped_column(ForeignKey("dormitories.id", ondelete="CASCADE"))
    resident_id: Mapped[int] = mapped_column(Integer, index=True)
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    full_name: Mapped[str | None] = mapped_column(Text)
    personnel_number: Mapped[str | None] = mapped_column(String(40))
    hostel_name: Mapped[str | None] = mapped_column(String(255))
