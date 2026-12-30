"""Роли организации и нормализованные уровни прав по каталогу."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

# Прежние константы: нужны миграционным тестам старых ревизий и совместимости.
ACCESS_ROLES = ("manager", "admin", "commandant")
PERMISSION_FIELDS: tuple[str, ...] = (
    "import_enabled",
    "export_enabled",
    "overview_enabled",
    "dormitories_enabled",
    "personnel_enabled",
    "crm_individual_enabled",
    "crm_legal_entity_enabled",
    "statistics_enabled",
    "documents_enabled",
    "shop_enabled",
    "organization_enabled",
    "members_enabled",
    "profile_enabled",
    "dormitory_manage_enabled",
    "hostel_manage_enabled",
    "table_settings_enabled",
    "overview_edit_enabled",
    "personnel_edit_enabled",
    "statistics_edit_enabled",
    "personnel_card_edit_enabled",
    "report_structure_enabled",
)


class OrganizationRole(Base):
    """Роль внутри организации: системная (с `code`) или созданная владельцем."""

    __tablename__ = "organization_roles"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_organization_roles_org_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Код системной роли (`owner`, `admin`, `manager`, `commandant`) — для
    # совместимости и уведомлений; у созданных пользователем ролей `None`.
    code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    is_owner: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    only_own_dormitories: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    permissions: Mapped[list["RolePermission"]] = relationship(
        back_populates="role", cascade="all, delete-orphan", lazy="selectin"
    )


class RolePermission(Base):
    """Уровень одного права роли. Уровень `none` не хранится."""

    __tablename__ = "organization_role_permissions"
    __table_args__ = (
        CheckConstraint(
            "level IN ('view', 'edit')",
            name="ck_organization_role_permissions_level",
        ),
    )

    role_id: Mapped[int] = mapped_column(
        ForeignKey("organization_roles.id", ondelete="CASCADE"), primary_key=True
    )
    permission_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    level: Mapped[str] = mapped_column(String(16), nullable=False)
    role: Mapped[OrganizationRole] = relationship(back_populates="permissions")
