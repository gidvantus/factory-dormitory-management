"""Свести головы alembic: 0102_arrival_cancelled, 0102_crm_cards.

Ревизия создана `python _tools/alembic-heads.py --merge`: в дереве было
2 головы, а `alembic upgrade head` работает только с одной. Головы
расходятся, когда develop-s и develop-m (или две ветки задач) независимо
добавляют ревизии, а слияние не сводит их между собой.

Ревизия пустая — только сводит головы, схемы и данных не касается. Допишите
причину, если она не сводится к параллельному слиянию веток.
"""

revision = "0103_merge_arrival_crm"
down_revision = ("0102_arrival_cancelled", "0102_crm_cards")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
