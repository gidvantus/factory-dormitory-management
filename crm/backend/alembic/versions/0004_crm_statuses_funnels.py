"""Статусы и воронки CRM, перенос статуса из JSON-полей карточек (#476)."""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0004_crm_statuses_funnels"
down_revision = "0003_crm_connectors"
branch_labels = None
depends_on = None

DEFAULT_STATUSES = ["Новый", "В работе", "Договор заключён"]
MAIN_FUNNEL_NAME = "Основная воронка"
STATUS_FIELD = {"id": "stage", "title": "Статус", "format": "select"}


def _norm(value: str) -> str:
    return " ".join(value.split())


def _key(value: str) -> str:
    return _norm(value).casefold()


def _status_names_from_fields(fields: Any) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    if isinstance(fields, list):
        for field in fields:
            if not isinstance(field, dict) or field.get("id") != "stage":
                continue
            options = field.get("options")
            if not isinstance(options, list):
                continue
            for option in options:
                if not isinstance(option, str):
                    continue
                name = _norm(option)[:80].strip()
                if not name or "\x00" in name:
                    continue
                key = _key(name)
                if key in seen:
                    continue
                seen.add(key)
                names.append(name)
            break
    return names or list(DEFAULT_STATUSES)


def _json_value(value: Any, fallback: Any) -> Any:
    return fallback if value is None else value


def upgrade() -> None:
    op.create_table(
        "crm_statuses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("organization_id", "name", name="uq_crm_statuses_organization_name"),
    )
    op.create_index("ix_crm_statuses_organization_id", "crm_statuses", ["organization_id"])
    op.create_table(
        "crm_funnels",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("organization_id", "name", name="uq_crm_funnels_organization_name"),
    )
    op.create_index("ix_crm_funnels_organization_id", "crm_funnels", ["organization_id"])
    op.create_table(
        "crm_funnel_statuses",
        sa.Column(
            "funnel_id",
            sa.Integer(),
            sa.ForeignKey("crm_funnels.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "status_id",
            sa.Integer(),
            sa.ForeignKey("crm_statuses.id", ondelete="RESTRICT"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
    )
    op.create_index(
        "ix_crm_funnel_statuses_funnel_position",
        "crm_funnel_statuses",
        ["funnel_id", "position"],
    )
    bind = op.get_bind()
    status_column = sa.Column("status_id", sa.Integer(), nullable=True)
    if bind.dialect.name == "postgresql":
        op.add_column(
            "crm_cards",
            sa.Column(
                "status_id",
                sa.Integer(),
                sa.ForeignKey("crm_statuses.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
    else:
        op.add_column("crm_cards", status_column)
    op.create_index("ix_crm_cards_status_id", "crm_cards", ["status_id"])
    cards = sa.table(
        "crm_cards",
        sa.column("id", sa.Integer),
        sa.column("organization_id", sa.Integer),
        sa.column("custom_values", sa.JSON),
        sa.column("status_id", sa.Integer),
    )
    settings = sa.table(
        "crm_card_settings",
        sa.column("organization_id", sa.Integer),
        sa.column("fields", sa.JSON),
        sa.column("tile_field_ids", sa.JSON),
    )
    statuses = sa.table(
        "crm_statuses",
        sa.column("id", sa.Integer),
        sa.column("organization_id", sa.Integer),
        sa.column("name", sa.String),
    )
    funnels = sa.table(
        "crm_funnels",
        sa.column("id", sa.Integer),
        sa.column("organization_id", sa.Integer),
        sa.column("name", sa.String),
    )
    funnel_statuses = sa.table(
        "crm_funnel_statuses",
        sa.column("funnel_id", sa.Integer),
        sa.column("status_id", sa.Integer),
        sa.column("position", sa.Integer),
    )

    organizations = set(bind.execute(sa.select(cards.c.organization_id)).scalars())
    organizations.update(bind.execute(sa.select(settings.c.organization_id)).scalars())

    for organization_id in sorted(organizations):
        row = bind.execute(
            sa.select(settings.c.fields).where(settings.c.organization_id == organization_id)
        ).first()
        fields = row[0] if row is not None else None
        names = _status_names_from_fields(fields)
        status_ids: dict[str, int] = {}
        for name in names:
            bind.execute(
                statuses.insert().values(organization_id=organization_id, name=name)
            )
            status_id = bind.execute(
                sa.select(statuses.c.id).where(
                    statuses.c.organization_id == organization_id,
                    statuses.c.name == name,
                )
            ).scalar_one()
            status_ids[_key(name)] = status_id

        existing_funnel = bind.execute(
            sa.select(funnels.c.id).where(funnels.c.organization_id == organization_id)
        ).first()
        if existing_funnel is None:
            bind.execute(
                funnels.insert().values(organization_id=organization_id, name=MAIN_FUNNEL_NAME)
            )
            funnel_id = bind.execute(
                sa.select(funnels.c.id).where(
                    funnels.c.organization_id == organization_id,
                    funnels.c.name == MAIN_FUNNEL_NAME,
                )
            ).scalar_one()
            bind.execute(
                funnel_statuses.insert(),
                [
                    {
                        "funnel_id": funnel_id,
                        "status_id": status_id,
                        "position": position,
                    }
                    for position, status_id in enumerate(status_ids.values())
                ],
            )

        card_rows = bind.execute(
            sa.select(cards.c.id, cards.c.custom_values).where(
                cards.c.organization_id == organization_id
            )
        ).all()
        for card_id, raw_values in card_rows:
            values = _json_value(raw_values, {})
            if not isinstance(values, dict) or "stage" not in values:
                continue
            updated = dict(values)
            stage = updated.pop("stage")
            status_id = (
                status_ids.get(_key(stage)) if isinstance(stage, str) else None
            )
            bind.execute(
                cards.update()
                .where(cards.c.id == card_id)
                .values(custom_values=updated, status_id=status_id)
            )

        settings_rows = bind.execute(
            sa.select(settings.c.organization_id, settings.c.fields, settings.c.tile_field_ids)
            .where(settings.c.organization_id == organization_id)
        ).all()
        for settings_org, raw_fields, raw_tile_ids in settings_rows:
            fields_value = _json_value(raw_fields, [])
            clean_fields = [
                field
                for field in fields_value
                if not (isinstance(field, dict) and field.get("id") == "stage")
            ]
            tile_ids = [
                item
                for item in _json_value(raw_tile_ids, [])
                if item != "stage"
            ]
            bind.execute(
                settings.update()
                .where(settings.c.organization_id == settings_org)
                .values(fields=clean_fields, tile_field_ids=tile_ids)
            )


def downgrade() -> None:
    bind = op.get_bind()
    cards = sa.table(
        "crm_cards",
        sa.column("id", sa.Integer),
        sa.column("custom_values", sa.JSON),
        sa.column("status_id", sa.Integer),
    )
    settings = sa.table(
        "crm_card_settings",
        sa.column("organization_id", sa.Integer),
        sa.column("fields", sa.JSON),
    )
    statuses = sa.table(
        "crm_statuses",
        sa.column("id", sa.Integer),
        sa.column("organization_id", sa.Integer),
        sa.column("name", sa.String),
    )

    names_by_org: dict[int, list[str]] = {}
    names_by_id: dict[int, str] = {}
    for status_id, organization_id, name in bind.execute(
        sa.select(statuses.c.id, statuses.c.organization_id, statuses.c.name).order_by(
            statuses.c.id
        )
    ).all():
        names_by_org.setdefault(organization_id, []).append(name)
        names_by_id[status_id] = name

    for organization_id, raw_fields in bind.execute(
        sa.select(settings.c.organization_id, settings.c.fields)
    ).all():
        names = names_by_org.get(organization_id)
        if not names:
            continue
        fields = [dict(field) for field in _json_value(raw_fields, [])]
        if any(isinstance(field, dict) and field.get("id") == "stage" for field in fields):
            continue
        fields.append({**STATUS_FIELD, "options": names})
        bind.execute(
            settings.update()
            .where(settings.c.organization_id == organization_id)
            .values(fields=fields)
        )

    for card_id, raw_values, status_id in bind.execute(
        sa.select(cards.c.id, cards.c.custom_values, cards.c.status_id)
    ).all():
        if status_id is None or status_id not in names_by_id:
            continue
        values = dict(_json_value(raw_values, {}))
        values["stage"] = names_by_id[status_id]
        bind.execute(
            cards.update().where(cards.c.id == card_id).values(custom_values=values)
        )

    op.drop_index("ix_crm_cards_status_id", table_name="crm_cards")
    op.drop_column("crm_cards", "status_id")
    op.drop_index("ix_crm_funnel_statuses_funnel_position", table_name="crm_funnel_statuses")
    op.drop_table("crm_funnel_statuses")
    op.drop_index("ix_crm_funnels_organization_id", table_name="crm_funnels")
    op.drop_table("crm_funnels")
    op.drop_index("ix_crm_statuses_organization_id", table_name="crm_statuses")
    op.drop_table("crm_statuses")
