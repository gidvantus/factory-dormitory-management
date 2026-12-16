"""Миграция 0096: заполнение системных ФИО/Т·н/телефона (#366)."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa

from app.system_identity import name_key


def load_migration() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[1] / "alembic/versions/0096_system_identity_from_card.py"
    )
    spec = spec_from_file_location("system_identity_migration", path)
    assert spec and spec.loader
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def schema() -> sa.MetaData:
    metadata = sa.MetaData()
    sa.Table("dormitories", metadata, sa.Column("id", sa.Integer(), primary_key=True))
    sa.Table(
        "employees",
        metadata,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("full_name", sa.String(255)),
        sa.Column("personnel_number", sa.String(40)),
        sa.Column("phone", sa.String(30)),
    )
    sa.Table(
        "table_columns",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("dormitory_id", sa.Integer()),
        sa.Column("table_key", sa.String()),
        sa.Column("name", sa.String()),
        sa.Column("kind", sa.String()),
        sa.Column("position", sa.Integer()),
        sa.Column("archived", sa.Boolean()),
        sa.Column("builtin_key", sa.String()),
    )
    sa.Table(
        "residents",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("dormitory_id", sa.Integer()),
        sa.Column("employee_id", sa.String()),
        sa.Column("full_name", sa.String()),
        sa.Column("personnel_number", sa.String()),
        sa.Column("phone", sa.String()),
        sa.Column("custom_values", sa.JSON()),
    )
    for name in ("personnel_inflow", "personnel_outflow"):
        sa.Table(
            name,
            metadata,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("dormitory_id", sa.Integer()),
            sa.Column("employee_id", sa.String()),
            sa.Column("full_name", sa.String()),
            sa.Column("personnel_number", sa.String()),
            sa.Column("custom_values", sa.JSON()),
        )
    return metadata


def test_migration_fills_card_old_columns_and_resident_phone() -> None:
    migration = load_migration()
    for value in ("ФИО", "Ф.И.О.", "Т/Н", "Т.н.", "Телефон", "телефон"):
        assert migration.name_key(value) == name_key(value)

    engine = sa.create_engine("sqlite://")
    metadata = schema()
    with engine.begin() as connection:
        metadata.create_all(connection)
        connection.execute(sa.text("INSERT INTO dormitories (id) VALUES (1)"))
        employees_table = sa.Table("employees", metadata, autoload_with=connection)
        connection.execute(
            employees_table.insert(),
            [
                {
                    "id": "carded",
                    "full_name": "Карточка Имя",
                    "personnel_number": "CARD-1",
                    "phone": "+70000000001",
                },
                {"id": "blank", "full_name": None, "personnel_number": None, "phone": None},
                {"id": "nophone", "full_name": None, "personnel_number": None, "phone": None},
            ],
        )
        columns = [
            (1, "residents", "ФИО", "text", 90, 0),
            (2, "residents", "Т/Н", "text", 91, 0),
            (3, "residents", "Телефон", "text", 92, 0),
            (4, "inflow", "ФИО", "text", 90, 0),
            (5, "inflow", "Телефон", "text", 91, 0),
            (6, "outflow", "ФИО", "text", 90, 0),
            (7, "outflow", "Телефон", "text", 91, 0),
        ]
        for row in columns:
            connection.execute(
                sa.text(
                    "INSERT INTO table_columns "
                    "(id, dormitory_id, table_key, name, kind, position, archived, builtin_key) "
                    "VALUES (:id, 1, :table_key, :name, :kind, :position, :archived, NULL)"
                ),
                dict(
                    zip(
                        ("id", "table_key", "name", "kind", "position", "archived"),
                        row,
                        strict=True,
                    )
                ),
            )
        connection.execute(
            sa.text(
                "INSERT INTO residents "
                "(id, dormitory_id, employee_id, full_name, personnel_number, phone, "
                "custom_values) "
                "VALUES "
                '(1, 1, \'carded\', NULL, NULL, NULL, \'{"1": "Старое", "2": "OLD-1", '
                '"3": "+70001111111"}\'), '
                "(2, 1, 'blank', 'Текущее Имя', 'CUR-2', NULL, '{\"1\": \"Второе Имя\", "
                '"2": "OLD-2", "3": "+70003333333"}\')'
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO personnel_inflow "
                "(id, dormitory_id, employee_id, full_name, personnel_number, custom_values) "
                "VALUES (1, 1, 'blank', NULL, NULL, '{\"4\": \"Приток Второй\"}'), "
                "(2, 1, 'nophone', NULL, NULL, '{\"4\": \"Приток Без Телефона\"}')"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO personnel_outflow "
                "(id, dormitory_id, employee_id, full_name, personnel_number, custom_values) "
                'VALUES (1, 1, \'blank\', NULL, NULL, \'{"6": "Отток", "7": "+70009999999"}\')'
            )
        )

        employees = {
            row.id: {
                "full_name": row.full_name,
                "personnel_number": row.personnel_number,
                "phone": row.phone,
            }
            for row in connection.execute(sa.select(employees_table))
        }
        migration.fill_dormitory(connection, employees, 1)

        residents_table = sa.Table("residents", metadata, autoload_with=connection)
        residents = {row.id: row for row in connection.execute(sa.select(residents_table))}
        assert residents[1].full_name == "Карточка Имя"
        assert residents[1].personnel_number == "CARD-1"
        assert residents[1].phone == "+70000000001"
        assert residents[2].full_name == "Второе Имя"
        assert residents[2].personnel_number == "OLD-2"
        assert residents[2].phone == "+70003333333"

        inflow_table = sa.Table("personnel_inflow", metadata, autoload_with=connection)
        inflows = {row.id: row for row in connection.execute(sa.select(inflow_table))}
        assert inflows[1].full_name == "Приток Второй"
        assert inflows[1].custom_values["5"] == "+70003333333"
        # Телефона нет ни у карточки, ни у проживающих, но ФИО всё равно заполняется.
        assert inflows[2].full_name == "Приток Без Телефона"
        assert "5" not in inflows[2].custom_values

        outflow_table = sa.Table("personnel_outflow", metadata, autoload_with=connection)
        outflow = connection.execute(sa.select(outflow_table)).one()
        assert outflow.full_name == "Отток"
        assert outflow.custom_values["7"] == "+70009999999"

        # Повторный прогон ничего не меняет.
        again = migration.fill_dormitory(connection, employees, 1)
        assert again == {
            "full_name": 0,
            "personnel_number": 0,
            "phone": 0,
            "conflicts": 0,
            "skipped": 0,
        }
    engine.dispose()
