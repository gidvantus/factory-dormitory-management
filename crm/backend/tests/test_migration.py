"""Миграции CRM, сохранность данных и откат изменений схемы."""

from collections.abc import Iterator
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory

from alembic import command
from app.config import get_settings
from app.models.crm import CrmCard

ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"
MIGRATION_PATH = ALEMBIC_DIR / "versions" / "0001_crm_cards.py"
REVISION = "0001_crm_cards"
SETTINGS_REVISION = "0002_card_settings_history"
PHONE_REVISION = "0002_crm_phone_unique"
PHONE_INDEX = "uq_crm_cards_org_phone_individual"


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
    assert scripts.get_heads() == ["0003_merge_crm_cards"]
    assert scripts.get_revision(SETTINGS_REVISION).down_revision == REVISION
    assert scripts.get_revision(PHONE_REVISION).down_revision == REVISION


def test_model_declares_archive_column_and_no_foreign_keys() -> None:
    table = CrmCard.__table__
    assert isinstance(table, sa.Table)
    assert table.name == "crm_cards"
    column = table.columns["is_archived"]
    assert isinstance(column.type, sa.Boolean)
    assert column.nullable is False
    assert column.default is not None
    assert column.server_default is not None
    assert list(table.foreign_keys) == []
    assert "ck_crm_cards_kind" in {constraint.name for constraint in table.constraints}
    assert "ix_crm_cards_organization_created_id" in {index.name for index in table.indexes}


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


@pytest.fixture
def migration_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Config, sa.Engine]]:
    config = Config()
    config.set_main_option("script_location", str(ALEMBIC_DIR))
    url = f"sqlite:///{tmp_path / 'crm.db'}"
    monkeypatch.setattr(get_settings(), "crm_database_url", url)
    engine = sa.create_engine(url)
    try:
        yield config, engine
    finally:
        engine.dispose()


def test_phone_index_on_empty_database(migration_db: tuple[Config, sa.Engine]) -> None:
    config, engine = migration_db
    command.upgrade(config, "head")
    inspector = sa.inspect(engine)
    assert {"crm_card_events", "crm_card_settings"} <= set(inspector.get_table_names())
    columns = {column["name"]: column for column in inspector.get_columns("crm_cards")}
    assert columns["phone_normalized"]["nullable"]
    assert columns["phone_normalized"]["type"].length == 20
    index = next(i for i in inspector.get_indexes("crm_cards") if i["name"] == PHONE_INDEX)
    assert index["unique"]
    assert index["column_names"] == ["organization_id", "phone_normalized"]
    assert str(index["dialect_options"]["sqlite_where"]) == (
        "kind = 'individual' AND phone_normalized IS NOT NULL"
    )


def test_phone_backfill_and_downgrade(migration_db: tuple[Config, sa.Engine]) -> None:
    config, engine = migration_db
    command.upgrade(config, SETTINGS_REVISION)
    cards = sa.Table("crm_cards", sa.MetaData(), autoload_with=engine)
    with engine.begin() as connection:
        connection.execute(
            cards.insert().values(name="Контакт"),
            [
                {"organization_id": 1, "kind": "individual", "phone": "8 (921) 555-18-42"},
                {"organization_id": 2, "kind": "individual", "phone": "921 555 18 42"},
                {"organization_id": 1, "kind": "individual", "phone": "+44 20 1234 5678"},
                {"organization_id": 1, "kind": "legal_entity", "phone": "+79215551842"},
                {"organization_id": 1, "kind": "individual", "phone": None},
                {"organization_id": 1, "kind": "individual", "phone": "  "},
            ],
        )
        original = connection.execute(sa.select(cards).order_by(cards.c.id)).all()

    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.execute(sa.select(cards).order_by(cards.c.id)).all() == original
        assert connection.scalars(
            sa.text("SELECT phone_normalized FROM crm_cards ORDER BY id")
        ).all() == ["79215551842", "79215551842", "442012345678", None, None, None]
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(
                sa.text(
                    "INSERT INTO crm_cards (organization_id, kind, name, phone_normalized) "
                    "VALUES (1, 'individual', 'Дубль', '79215551842')"
                )
            )

    command.downgrade(config, REVISION)
    inspector = sa.inspect(engine)
    assert "phone_normalized" not in {c["name"] for c in inspector.get_columns("crm_cards")}
    assert PHONE_INDEX not in {i["name"] for i in inspector.get_indexes("crm_cards")}
    command.upgrade(config, "head")


@pytest.mark.parametrize("start", [REVISION, SETTINGS_REVISION])
def test_duplicate_phones_leave_database_unchanged(
    migration_db: tuple[Config, sa.Engine], start: str
) -> None:
    config, engine = migration_db
    command.upgrade(config, start)
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO crm_cards (organization_id, kind, name, phone, is_archived) VALUES "
                "(1, 'individual', 'Первый', '+7 (921) 555-18-42', false), "
                "(1, 'individual', 'Архив', '8 921 555 18 42', true), "
                "(2, 'individual', 'Второй', '9215551842', false), "
                "(2, 'individual', 'Третий', '+79215551842', false)"
            )
        )
        original = list(connection.connection.driver_connection.iterdump())

    with pytest.raises(RuntimeError) as error:
        command.upgrade(config, "head")
    assert str(error.value) == (
        "Найдено 2 дублей телефона среди CRM-карточек; устраните дубли перед применением миграции"
    )
    with engine.connect() as connection:
        assert list(connection.connection.driver_connection.iterdump()) == original
