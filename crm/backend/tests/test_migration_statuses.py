"""Миграция 0004_crm_statuses_funnels: перенос stage в статусы и обратный откат."""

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


def schema_before_statuses() -> tuple[sa.Engine, sa.Connection]:
    engine = sa.create_engine("sqlite://")
    connection = engine.connect()
    connection.begin()
    run(connection, "0001_crm_cards.py").upgrade()
    run(connection, "0002_card_settings_history.py").upgrade()
    run(connection, "0002_crm_phone_unique.py").upgrade()
    run(connection, "0003_crm_connectors.py").upgrade()
    return engine, connection


def seed(connection: sa.Connection) -> None:
    cards = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
    settings = sa.Table("crm_card_settings", sa.MetaData(), autoload_with=connection)
    connection.execute(
        settings.insert(),
        [
            {
                "organization_id": 1,
                "revision": 3,
                "fields": [
                    {"id": "name", "title": "ФИО", "format": "text"},
                    {"id": "phone", "title": "Телефон", "format": "tel"},
                    {
                        "id": "stage",
                        "title": "Статус",
                        "format": "select",
                        "options": ["Новый", "В работе", " новый ", "Договор заключён"],
                    },
                    {"id": "city", "title": "Город", "format": "text"},
                ],
                "tile_field_ids": ["phone", "stage"],
            },
            {
                "organization_id": 3,
                "revision": 1,
                "fields": [
                    {
                        "id": "stage",
                        "title": "Статус",
                        "format": "select",
                        "options": [],
                    }
                ],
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
                "custom_values": {"stage": "  в  работе ", "city": "Тула"},
            },
            {
                "organization_id": 1,
                "kind": "individual",
                "name": "Неизвестный статус",
                "phone": "+79990000002",
                "custom_values": {"stage": "Удалённый", "city": "Клин"},
            },
            {
                "organization_id": 1,
                "kind": "individual",
                "name": "Без статуса",
                "phone": "+79990000003",
                "custom_values": {"city": "Сочи"},
            },
            {
                "organization_id": 2,
                "kind": "individual",
                "name": "Карточка новой организации",
                "phone": "+79990000004",
                "custom_values": {},
            },
        ],
    )


def test_migration_moves_stage_to_statuses_and_downgrades() -> None:
    engine, connection = schema_before_statuses()
    try:
        seed(connection)
        migration = run(connection, "0004_crm_statuses_funnels.py")
        migration.upgrade()
        connection.commit()

        inspector = sa.inspect(connection)
        tables = set(inspector.get_table_names())
        assert {"crm_statuses", "crm_funnels", "crm_funnel_statuses"} <= tables
        card_columns = {column["name"] for column in inspector.get_columns("crm_cards")}
        assert "status_id" in card_columns
        card_indexes = {index["name"] for index in inspector.get_indexes("crm_cards")}
        assert "ix_crm_cards_status_id" in card_indexes

        statuses = sa.Table("crm_statuses", sa.MetaData(), autoload_with=connection)
        funnels = sa.Table("crm_funnels", sa.MetaData(), autoload_with=connection)
        funnel_statuses = sa.Table("crm_funnel_statuses", sa.MetaData(), autoload_with=connection)
        cards = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
        settings = sa.Table("crm_card_settings", sa.MetaData(), autoload_with=connection)

        status_rows = connection.execute(
            sa.select(statuses.c.id, statuses.c.organization_id, statuses.c.name).order_by(
                statuses.c.id
            )
        ).all()
        assert [(row.organization_id, row.name) for row in status_rows] == [
            (1, "Новый"),
            (1, "В работе"),
            (1, "Договор заключён"),
            (2, "Новый"),
            (2, "В работе"),
            (2, "Договор заключён"),
            (3, "Новый"),
            (3, "В работе"),
            (3, "Договор заключён"),
        ]

        funnel_rows = connection.execute(
            sa.select(funnels.c.id, funnels.c.organization_id, funnels.c.name).order_by(
                funnels.c.id
            )
        ).all()
        assert [(row.organization_id, row.name) for row in funnel_rows] == [
            (1, "Основная воронка"),
            (2, "Основная воронка"),
            (3, "Основная воронка"),
        ]
        stages = connection.execute(
            sa.select(
                funnel_statuses.c.funnel_id,
                funnel_statuses.c.status_id,
                funnel_statuses.c.position,
            ).order_by(funnel_statuses.c.funnel_id, funnel_statuses.c.position)
        ).all()
        org_statuses = {
            org: [row.id for row in status_rows if row.organization_id == org] for org in (1, 2, 3)
        }
        assert [stage.status_id for stage in stages if stage.funnel_id == funnel_rows[0].id] == (
            org_statuses[1]
        )
        assert [stage.status_id for stage in stages if stage.funnel_id == funnel_rows[1].id] == (
            org_statuses[2]
        )
        assert [stage.status_id for stage in stages if stage.funnel_id == funnel_rows[2].id] == (
            org_statuses[3]
        )

        card_rows = connection.execute(
            sa.select(cards.c.id, cards.c.name, cards.c.custom_values, cards.c.status_id).order_by(
                cards.c.id
            )
        ).all()
        status_names = {row.id: row.name for row in status_rows}
        assert card_rows[0].status_id is not None
        assert status_names[card_rows[0].status_id] == "В работе"
        assert card_rows[0].custom_values == {"city": "Тула"}
        assert card_rows[1].status_id is None
        assert card_rows[1].custom_values == {"city": "Клин"}
        assert card_rows[2].status_id is None
        assert card_rows[2].custom_values == {"city": "Сочи"}
        assert card_rows[3].status_id is None
        assert card_rows[3].custom_values == {}

        settings_rows = connection.execute(
            sa.select(settings.c.organization_id, settings.c.fields, settings.c.tile_field_ids)
        ).all()
        org1_settings = next(row for row in settings_rows if row.organization_id == 1)
        assert [field["id"] for field in org1_settings.fields] == ["name", "phone", "city"]
        assert org1_settings.tile_field_ids == ["phone"]
        org3_settings = next(row for row in settings_rows if row.organization_id == 3)
        assert org3_settings.fields == []
        assert org3_settings.tile_field_ids == []

        migration.downgrade()
        connection.commit()

        inspector = sa.inspect(connection)
        assert "crm_statuses" not in inspector.get_table_names()
        assert "crm_funnels" not in inspector.get_table_names()
        assert "crm_funnel_statuses" not in inspector.get_table_names()
        restored_columns = {column["name"] for column in inspector.get_columns("crm_cards")}
        assert "status_id" not in restored_columns

        restored_cards_table = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
        restored_cards = connection.execute(
            sa.select(restored_cards_table.c.name, restored_cards_table.c.custom_values).order_by(
                restored_cards_table.c.id
            )
        ).all()
        assert restored_cards[0].name == "Первый"
        assert restored_cards[0].custom_values == {"city": "Тула", "stage": "В работе"}
        assert restored_cards[1].custom_values == {"city": "Клин"}
        assert restored_cards[2].custom_values == {"city": "Сочи"}
        assert restored_cards[3].custom_values == {}

        restored_settings_table = sa.Table(
            "crm_card_settings", sa.MetaData(), autoload_with=connection
        )
        restored_settings = connection.execute(
            sa.select(
                restored_settings_table.c.organization_id, restored_settings_table.c.fields
            ).order_by(restored_settings_table.c.organization_id)
        ).all()
        org1_fields = restored_settings[0].fields
        stage_field = next(field for field in org1_fields if field["id"] == "stage")
        assert stage_field["options"] == ["Новый", "В работе", "Договор заключён"]
        org3_fields = restored_settings[1].fields
        assert any(field["id"] == "stage" for field in org3_fields)
    finally:
        connection.close()
        engine.dispose()
