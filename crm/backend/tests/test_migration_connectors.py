"""Миграции 0002_crm_phone_unique и 0003_crm_connectors: upgrade/downgrade."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"


def load(name: str) -> ModuleType:
    path = ALEMBIC_DIR / "versions" / name
    spec = spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module: ModuleType = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(connection: sa.Connection, name: str) -> ModuleType:
    module = load(name)
    module.op = Operations(MigrationContext.configure(connection))  # type: ignore[attr-defined]
    return module


def base_schema() -> tuple[sa.Engine, sa.Connection]:
    engine = sa.create_engine("sqlite://")
    connection = engine.connect()
    connection.begin()
    run(connection, "0001_crm_cards.py").upgrade()
    run(connection, "0002_card_settings_history.py").upgrade()
    return engine, connection


def test_phone_unique_migration_backfills_and_enforces_index() -> None:
    engine, connection = base_schema()
    try:
        cards = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
        connection.execute(
            cards.insert(),
            [
                {
                    "organization_id": 1,
                    "kind": "individual",
                    "name": "Иванов",
                    "phone": "8 (999) 000-00-01",
                },
                {
                    "organization_id": 1,
                    "kind": "individual",
                    "name": "Петров",
                    "phone": "+79990000002",
                },
                {
                    "organization_id": 1,
                    "kind": "legal_entity",
                    "name": "ООО",
                    "inn": "7707083893",
                    "phone": "+79990000001",
                },
            ],
        )
        phone = run(connection, "0002_crm_phone_unique.py")
        phone.upgrade()
        connection.commit()
        rows = (
            connection.execute(sa.text("SELECT name, phone_normalized FROM crm_cards ORDER BY id"))
            .mappings()
            .all()
        )
        assert rows == [
            {"name": "Иванов", "phone_normalized": "79990000001"},
            {"name": "Петров", "phone_normalized": "79990000002"},
            {"name": "ООО", "phone_normalized": None},
        ]
        migrated = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(
                migrated.insert().values(
                    organization_id=1,
                    kind="individual",
                    name="Дубль",
                    phone="+7 999 000 00 01",
                    phone_normalized="79990000001",
                )
            )
        connection.rollback()
        phone.downgrade()
        connection.commit()
        columns = {column["name"] for column in sa.inspect(connection).get_columns("crm_cards")}
        assert "phone_normalized" not in columns
    finally:
        connection.close()
        engine.dispose()


def test_phone_unique_migration_stops_on_duplicates_without_changes() -> None:
    engine, connection = base_schema()
    try:
        cards = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
        connection.execute(
            cards.insert(),
            [
                {
                    "organization_id": 1,
                    "kind": "individual",
                    "name": "Иванов",
                    "phone": "+79990000001",
                },
                {
                    "organization_id": 1,
                    "kind": "individual",
                    "name": "Дубль",
                    "phone": "8 (999) 000-00-01",
                },
                {
                    "organization_id": 2,
                    "kind": "individual",
                    "name": "Первый",
                    "phone": "+79990000001",
                },
                {
                    "organization_id": 2,
                    "kind": "individual",
                    "name": "Архив",
                    "phone": "9990000001",
                    "is_archived": True,
                },
                {
                    "organization_id": 1,
                    "kind": "legal_entity",
                    "name": "ООО «Ромашка»",
                    "inn": "7707083893",
                    "phone": "+79990000001",
                },
                {
                    "organization_id": 1,
                    "kind": "individual",
                    "name": "Уникальный",
                    "phone": "+79990000003",
                },
            ],
        )
        before = connection.execute(sa.select(cards).order_by(cards.c.id)).all()
        phone = run(connection, "0002_crm_phone_unique.py")
        with pytest.raises(RuntimeError) as error:
            phone.upgrade()
        assert str(error.value) == (
            "Найдено 2 дублей телефона среди CRM-карточек; "
            "устраните дубли перед применением миграции"
        )
        columns = {column["name"] for column in sa.inspect(connection).get_columns("crm_cards")}
        assert "phone_normalized" not in columns
        indexes = {index["name"] for index in sa.inspect(connection).get_indexes("crm_cards")}
        assert "uq_crm_cards_org_phone_individual" not in indexes
        after = connection.execute(sa.select(cards).order_by(cards.c.id)).all()
        assert after == before
    finally:
        connection.close()
        engine.dispose()


def test_connectors_migration_upgrade_and_downgrade_keeps_cards() -> None:
    engine, connection = base_schema()
    try:
        run(connection, "0002_crm_phone_unique.py").upgrade()
        connectors = run(connection, "0003_crm_connectors.py")
        connectors.upgrade()

        inspector = sa.inspect(connection)
        assert {"crm_connectors", "crm_connector_applications"} <= set(inspector.get_table_names())
        columns = {column["name"] for column in inspector.get_columns("crm_connectors")}
        assert {
            "id",
            "organization_id",
            "provider",
            "name",
            "client_id",
            "client_secret_encrypted",
            "fetch_limit",
            "is_active",
            "last_sync_at",
            "last_error",
            "sync_cursor",
            "sync_updated_at_from",
            "sync_requested_at",
            "created_by_id",
            "created_at",
            "updated_at",
        } <= columns
        app_columns = {
            column["name"] for column in inspector.get_columns("crm_connector_applications")
        }
        assert {
            "id",
            "connector_id",
            "external_id",
            "card_id",
            "external_updated_at",
            "created_at",
            "updated_at",
        } <= app_columns
        indexes = {index["name"] for index in inspector.get_indexes("crm_connectors")}
        assert "ix_crm_connectors_organization_id" in indexes
        card = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
        connection.execute(
            card.insert().values(
                organization_id=1,
                kind="individual",
                name="Иванов",
                phone="+79990000001",
                phone_normalized="79990000001",
            )
        )
        connectors.downgrade()
        tables = set(sa.inspect(connection).get_table_names())
        assert "crm_connectors" not in tables
        assert "crm_connector_applications" not in tables
        assert "crm_cards" in tables
        count = connection.execute(sa.text("SELECT count(*) FROM crm_cards")).scalar()
        assert count == 1
    finally:
        connection.close()
        engine.dispose()
