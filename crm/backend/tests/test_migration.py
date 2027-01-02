"""Ревизия `0001_crm_cards`: таблица, индексы, архив и повторный цикл."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from app.models.crm import CrmCard

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"
MIGRATION_PATH = ALEMBIC_DIR / "versions" / "0001_crm_cards.py"
REVISION = "0001_crm_cards"


def load_migration(path: Path) -> ModuleType:
    spec = spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module: ModuleType = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def with_operations(module: ModuleType, operations: Operations) -> ModuleType:
    setattr(module, "op", operations)  # noqa: B010 - подмена `op` как делает alembic
    return module


def migration() -> ModuleType:
    return load_migration(MIGRATION_PATH)


def test_revision_has_no_parent_and_single_head() -> None:
    module = migration()
    assert module.revision == REVISION
    assert module.down_revision is None
    scripts = ScriptDirectory(str(ALEMBIC_DIR))
    assert scripts.get_heads() == ["0005_crm_responsible"]
    assert scripts.get_revision("0002_card_settings_history").down_revision == REVISION
    assert (
        scripts.get_revision("0002_crm_phone_unique").down_revision == "0002_card_settings_history"
    )
    assert scripts.get_revision("0003_crm_connectors").down_revision == "0002_crm_phone_unique"
    assert scripts.get_revision("0004_crm_statuses_funnels").down_revision == "0003_crm_connectors"
    assert scripts.get_revision("0005_crm_responsible").down_revision == "0004_crm_statuses_funnels"


def test_model_declares_archive_column_and_status_foreign_key() -> None:
    table = CrmCard.__table__
    assert isinstance(table, sa.Table)
    assert table.name == "crm_cards"
    column = table.columns["is_archived"]
    assert isinstance(column.type, sa.Boolean)
    assert column.nullable is False
    assert column.default is not None
    assert column.server_default is not None
    foreign_keys = list(table.foreign_keys)
    assert len(foreign_keys) == 1
    assert foreign_keys[0].column.table.name == "crm_statuses"
    assert foreign_keys[0].column.name == "id"
    assert foreign_keys[0].ondelete == "SET NULL"
    assert table.columns["status_id"].nullable is True
    assert "ck_crm_cards_kind" in {constraint.name for constraint in table.constraints}
    assert "ix_crm_cards_organization_created_id" in {index.name for index in table.indexes}
    assert "ix_crm_cards_status_id" in {index.name for index in table.indexes}


def test_upgrade_downgrade_and_repeated_cycle() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        module = with_operations(migration(), Operations(MigrationContext.configure(connection)))

        module.upgrade()

        inspector = sa.inspect(connection)
        columns = {column["name"]: column for column in inspector.get_columns("crm_cards")}
        assert {
            "id",
            "organization_id",
            "created_by_id",
            "kind",
            "name",
            "inn",
            "phone",
            "email",
            "is_archived",
            "created_at",
        } <= set(columns)
        assert columns["is_archived"]["nullable"] is False
        assert columns["organization_id"]["nullable"] is False
        assert columns["created_by_id"]["nullable"] is True
        indexes = {index["name"] for index in inspector.get_indexes("crm_cards")}
        assert {
            "ix_crm_cards_organization_id",
            "ix_crm_cards_organization_created_id",
        } <= indexes
        assert inspector.get_foreign_keys("crm_cards") == []

        cards = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
        connection.execute(
            cards.insert(),
            [
                {
                    "organization_id": 1,
                    "created_by_id": 7,
                    "kind": "individual",
                    "name": "Иванов Иван",
                    "inn": None,
                    "phone": "+79990000000",
                    "email": None,
                    "is_archived": False,
                },
                {
                    "organization_id": 1,
                    "created_by_id": None,
                    "kind": "legal_entity",
                    "name": "ООО «Ромашка»",
                    "inn": "7707083893",
                    "phone": None,
                    "email": None,
                    "is_archived": True,
                },
            ],
        )
        rows = connection.execute(sa.select(cards).order_by(cards.c.id)).mappings().all()
        assert len(rows) == 2
        assert rows[0]["is_archived"] is False
        assert rows[1]["is_archived"] is True
        assert rows[0]["organization_id"] == 1
        assert rows[0]["created_by_id"] == 7

        extension = with_operations(
            load_migration(ALEMBIC_DIR / "versions" / "0002_card_settings_history.py"),
            Operations(MigrationContext.configure(connection)),
        )
        for _ in range(2):
            extension.upgrade()
            upgraded = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
            saved = connection.execute(sa.select(upgraded).order_by(upgraded.c.id)).mappings().all()
            for old, new in zip(rows, saved, strict=True):
                assert dict(new) == {**old, "custom_values": {}, "revision": 1}
            assert {"crm_card_events", "crm_card_settings"} <= set(
                sa.inspect(connection).get_table_names()
            )
            extension.downgrade()

        module.downgrade()

        assert "crm_cards" not in sa.inspect(connection).get_table_names()

        module.upgrade()

        assert "crm_cards" in sa.inspect(connection).get_table_names()
        fresh = sa.Table("crm_cards", sa.MetaData(), autoload_with=connection)
        connection.execute(
            fresh.insert().values(
                organization_id=2,
                created_by_id=None,
                kind="individual",
                name="Петров Пётр",
                inn=None,
                phone="+79991111111",
                email=None,
            )
        )
        row = connection.execute(sa.select(fresh)).mappings().one()
        assert row["is_archived"] is False
    engine.dispose()
