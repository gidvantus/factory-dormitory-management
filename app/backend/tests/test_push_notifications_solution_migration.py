"""Ревизия `0100_rename_push_solution` на синтетической схеме (#419).

Проверяется ровно то, чего не видно в тестах моделей: на уже развёрнутой базе
строка каталога `telegram_notifications` переименовывается в `push_notifications`
с новым названием, остальные строки и права не трогаются, а `downgrade`
возвращает прежние код и имя. Повторный `upgrade` идемпотентен: второй строки не
появляется.

Прогон идёт на SQLite: там `UPDATE` проверяется построчно, а настоящая PostgreSQL
проходит шаг на стенде (`alembic upgrade head` и `alembic downgrade -1`).
"""

from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests.migration_support import (
    assert_on_previous_head,
    assert_single_head,
    load_migration,
    with_operations,
)

BACKEND = Path(__file__).resolve().parents[1]
VERSIONS = BACKEND / "alembic/versions"
ALEMBIC_DIR = BACKEND / "alembic"

REVISION = "0100_rename_push_solution"
PARENT = "0099_push_notifications"


def migration() -> ModuleType:
    return load_migration(VERSIONS / f"{REVISION}.py")


def build_solutions(connection: sa.Connection) -> None:
    metadata = sa.MetaData()
    solutions = sa.Table(
        "solutions",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(40), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False, unique=True),
    )
    metadata.create_all(connection)
    connection.execute(
        solutions.insert(),
        [
            {"id": 1, "code": "telegram_notifications", "name": "Уведомления в Telegram"},
            {"id": 2, "code": "journal", "name": "Журнал действий"},
        ],
    )


def solutions_rows(connection: sa.Connection) -> dict[str, str]:
    table = sa.Table("solutions", sa.MetaData(), autoload_with=connection)
    rows = connection.execute(sa.select(table).order_by(table.c.id)).mappings()
    return {str(row["code"]): str(row["name"]) for row in rows}


def test_revision_stands_on_the_single_current_head() -> None:
    assert_on_previous_head(migration(), REVISION, PARENT)
    assert_single_head(ALEMBIC_DIR)


def test_upgrade_renames_the_solution_and_keeps_other_rows() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        build_solutions(connection)
        module = with_operations(migration(), Operations(MigrationContext.configure(connection)))

        module.upgrade()

        assert solutions_rows(connection) == {
            "push_notifications": "Push-уведомления",
            "journal": "Журнал действий",
        }

        # Повторный прогон не создаёт вторую строку и не ломает уникальность.
        module.upgrade()
        assert solutions_rows(connection) == {
            "push_notifications": "Push-уведомления",
            "journal": "Журнал действий",
        }

        module.downgrade()
        assert solutions_rows(connection) == {
            "telegram_notifications": "Уведомления в Telegram",
            "journal": "Журнал действий",
        }
    engine.dispose()
