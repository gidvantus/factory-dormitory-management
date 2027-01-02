"""Миграция 0005_crm_responsible: колонки ответственного и перенос manager."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"


def run(connection: sa.Connection, name: str) -> ModuleType:
    path = ALEMBIC_DIR / "versions" / name
    spec = spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module: ModuleType = module_from_spec(spec)
    spec.loader.exec_module(module)
    module.op = Operations(MigrationContext.configure(connection))  # type: ignore[attr-defined]
    return module


def schema_before_responsible() -> tuple[sa.Engine, sa.Connection]:
    engine = sa.create_engine("sqlite://")
    connection = engine.connect()
    connection.begin()
    run(connection, "0001_crm_cards.py").upgrade()
    run(connection, "0002_card_settings_history.py").upgrade()
    run(connection, "0002_crm_phone_unique.py").upgrade()
    run(connection, "0003_crm_connectors.py").upgrade()
    run(connection, "0004_crm_statuses_funnels.py").upgrade()
    return engine, connection


def seed(connection: sa.Connection) -> None:
    cards = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
    settings = sa.Table("crm_card_settings", sa.MetaData(), autoload_with=connection)
    connection.execute(
        settings.insert(),
        [
            {
                "organization_id": 1,
                "revision": 4,
                "fields": [
                    {"id": "name", "title": "ФИО", "format": "text"},
                    {"id": "phone", "title": "Телефон", "format": "tel"},
                    {"id": "manager", "title": "Ответственный", "format": "text"},
                    {"id": "beds", "title": "Количество мест", "format": "number"},
                ],
                "tile_field_ids": ["phone", "manager"],
            },
            {
                "organization_id": 2,
                "revision": 1,
                "fields": [{"id": "name", "title": "ФИО", "format": "text"}],
                "tile_field_ids": [],
            },
        ],
    )
    connection.execute(
        cards.insert(),
        [
            {
                "organization_id": 1,
                "kind": "individual",
                "name": "Первый",
                "phone": "+79990000001",
                "custom_values": {"manager": "Петров Иван", "beds": "12"},
            },
            {
                "organization_id": 1,
                "kind": "individual",
                "name": "Без ответственного",
                "phone": "+79990000002",
                "custom_values": {"beds": "3"},
            },
            {
                "organization_id": 2,
                "kind": "individual",
                "name": "Другая организация",
                "phone": "+79990000003",
                "custom_values": {"manager": "Чужой"},
            },
        ],
    )


def test_migration_moves_manager_and_downgrades() -> None:
    engine, connection = schema_before_responsible()
    try:
        seed(connection)
        migration = run(connection, "0005_crm_responsible.py")
        migration.upgrade()
        connection.commit()

        inspector = sa.inspect(connection)
        settings_columns = {column["name"] for column in inspector.get_columns("crm_card_settings")}
        assert "responsible_role_id" in settings_columns
        card_columns = {column["name"] for column in inspector.get_columns("crm_cards")}
        assert {"responsible_user_id", "responsible_name"} <= card_columns
        card_indexes = {index["name"] for index in inspector.get_indexes("crm_cards")}
        assert "ix_crm_cards_responsible_user_id" in card_indexes

        cards = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
        settings = sa.Table("crm_card_settings", sa.MetaData(), autoload_with=connection)
        rows = connection.execute(
            sa.select(cards.c.id, cards.c.custom_values).order_by(cards.c.id)
        ).all()
        assert rows[0].custom_values == {"beds": "12"}
        assert rows[1].custom_values == {"beds": "3"}
        assert rows[2].custom_values == {}
        settings_rows = connection.execute(
            sa.select(settings.c.organization_id, settings.c.fields, settings.c.tile_field_ids)
        ).all()
        assert settings_rows[0].fields == [
            {"id": "name", "title": "ФИО", "format": "text"},
            {"id": "phone", "title": "Телефон", "format": "tel"},
            {"id": "beds", "title": "Количество мест", "format": "number"},
        ]
        assert settings_rows[0].tile_field_ids == ["phone"]
        assert settings_rows[1].fields == [{"id": "name", "title": "ФИО", "format": "text"}]

        connection.execute(
            cards.update().where(cards.c.id == rows[0].id).values(responsible_name="Иванов Иван")
        )
        connection.execute(
            cards.update()
            .where(cards.c.id == rows[1].id)
            .values(responsible_user_id=5, responsible_name="Петров Пётр")
        )
        migration.downgrade()
        connection.commit()

        inspector = sa.inspect(connection)
        settings_columns = {column["name"] for column in inspector.get_columns("crm_card_settings")}
        assert "responsible_role_id" not in settings_columns
        card_columns = {column["name"] for column in inspector.get_columns("crm_cards")}
        assert "responsible_user_id" not in card_columns
        assert "responsible_name" not in card_columns

        settings_rows = connection.execute(
            sa.select(settings.c.organization_id, settings.c.fields).order_by(
                settings.c.organization_id
            )
        ).all()
        by_org = {row.organization_id: row.fields for row in settings_rows}
        assert {"id": "manager", "title": "Ответственный", "format": "text"} in by_org[1]
        assert sum(1 for field in by_org[1] if field["id"] == "manager") == 1
        assert {"id": "manager", "title": "Ответственный", "format": "text"} in by_org[2]

        rows = connection.execute(
            sa.select(cards.c.id, cards.c.custom_values).order_by(cards.c.id)
        ).all()
        assert rows[0].custom_values == {"beds": "12", "manager": "Иванов Иван"}
        assert rows[1].custom_values == {"beds": "3", "manager": "Петров Пётр"}
        assert rows[2].custom_values == {}

        migration.upgrade()
        connection.commit()
        card_columns = {
            column["name"] for column in sa.inspect(connection).get_columns("crm_cards")
        }
        assert {"responsible_user_id", "responsible_name"} <= card_columns
    finally:
        connection.close()
        engine.dispose()
