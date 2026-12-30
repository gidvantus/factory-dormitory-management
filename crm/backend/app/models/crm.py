"""CRM-карточки физических и юридических лиц организации."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    false,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

# Вид карточки. Перечень собирается из константы: список должен быть записан
# в модели и в миграции `0001_crm_cards` одинаково.
CRM_KINDS = ("individual", "legal_entity")
CRM_KINDS_SQL = ", ".join(f"'{kind}'" for kind in CRM_KINDS)
PHONE_INDEX = "uq_crm_cards_org_phone_individual"
PHONE_INDEX_WHERE = text("kind = 'individual' AND phone_normalized IS NOT NULL")


class CrmCard(Base):
    """Карточка контакта организации: физлицо или юрлицо.

    Принадлежность к организации — единственная граница видимости: список и
    чтение ограничены `organization_id` из подписанного контекста. Внешних
    ключей нет: `organization_id` и `created_by_id` — идентификаторы Домового,
    а таблиц организаций и пользователей в базе CRM нет.
    """

    __tablename__ = "crm_cards"
    __table_args__ = (
        CheckConstraint(f"kind IN ({CRM_KINDS_SQL})", name="ck_crm_cards_kind"),
        Index("ix_crm_cards_organization_created_id", "organization_id", "created_at", "id"),
        Index(
            PHONE_INDEX,
            "organization_id",
            "phone_normalized",
            unique=True,
            postgresql_where=PHONE_INDEX_WHERE,
            sqlite_where=PHONE_INDEX_WHERE,
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    created_by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    inn: Mapped[str | None] = mapped_column(String(12), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    phone_normalized: Mapped[str | None] = mapped_column(String(20), nullable=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    custom_values: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, server_default="{}")
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    is_archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CrmSettings(Base):
    """Единая схема карточек и список дополнительных полей для плиток организации."""

    __tablename__ = "crm_card_settings"
    organization_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    revision: Mapped[int] = mapped_column(Integer)
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    tile_field_ids: Mapped[list[str]] = mapped_column(JSON)


class CrmEvent(Base):
    """Имя автора и название поля сохраняем на момент действия."""

    __tablename__ = "crm_card_events"
    __table_args__ = (Index("ix_crm_card_events_card_id_id", "card_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    card_id: Mapped[int] = mapped_column(ForeignKey("crm_cards.id", ondelete="CASCADE"))
    created_by_id: Mapped[int] = mapped_column(Integer)
    author: Mapped[str] = mapped_column(String(255))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    action: Mapped[str] = mapped_column(String(16))
    field: Mapped[dict[str, str] | None] = mapped_column(JSON, nullable=True)
    before: Mapped[str | None] = mapped_column(Text)
    after: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text)
