"""Миграция 0093: организация карточки и форма табельного номера (#339).

Backfill — единственный необратимый шаг ревизии: от него зависит видимость
старых карточек. Проверяется, что организация берётся из общежития строки-
источника или события, а форма номера совпадает с моделью и сохраняет ведущие
нули.
"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa

from app.models.personnel import normalized_personnel_number


def load_migration() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[1] / "alembic/versions/0093_employee_personnel_numbers.py"
    )
    spec = spec_from_file_location("employee_personnel_numbers_migration", path)
    assert spec and spec.loader
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_backfill_organization_and_number_form() -> None:
    migration = load_migration()
    for value in (" 007 ", "AbC", "", None, "Т-10"):
        assert migration.normalized_personnel_number(value) == normalized_personnel_number(value)

    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    employees = sa.Table(
        "employees",
        metadata,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("personnel_number", sa.String(40)),
        sa.Column("personnel_number_norm", sa.String(40), nullable=False, server_default=""),
        sa.Column("organization_id", sa.Integer()),
    )
    sa.Table(
        "dormitories",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer()),
    )
    for name in (
        "residents",
        "archive_entries",
        "custom_tab_entries",
        "personnel_inflow",
        "personnel_outflow",
        "employee_events",
    ):
        sa.Table(
            name,
            metadata,
            sa.Column("employee_id", sa.String()),
            sa.Column("dormitory_id", sa.Integer()),
        )

    with engine.begin() as connection:
        metadata.create_all(connection)
        connection.execute(
            employees.insert(),
            [
                {"id": "e1", "personnel_number": " 007 "},
                {"id": "e2", "personnel_number": "Abc"},
                {"id": "e3", "personnel_number": None},
                {"id": "e4", "personnel_number": "X" * 40},
                {"id": "e5", "personnel_number": "   "},
            ],
        )
        connection.execute(
            sa.text("INSERT INTO dormitories (id, organization_id) VALUES (1, 10), (2, 20)")
        )
        connection.execute(
            sa.text("INSERT INTO residents (employee_id, dormitory_id) VALUES ('e1', 1)")
        )
        connection.execute(
            sa.text(
                "INSERT INTO employee_events (employee_id, dormitory_id) "
                "VALUES ('e2', 2), ('e3', NULL), ('e1', 2)"
            )
        )
        connection.execute(
            sa.text("INSERT INTO archive_entries (employee_id, dormitory_id) VALUES ('e4', 1)")
        )

        migration._backfill_organization(connection)
        migration._backfill_numbers(connection)

        table = sa.Table("employees", sa.MetaData(), autoload_with=connection)
        rows = {
            row.id: (row.organization_id, row.personnel_number_norm)
            for row in connection.execute(sa.select(table))
        }
        assert rows == {
            "e1": (10, "007"),
            "e2": (20, "abc"),
            "e3": (None, ""),
            "e4": (10, "x" * 40),
            "e5": (None, ""),
        }
    engine.dispose()
