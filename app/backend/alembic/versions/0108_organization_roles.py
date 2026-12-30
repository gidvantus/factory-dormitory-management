"""Гибкие роли организации: таблица ролей и нормализованные уровни прав.

Существующие организации получают системные роли «Владелец», «Администратор»,
«Менеджер» и «Комендант». Уровни ролей переводятся из прежних булевых флагов
`organization_role_permissions` без потери фактического доступа; участники
связываются с ролью через `role_id`, устаревшее членство `member` ведёт в
«Менеджера». Откат возвращает таблицу с 21 флагом и убирает `role_id`.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0108_organization_roles"
down_revision: str | None = "0107_org_role_permissions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_FIELDS = (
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
PERMISSION_KEYS = (
    "overview",
    "dormitories",
    "table_settings",
    "export",
    "report_structure",
    "hostels",
    "personnel",
    "personnel_card",
    "import",
    "documents",
    "statistics",
    "crm_individual",
    "crm_legal_entity",
    "shop",
    "organization",
    "members",
    "profile",
)
SYSTEM_ROLES = (
    ("owner", "Владелец", True, False),
    ("admin", "Администратор", False, False),
    ("manager", "Менеджер", False, False),
    ("commandant", "Комендант", False, True),
)


def _old_defaults() -> dict[str, bool]:
    return dict.fromkeys(OLD_FIELDS, True)


def _translate_old(role_code: str, flags: dict[str, bool]) -> dict[str, str]:
    def pair(view_flag: str, edit_flag: str | None) -> str:
        if edit_flag is not None and flags.get(edit_flag, False):
            return "edit"
        if flags.get(view_flag, False):
            return "view"
        return "none"

    levels: dict[str, str] = {key: "none" for key in PERMISSION_KEYS}
    levels["overview"] = pair("overview_enabled", "overview_edit_enabled")
    levels["dormitories"] = pair("dormitories_enabled", "dormitory_manage_enabled")
    levels["hostels"] = (
        "edit"
        if flags.get("hostel_manage_enabled", False)
        else ("view" if flags.get("dormitories_enabled", False) else "none")
    )
    levels["personnel"] = pair("personnel_enabled", "personnel_edit_enabled")
    levels["personnel_card"] = (
        "edit"
        if flags.get("personnel_card_edit_enabled", False)
        else ("view" if flags.get("personnel_enabled", False) else "none")
    )
    levels["statistics"] = pair("statistics_enabled", "statistics_edit_enabled")
    levels["documents"] = (
        "edit"
        if role_code == "admin" and flags.get("documents_enabled", False)
        else ("view" if flags.get("documents_enabled", False) else "none")
    )
    levels["organization"] = (
        "edit"
        if role_code == "admin" and flags.get("organization_enabled", False)
        else ("view" if flags.get("organization_enabled", False) else "none")
    )
    levels["members"] = (
        "edit"
        if role_code == "admin" and flags.get("members_enabled", False)
        else ("view" if flags.get("members_enabled", False) else "none")
    )
    levels["profile"] = "edit" if flags.get("profile_enabled", False) else "none"
    levels["crm_individual"] = "edit" if flags.get("crm_individual_enabled", False) else "none"
    levels["crm_legal_entity"] = "edit" if flags.get("crm_legal_entity_enabled", False) else "none"
    levels["shop"] = "edit" if flags.get("shop_enabled", False) else "none"
    if flags.get("table_settings_enabled", False) and flags.get("dormitories_enabled", False):
        levels["table_settings"] = "edit"
    if flags.get("export_enabled", False) and flags.get("dormitories_enabled", False):
        levels["export"] = "edit"
    if flags.get("report_structure_enabled", False) and flags.get("dormitories_enabled", False):
        levels["report_structure"] = "edit"
    if flags.get("import_enabled", False) and flags.get("personnel_enabled", False):
        levels["import"] = "edit"
    return levels


def _translate_levels_to_old(levels: dict[str, str]) -> dict[str, bool]:
    def view(key: str) -> bool:
        return levels.get(key) in ("view", "edit")

    def edit(key: str) -> bool:
        return levels.get(key) == "edit"

    return {
        "import_enabled": edit("import"),
        "export_enabled": edit("export"),
        "overview_enabled": view("overview"),
        "dormitories_enabled": view("dormitories"),
        "personnel_enabled": view("personnel"),
        "crm_individual_enabled": view("crm_individual"),
        "crm_legal_entity_enabled": view("crm_legal_entity"),
        "statistics_enabled": view("statistics"),
        "documents_enabled": view("documents"),
        "shop_enabled": view("shop"),
        "organization_enabled": view("organization"),
        "members_enabled": view("members"),
        "profile_enabled": view("profile"),
        "dormitory_manage_enabled": edit("dormitories"),
        "hostel_manage_enabled": edit("hostels"),
        "table_settings_enabled": edit("table_settings"),
        "overview_edit_enabled": edit("overview"),
        "personnel_edit_enabled": edit("personnel"),
        "statistics_edit_enabled": edit("statistics"),
        "personnel_card_edit_enabled": edit("personnel_card"),
        "report_structure_enabled": edit("report_structure"),
    }


def _create_roles_tables() -> None:
    op.create_table(
        "organization_roles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "organization_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("code", sa.String(30), nullable=True),
        sa.Column("is_owner", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "only_own_dormitories",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("organization_id", "name", name="uq_organization_roles_org_name"),
    )
    op.create_index(
        "ix_organization_roles_organization_id", "organization_roles", ["organization_id"]
    )
    op.create_table(
        "organization_role_permissions",
        sa.Column(
            "role_id",
            sa.Integer(),
            sa.ForeignKey("organization_roles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("permission_key", sa.String(64), nullable=False),
        sa.Column("level", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint("role_id", "permission_key"),
        sa.CheckConstraint(
            "level IN ('view', 'edit')",
            name="ck_organization_role_permissions_level",
        ),
    )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    old_rows: dict[tuple[int, str], dict[str, bool]] = {}
    if inspector.has_table("organization_role_permissions"):
        for row in bind.execute(sa.text("SELECT * FROM organization_role_permissions")).mappings():
            organization_id = int(row["organization_id"])
            role = str(row["role"])
            old_rows[(organization_id, role)] = {
                field: bool(row.get(field, True)) for field in OLD_FIELDS
            }
        op.drop_table("organization_role_permissions")

    _create_roles_tables()

    roles_table = sa.table(
        "organization_roles",
        sa.column("id", sa.Integer),
        sa.column("organization_id", sa.Integer),
        sa.column("name", sa.String),
        sa.column("description", sa.String),
        sa.column("code", sa.String),
        sa.column("is_owner", sa.Boolean),
        sa.column("only_own_dormitories", sa.Boolean),
    )
    levels_table = sa.table(
        "organization_role_permissions",
        sa.column("role_id", sa.Integer),
        sa.column("permission_key", sa.String),
        sa.column("level", sa.String),
    )

    organization_ids = [
        int(row[0])
        for row in bind.execute(sa.text("SELECT id FROM organizations ORDER BY id")).all()
    ]
    role_ids: dict[tuple[int, str], int] = {}
    for organization_id in organization_ids:
        for code, name, is_owner, only_own in SYSTEM_ROLES:
            flags = old_rows.get((organization_id, code)) or _old_defaults()
            if code == "owner":
                levels = {key: "edit" for key in PERMISSION_KEYS}
            else:
                levels = _translate_old(code, flags)
            result = bind.execute(
                roles_table.insert()
                .values(
                    organization_id=organization_id,
                    name=name,
                    description=None,
                    code=code,
                    is_owner=is_owner,
                    only_own_dormitories=only_own,
                )
                .returning(roles_table.c.id)
            )
            role_id = int(result.scalar_one())
            role_ids[(organization_id, code)] = role_id
            for key, level in levels.items():
                if level in ("view", "edit"):
                    bind.execute(
                        levels_table.insert().values(
                            role_id=role_id,
                            permission_key=key,
                            level=level,
                        )
                    )

    member_inspector = sa.inspect(bind)
    checks = (
        member_inspector.get_check_constraints("organization_members")
        if member_inspector.has_table("organization_members")
        else []
    )
    check_name = next(
        (check.get("name") for check in checks if "role" in str(check.get("sqltext", ""))),
        None,
    )
    if member_inspector.has_table("organization_members"):
        with op.batch_alter_table("organization_members") as batch:
            if check_name:
                batch.drop_constraint(check_name, type_="check")
            batch.alter_column("role", existing_type=sa.String(30), nullable=True)
            batch.add_column(sa.Column("role_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(
                "fk_organization_members_role_id",
                "organization_roles",
                ["role_id"],
                ["id"],
                ondelete="RESTRICT",
            )
            batch.create_index("ix_organization_members_role_id", ["role_id"])

    if member_inspector.has_table("organization_members"):
        members = (
            bind.execute(
                sa.text("SELECT id, organization_id, role FROM organization_members ORDER BY id")
            )
            .mappings()
            .all()
        )
        for row in members:
            legacy = str(row["role"] or "manager")
            if legacy == "member":
                legacy = "manager"
            role_id = role_ids.get((int(row["organization_id"]), legacy))
            if role_id is None:
                role_id = role_ids.get((int(row["organization_id"]), "manager"))
            if role_id is None:
                continue
            bind.execute(
                sa.text(
                    "UPDATE organization_members SET role_id = :role_id, role = :role "
                    "WHERE id = :member_id"
                ),
                {"role_id": role_id, "role": legacy, "member_id": int(row["id"])},
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    old_roles = {
        int(row["id"]): (
            int(row["organization_id"]),
            str(row["code"]) if row["code"] is not None else None,
        )
        for row in bind.execute(
            sa.text("SELECT id, organization_id, code FROM organization_roles")
        ).mappings()
    }
    level_rows = (
        bind.execute(
            sa.text("SELECT role_id, permission_key, level FROM organization_role_permissions")
        )
        .mappings()
        .all()
    )
    levels_by_role: dict[int, dict[str, str]] = {}
    for row in level_rows:
        levels_by_role.setdefault(int(row["role_id"]), {})[str(row["permission_key"])] = str(
            row["level"]
        )

    op.drop_table("organization_role_permissions")
    old_table = op.create_table(
        "organization_role_permissions",
        sa.Column(
            "organization_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(30), nullable=False),
        *[
            sa.Column(field, sa.Boolean(), nullable=False, server_default=sa.true())
            for field in OLD_FIELDS
        ],
        sa.PrimaryKeyConstraint("organization_id", "role", name="pk_organization_role_permissions"),
        sa.CheckConstraint(
            "role IN ('manager', 'admin', 'commandant')",
            name="ck_organization_role_permissions_role",
        ),
    )
    organization_ids = [
        int(row[0])
        for row in bind.execute(sa.text("SELECT id FROM organizations ORDER BY id")).all()
    ]
    rows_to_insert: list[dict[str, object]] = []
    for organization_id in organization_ids:
        for code in ("manager", "admin", "commandant"):
            match = next(
                (
                    role_id
                    for role_id, (org_id, role_code) in old_roles.items()
                    if org_id == organization_id and role_code == code
                ),
                None,
            )
            levels = levels_by_role.get(match, {}) if match is not None else {}
            flags = _translate_levels_to_old(levels)
            rows_to_insert.append({"organization_id": organization_id, "role": code, **flags})
    if rows_to_insert:
        op.bulk_insert(old_table, rows_to_insert)

    if inspector.has_table("organization_members"):
        # Участники пользовательских ролей получили `role = NULL`; до возврата
        # NOT NULL и CHECK им нужен код из прежнего списка.
        for row in bind.execute(
            sa.text("SELECT id, role, role_id FROM organization_members WHERE role_id IS NOT NULL")
        ).mappings():
            role_id = int(row["role_id"])
            code = old_roles.get(role_id, (0, None))[1]
            legacy = code or "manager"
            bind.execute(
                sa.text("UPDATE organization_members SET role = :role WHERE id = :member_id"),
                {"role": legacy, "member_id": int(row["id"])},
            )
        bind.execute(
            sa.text("UPDATE organization_members SET role = 'manager' WHERE role IS NULL")
        )
        index_names = {index["name"] for index in inspector.get_indexes("organization_members")}
        if "ix_organization_members_role_id" in index_names:
            op.drop_index("ix_organization_members_role_id", table_name="organization_members")
        foreign_keys = inspector.get_foreign_keys("organization_members")
        fk_name = next(
            (fk.get("name") for fk in foreign_keys if fk.get("constrained_columns") == ["role_id"]),
            None,
        )
        with op.batch_alter_table("organization_members") as batch:
            if fk_name:
                batch.drop_constraint(fk_name, type_="foreignkey")
            batch.drop_column("role_id")
            batch.alter_column("role", existing_type=sa.String(30), nullable=False)
            batch.create_check_constraint(
                "ck_organization_members_role",
                "role IN ('owner', 'admin', 'manager', 'commandant', 'member')",
            )
    op.drop_index("ix_organization_roles_organization_id", table_name="organization_roles")
    op.drop_table("organization_roles")
