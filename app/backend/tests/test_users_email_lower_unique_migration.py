"""Миграция 0086: адреса в нижнем регистре и уникальный индекс по `lower(email)`.

Ревизия чинит согласованность данных, а не схему: сначала приводит значения к
канонической форме, потом запрещает логический дубль. Проверяются оба исхода:
обычный (строки нормализуются, индекс не пускает дубль, откат снимает индекс) и
отказ (в базе есть две учётные записи на один адрес — ревизия падает со
списком и ничего не меняет, потому что выбор «кого оставить» делает человек).
"""

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.exc import IntegrityError

from tests.migration_support import (
    assert_on_previous_head,
    assert_single_head,
    load_migration,
    with_operations,
)

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
MIGRATION_PATH = VERSIONS / "0086_users_email_lower_unique.py"
REVISION = "0086_users_email_lower_unique"
PARENT = "0085_standard_add_row"


def build_users(connection: sa.Connection) -> sa.Table:
    """Таблица `users` в том минимуме, который читает и меняет ревизия."""
    metadata = sa.MetaData()
    users = sa.Table(
        "users",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("full_name", sa.String(255), nullable=False),
    )
    metadata.create_all(connection)
    return users


def emails(connection: sa.Connection, users: sa.Table) -> list[str]:
    """Адреса ровно в том виде, в каком они лежат в таблице."""
    values: list[object] = list(connection.scalars(sa.select(users.c.email)))
    return [str(value) for value in values]


def test_upgrade_normalizes_rows_and_index_rejects_a_case_variant() -> None:
    migration = load_migration(MIGRATION_PATH)
    assert_on_previous_head(migration, REVISION, PARENT)

    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        users = build_users(connection)
        connection.execute(
            users.insert(),
            [
                {"id": 1, "email": "Ivan@Example.COM", "full_name": "Иванов Иван"},
                {"id": 2, "email": "already@example.com", "full_name": "Пётр Петров"},
            ],
        )

        with_operations(migration, Operations(MigrationContext.configure(connection))).upgrade()

        assert emails(connection, users) == ["ivan@example.com", "already@example.com"]

        # Логический дубль теперь не записывается ни одним регистром. Отражение
        # индексов SQLite не умеет читать индексы по выражению, поэтому наличие
        # индекса проверяется его работой, а не списком `get_indexes`.
        with pytest.raises(IntegrityError):
            connection.execute(
                users.insert(),
                [{"id": 3, "email": "IVAN@example.com", "full_name": "Дубль Адреса"}],
            )

    engine.dispose()


def test_upgrade_trims_spaces_and_index_rejects_a_spaced_variant() -> None:
    """Строка с пробелами по краям приводится к `legacy@example.com`.

    Каноническая форма — `strip().lower()`, поэтому пробелы входят в
    нормализацию так же, как регистр: без них историческая `" Legacy@Example.COM "`
    осталась бы нерабочим логином и логическим дублем.
    """
    migration = load_migration(MIGRATION_PATH)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        users = build_users(connection)
        connection.execute(
            users.insert(),
            [{"id": 1, "email": " Legacy@Example.COM ", "full_name": "Наследие Прошлое"}],
        )

        with_operations(migration, Operations(MigrationContext.configure(connection))).upgrade()

        assert emails(connection, users) == ["legacy@example.com"]

        # Индекс по `lower(trim(email))` не пускает ни регистровый, ни пробельный дубль.
        for duplicate in ("LEGACY@example.com", "legacy@example.com "):
            with pytest.raises(IntegrityError):
                connection.execute(
                    users.insert(),
                    [{"id": 2, "email": duplicate, "full_name": "Дубль Адреса"}],
                )

    engine.dispose()


def test_downgrade_removes_only_the_index() -> None:
    migration = load_migration(MIGRATION_PATH)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        users = build_users(connection)
        connection.execute(
            users.insert(), [{"id": 1, "email": "Ivan@Example.COM", "full_name": "Иванов Иван"}]
        )
        operations = Operations(MigrationContext.configure(connection))
        with_operations(migration, operations).upgrade()
        with_operations(migration, operations).downgrade()

        # Откат снимает только схему: адрес остаётся каноническим, а логический
        # дубль снова записывается — индекса, который его запрещал, больше нет.
        assert emails(connection, users) == ["ivan@example.com"]
        connection.execute(
            users.insert(), [{"id": 2, "email": "IVAN@example.com", "full_name": "Дубль Адреса"}]
        )
        assert sorted(emails(connection, users)) == ["IVAN@example.com", "ivan@example.com"]

    engine.dispose()


def test_upgrade_refuses_to_guess_when_two_accounts_share_an_address() -> None:
    """Две учётные записи на один адрес — падение со списком и без правок данных."""
    migration = load_migration(MIGRATION_PATH)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        users = build_users(connection)
        connection.execute(
            users.insert(),
            [
                {"id": 7, "email": "Legacy@Example.COM", "full_name": "Первая Запись"},
                {"id": 9, "email": "legacy@example.com", "full_name": "Вторая Запись"},
                {"id": 4, "email": "other@example.com", "full_name": "Третья Запись"},
            ],
        )

        with pytest.raises(RuntimeError) as failure:
            with_operations(migration, Operations(MigrationContext.configure(connection))).upgrade()

        message = str(failure.value)
        assert "id=7 (Legacy@Example.COM)" in message
        assert "id=9 (legacy@example.com)" in message
        assert "other@example.com" not in message
        # Строки не тронуты: ревизия не выбирает, какую учётную запись переименовать.
        assert sorted(emails(connection, users)) == [
            "Legacy@Example.COM",
            "legacy@example.com",
            "other@example.com",
        ]

    engine.dispose()


def test_upgrade_detects_duplicates_that_differ_only_by_spaces() -> None:
    """`" Padded@Example.COM "` и `padded@example.com` — одна группа, падение без правок."""
    migration = load_migration(MIGRATION_PATH)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        users = build_users(connection)
        connection.execute(
            users.insert(),
            [
                {"id": 3, "email": " Padded@Example.COM ", "full_name": "Первая Запись"},
                {"id": 4, "email": "padded@example.com", "full_name": "Вторая Запись"},
            ],
        )

        with pytest.raises(RuntimeError) as failure:
            with_operations(migration, Operations(MigrationContext.configure(connection))).upgrade()

        message = str(failure.value)
        assert "id=3 ( Padded@Example.COM )" in message
        assert "id=4 (padded@example.com)" in message
        assert sorted(emails(connection, users)) == [
            " Padded@Example.COM ",
            "padded@example.com",
        ]

    engine.dispose()


def test_revision_tree_keeps_a_single_head() -> None:
    assert_single_head(VERSIONS.parent)
