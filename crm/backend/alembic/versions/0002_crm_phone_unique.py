"""Уникальность телефона CRM-карточки физлица внутри организации (#470)."""

import re
from collections import defaultdict

import sqlalchemy as sa
from alembic import op

revision = "0002_crm_phone_unique"
down_revision = "0002_card_settings_history"
branch_labels = None
depends_on = None

PHONE_CONDITION = "kind = 'individual' AND phone_normalized IS NOT NULL"
DUPLICATES_MESSAGE = (
    "Найдено {count} дублей телефона среди CRM-карточек; "
    "устраните дубли перед применением миграции"
)


def normalize_phone(value: str | None) -> str | None:
    if value is None:
        return None
    digits = re.sub(r"\D", "", value)
    if not digits:
        return None
    if len(digits) == 10:
        return "7" + digits
    if len(digits) == 11 and digits[0] == "8":
        return "7" + digits[1:]
    return digits


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, organization_id, phone FROM crm_cards WHERE kind = 'individual'")
    ).mappings()
    groups: dict[tuple[int, str], list[int]] = defaultdict(list)
    normalized: list[tuple[int, str]] = []
    for row in rows:
        key = normalize_phone(row["phone"]) if row["phone"] else None
        if key is None:
            continue
        normalized.append((row["id"], key))
        groups[(row["organization_id"], key)].append(row["id"])
    duplicates = sum(len(ids) - 1 for ids in groups.values() if len(ids) > 1)
    if duplicates:
        raise RuntimeError(DUPLICATES_MESSAGE.format(count=duplicates))

    op.add_column("crm_cards", sa.Column("phone_normalized", sa.String(20), nullable=True))
    for card_id, key in normalized:
        bind.execute(
            sa.text("UPDATE crm_cards SET phone_normalized = :key WHERE id = :id"),
            {"key": key, "id": card_id},
        )
    op.create_index(
        "uq_crm_cards_org_phone_individual",
        "crm_cards",
        ["organization_id", "phone_normalized"],
        unique=True,
        postgresql_where=sa.text(PHONE_CONDITION),
        sqlite_where=sa.text(PHONE_CONDITION),
    )


def downgrade() -> None:
    op.drop_index("uq_crm_cards_org_phone_individual", table_name="crm_cards")
    op.drop_column("crm_cards", "phone_normalized")
