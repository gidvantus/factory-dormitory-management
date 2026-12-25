"""Отдельный статус отмены приезда в плане."""

from alembic import op

revision = "0102_arrival_cancelled"
down_revision = "0101_push_event_settings"
branch_labels = None
depends_on = None


def _status_constraint(*, cancelled: bool) -> None:
    statuses = "'expected','arrived','no_show','moved','settled'"
    if cancelled:
        statuses += ",'cancelled'"
    with op.batch_alter_table("arrival_visits") as batch:
        batch.drop_constraint("ck_arrival_visit_status", type_="check")
        batch.create_check_constraint("ck_arrival_visit_status", f"status IN ({statuses})")


def upgrade() -> None:
    _status_constraint(cancelled=True)


def downgrade() -> None:
    # Старая версия исключает неявки из расчётов. Историю отмен сохраняем.
    op.execute("UPDATE arrival_visits SET status = 'no_show' WHERE status = 'cancelled'")
    _status_constraint(cancelled=False)
