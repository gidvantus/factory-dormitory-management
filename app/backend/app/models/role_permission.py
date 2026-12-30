"""Права должностей на разделы и обмен данными в рамках организации."""

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, String, true
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.models.base import Base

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

# Базовый набор прав для новой организации: все флаги включены для всех должностей.
DEFAULT_ROLE_PERMISSIONS: dict[str, dict[str, bool]] = {
    role: dict.fromkeys(PERMISSION_FIELDS, True) for role in ACCESS_ROLES
}


class RolePermission(Base):
    """Настройки должности внутри организации.

    Составной первичный ключ не даёт завести две строки одной роли в одной
    организации; удаление организации уносит её настройки (`ON DELETE CASCADE`).
    """

    __tablename__ = "organization_role_permissions"
    __table_args__ = (
        CheckConstraint(
            "role IN ('manager', 'admin', 'commandant')",
            name="ck_organization_role_permissions_role",
        ),
    )

    organization_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        primary_key=True,
    )
    role: Mapped[str] = mapped_column(String(30), primary_key=True)
    import_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    export_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    overview_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    dormitories_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    personnel_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    crm_individual_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    crm_legal_entity_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    statistics_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    documents_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    shop_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    organization_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    members_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    profile_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    dormitory_manage_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    hostel_manage_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    table_settings_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    overview_edit_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    personnel_edit_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    statistics_edit_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    personnel_card_edit_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    report_structure_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )


def seed_role_permissions(db: Session, organization_id: int) -> list[RolePermission]:
    """Завести новой организации три строки прав из базового набора.

    Коммитит вызывающий: строки входят в ту же транзакцию, что и создание
    организации.
    """
    rows: list[RolePermission] = []
    for role, fields in DEFAULT_ROLE_PERMISSIONS.items():
        permission = RolePermission(organization_id=organization_id, role=role)
        for field, value in fields.items():
            setattr(permission, field, value)
        rows.append(permission)
    db.add_all(rows)
    db.flush()
    return rows
