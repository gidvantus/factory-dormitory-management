"""CRM-карточки физических и юридических лиц организации."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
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
            "uq_crm_cards_org_phone_individual",
            "organization_id",
            "phone_normalized",
            unique=True,
            postgresql_where=text("kind = 'individual' AND phone_normalized IS NOT NULL"),
            sqlite_where=text("kind = 'individual' AND phone_normalized IS NOT NULL"),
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
    status_id: Mapped[int | None] = mapped_column(
        ForeignKey("crm_statuses.id", ondelete="SET NULL"), nullable=True, index=True
    )
    responsible_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    responsible_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    is_archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CrmStatus(Base):
    """Настраиваемый статус лида организации."""

    __tablename__ = "crm_statuses"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_crm_statuses_organization_name"),
        Index("ix_crm_statuses_organization_id", "organization_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class CrmFunnel(Base):
    """Воронка продаж: именованный набор статусов организации."""

    __tablename__ = "crm_funnels"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_crm_funnels_organization_name"),
        Index("ix_crm_funnels_organization_id", "organization_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class CrmFunnelStatus(Base):
    """Упорядоченный этап воронки: статус в позиции `position`."""

    __tablename__ = "crm_funnel_statuses"
    __table_args__ = (Index("ix_crm_funnel_statuses_funnel_position", "funnel_id", "position"),)

    funnel_id: Mapped[int] = mapped_column(
        ForeignKey("crm_funnels.id", ondelete="CASCADE"), primary_key=True
    )
    status_id: Mapped[int] = mapped_column(
        ForeignKey("crm_statuses.id", ondelete="RESTRICT"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)


class CrmSettings(Base):
    """Единая схема карточек и список дополнительных полей для плиток организации."""

    __tablename__ = "crm_card_settings"
    organization_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    revision: Mapped[int] = mapped_column(Integer)
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    tile_field_ids: Mapped[list[str]] = mapped_column(JSON)
    responsible_role_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class CrmConnector(Base):
    """Настройки коннектора Avito Job организации.

    Секрет хранится только шифротекстом (`client_secret_encrypted`): открытое
    значение не попадает ни в базу, ни в ответы API. Уникальность
    `(organization_id, provider, client_id)` не даёт добавить один аккаунт дважды.
    """

    __tablename__ = "crm_connectors"
    __table_args__ = (
        CheckConstraint("provider IN ('avito')", name="ck_crm_connectors_provider"),
        UniqueConstraint(
            "organization_id", "provider", "client_id", name="uq_crm_connectors_org_provider_client"
        ),
        Index("ix_crm_connectors_organization_id", "organization_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(Integer, nullable=False)
    provider: Mapped[str] = mapped_column(String(16), nullable=False, default="avito")
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    client_id: Mapped[str] = mapped_column(String(255), nullable=False)
    client_secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    fetch_limit: Mapped[int] = mapped_column(
        Integer, nullable=False, default=100, server_default="100"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sync_cursor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sync_updated_at_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    sync_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class CrmConnectorApplication(Base):
    """Связь отклика Avito с CRM-карточкой и отметка его версии.

    По `(connector_id, external_id)` хранится `external_updated_at`: отклик с той
    же меткой обновления повторно не обрабатывается, а изменённый — обрабатывается.
    """

    __tablename__ = "crm_connector_applications"
    __table_args__ = (
        UniqueConstraint(
            "connector_id", "external_id", name="uq_crm_connector_applications_external"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    connector_id: Mapped[int] = mapped_column(
        ForeignKey("crm_connectors.id", ondelete="CASCADE"), nullable=False, index=True
    )
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    card_id: Mapped[int | None] = mapped_column(
        ForeignKey("crm_cards.id", ondelete="SET NULL"), nullable=True
    )
    external_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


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
