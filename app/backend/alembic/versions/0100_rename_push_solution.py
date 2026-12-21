"""Ребрендинг решения уведомлений: `telegram_notifications` → `push_notifications` (#419).

Свежие базы получают новое имя и код уже в `0035_solutions`. Эта ревизия
переименовывает строку каталога на уже развёрнутых базах: меняются только
`code` и `name` решения, внешние ключи (`organization_solutions.solution_id`),
счета и остальные колонки не затрагиваются — право и история покупок остаются
на месте.

`downgrade` возвращает прежние значения кодом, поэтому откат обратим. Если на
базе уже есть строка с `code = 'push_notifications'`, `UPDATE` упадёт на
уникальном ограничении: это сознательно — слияние двух строк каталога с разной
историей прав миграция не выдумывает, такую базу надо проверить перед выкатом.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0100_rename_push_solution"
down_revision: str | None = "0099_push_notifications"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_CODE = "telegram_notifications"
NEW_CODE = "push_notifications"
OLD_NAME = "Уведомления в Telegram"
NEW_NAME = "Push-уведомления"

RENAME_SQL = sa.text(
    "UPDATE solutions SET code = :new_code, name = :new_name WHERE code = :old_code"
)
RESTORE_SQL = sa.text(
    "UPDATE solutions SET code = :old_code, name = :old_name WHERE code = :new_code"
)


def upgrade() -> None:
    op.get_bind().execute(
        RENAME_SQL,
        {"new_code": NEW_CODE, "new_name": NEW_NAME, "old_code": OLD_CODE},
    )


def downgrade() -> None:
    op.get_bind().execute(
        RESTORE_SQL,
        {"old_code": OLD_CODE, "old_name": OLD_NAME, "new_code": NEW_CODE},
    )
