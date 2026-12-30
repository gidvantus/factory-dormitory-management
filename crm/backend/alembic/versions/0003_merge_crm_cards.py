"""Объединить миграции настроек карточек и уникальности телефонов."""

revision = "0003_merge_crm_cards"
down_revision = ("0002_card_settings_history", "0002_crm_phone_unique")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
