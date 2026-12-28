"""CRM-карточки физических и юридических лиц организации."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    false,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

# Вид карточки. Перечень собирается из константы: список должен быть записан
# в модели и в миграции `0102_crm_cards` одинаково.
CRM_KINDS = ("individual", "legal_entity")
CRM_KINDS_SQL = ", ".join(f"'{kind}'" for kind in CRM_KINDS)


class CrmCard(Base):
    """Карточка контакта организации: физлицо или юрлицо.

    Принадлежность к организации — единственная граница видимости: список и
    чтение ограничены `organization_id` организации из сессии. Автор хранится
    ссылкой с `ON DELETE SET NULL`, чтобы удаление пользователя не уносило
    карточку организации.
    """

    __tablename__ = "crm_cards"
    __table_args__ = (
        CheckConstraint(f"kind IN ({CRM_KINDS_SQL})", name="ck_crm_cards_kind"),
        Index("ix_crm_cards_organization_created_id", "organization_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    inn: Mapped[str | None] = mapped_column(String(12), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    is_archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
