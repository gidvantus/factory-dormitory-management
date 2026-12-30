"""Уникальный телефон физического лица в пределах организации, включая архив."""

import sqlalchemy as sa

from alembic import op
from app.phone import normalize_phone

revision = "0002_crm_phone_unique"
down_revision = "0001_crm_cards"
branch_labels = None
depends_on = None

INDEX_NAME = "uq_crm_cards_org_phone_individual"
INDEX_WHERE = sa.text("kind = 'individual' AND phone_normalized IS NOT NULL")


def _backfill(connection: sa.Connection) -> None:
    phones = sa.text(
        "SELECT id, phone FROM crm_cards WHERE kind = 'individual' AND trim(phone) <> ''"
    ).execution_options(yield_per=1000)
    update = sa.text("UPDATE crm_cards SET phone_normalized = :normalized WHERE id = :id")
    with connection.execute(phones) as rows:
        for batch in rows.partitions():
            connection.execute(
                update,
                [{"id": row.id, "normalized": normalize_phone(row.phone) or None} for row in batch],
            )


def upgrade() -> None:
    connection = op.get_bind()
    # Явная точка сохранения откатывает и ALTER TABLE при отказе на SQLite.
    with connection.begin_nested():
        op.add_column("crm_cards", sa.Column("phone_normalized", sa.String(20), nullable=True))
        _backfill(connection)
        duplicates = connection.scalar(
            sa.text(
                """SELECT count(*) FROM (
                       SELECT organization_id, phone_normalized
                       FROM crm_cards
                       WHERE kind = 'individual' AND phone_normalized IS NOT NULL
                       GROUP BY organization_id, phone_normalized
                       HAVING count(*) > 1
                   ) AS duplicates"""
            )
        )
        if duplicates:
            raise RuntimeError(
                f"Найдено {duplicates} дублей телефона среди CRM-карточек; "
                "устраните дубли перед применением миграции"
            )
        op.create_index(
            INDEX_NAME,
            "crm_cards",
            ["organization_id", "phone_normalized"],
            unique=True,
            postgresql_where=INDEX_WHERE,
            sqlite_where=INDEX_WHERE,
        )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="crm_cards")
    op.drop_column("crm_cards", "phone_normalized")
