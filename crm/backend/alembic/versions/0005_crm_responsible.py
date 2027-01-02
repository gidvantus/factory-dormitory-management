"""Ответственный сотрудник лида и роль ответственных в настройках CRM (#479)."""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0005_crm_responsible"
down_revision = "0004_crm_statuses_funnels"
branch_labels = None
depends_on = None

MANAGER_FIELD = {"id": "manager", "title": "Ответственный", "format": "text"}


def _json_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _json_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _drop_manager_field(fields: Any) -> list[Any]:
    return [
        field
        for field in _json_list(fields)
        if not (isinstance(field, dict) and field.get("id") == "manager")
    ]


def _drop_manager_tile(tile_ids: Any) -> list[Any]:
    return [item for item in _json_list(tile_ids) if item != "manager"]


def upgrade() -> None:
    op.add_column(
        "crm_card_settings",
        sa.Column("responsible_role_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "crm_cards",
        sa.Column("responsible_user_id", sa.Integer(), nullable=True),
    )
    op.create_index(
        "ix_crm_cards_responsible_user_id",
        "crm_cards",
        ["responsible_user_id"],
    )
    op.add_column(
        "crm_cards",
        sa.Column("responsible_name", sa.String(255), nullable=True),
    )
    bind = op.get_bind()
    cards = sa.table(
        "crm_cards",
        sa.column("id", sa.Integer),
        sa.column("custom_values", sa.JSON),
    )
    settings = sa.table(
        "crm_card_settings",
        sa.column("organization_id", sa.Integer),
        sa.column("fields", sa.JSON),
        sa.column("tile_field_ids", sa.JSON),
    )

    for card_id, raw_values in bind.execute(
        sa.select(cards.c.id, cards.c.custom_values)
    ).all():
        values = _json_dict(raw_values)
        if "manager" not in values:
            continue
        updated = dict(values)
        updated.pop("manager")
        bind.execute(cards.update().where(cards.c.id == card_id).values(custom_values=updated))

    for organization_id, raw_fields, raw_tiles in bind.execute(
        sa.select(
            settings.c.organization_id,
            settings.c.fields,
            settings.c.tile_field_ids,
        )
    ).all():
        bind.execute(
            settings.update()
            .where(settings.c.organization_id == organization_id)
            .values(
                fields=_drop_manager_field(raw_fields),
                tile_field_ids=_drop_manager_tile(raw_tiles),
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    cards = sa.table(
        "crm_cards",
        sa.column("id", sa.Integer),
        sa.column("custom_values", sa.JSON),
        sa.column("responsible_name", sa.String(255)),
    )
    settings = sa.table(
        "crm_card_settings",
        sa.column("organization_id", sa.Integer),
        sa.column("fields", sa.JSON),
    )

    for card_id, raw_values, responsible_name in bind.execute(
        sa.select(cards.c.id, cards.c.custom_values, cards.c.responsible_name)
    ).all():
        if not responsible_name:
            continue
        values = dict(_json_dict(raw_values))
        values["manager"] = responsible_name
        bind.execute(cards.update().where(cards.c.id == card_id).values(custom_values=values))

    for organization_id, raw_fields in bind.execute(
        sa.select(settings.c.organization_id, settings.c.fields)
    ).all():
        fields = [dict(field) for field in _json_list(raw_fields) if isinstance(field, dict)]
        if any(field.get("id") == "manager" for field in fields):
            continue
        fields.append(dict(MANAGER_FIELD))
        bind.execute(
            settings.update()
            .where(settings.c.organization_id == organization_id)
            .values(fields=fields)
        )

    op.drop_column("crm_cards", "responsible_name")
    op.drop_index("ix_crm_cards_responsible_user_id", table_name="crm_cards")
    op.drop_column("crm_cards", "responsible_user_id")
    op.drop_column("crm_card_settings", "responsible_role_id")
