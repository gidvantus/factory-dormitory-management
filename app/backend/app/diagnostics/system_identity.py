"""Сухой прогон заполнения системных ФИО, Т·н и телефона (#366).

Показывает по каждому общежитию, сколько строк получили бы данные из карточки
или старых столбцов при следующем `alembic upgrade`. Ничего не пишет: сессия
закрывается без коммита, а `plan_table` только читает.

    python -m app.diagnostics.system_identity
    python -m app.diagnostics.system_identity --json
    python -m app.diagnostics.system_identity --dormitory 12

Коды выхода: `0` — отчёт напечатан, `1` — ошибка запуска.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import db as db_module
from app.models.dormitory import Dormitory
from app.system_identity import TABLES, TablePlan, plan_table

EXIT_OK = 0
EXIT_ERROR = 1


@dataclass
class DormitoryReport:
    id: int
    name: str
    tables: list[TablePlan] = field(default_factory=list)

    @property
    def would_change(self) -> int:
        return sum(len(plan.updates) for plan in self.tables)

    def as_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "would_change": self.would_change,
            "tables": [
                {
                    "table_key": plan.table_key,
                    "rows": plan.rows,
                    "would_change": len(plan.updates),
                    "conflicts": plan.conflicts,
                    "skipped_no_phone_column": plan.skipped_no_phone_column,
                }
                for plan in self.tables
            ],
        }

    def render(self) -> str:
        lines = [f"{self.name} (#{self.id}): изменилось бы {self.would_change}"]
        for plan in self.tables:
            lines.append(
                f"  {plan.table_key}: строк {plan.rows}, "
                f"изменилось бы {len(plan.updates)}, "
                f"конфликтов {len(plan.conflicts)}, "
                f"без канонического телефона {plan.skipped_no_phone_column}"
            )
        return "\n".join(lines)


@dataclass
class DiagnosticReport:
    dormitories: list[DormitoryReport] = field(default_factory=list)

    @property
    def would_change(self) -> int:
        return sum(item.would_change for item in self.dormitories)

    def as_json(self) -> dict[str, Any]:
        return {
            "would_change": self.would_change,
            "dormitories": [item.as_json() for item in self.dormitories],
        }

    def render_text(self) -> str:
        if not self.dormitories:
            return "Общежитий нет: заполнять нечего."
        return "\n".join(item.render() for item in self.dormitories)


def build_report(session: Session, dormitory_id: int | None = None) -> DiagnosticReport:
    """Собрать отчёт по базе. Только чтение, без записи."""
    statement = select(Dormitory).order_by(Dormitory.id)
    if dormitory_id is not None:
        statement = statement.where(Dormitory.id == dormitory_id)
    report = DiagnosticReport()
    for dormitory in session.scalars(statement):
        item = DormitoryReport(id=dormitory.id, name=dormitory.name)
        item.tables = [plan_table(session, dormitory.id, key) for key in TABLES]
        report.dormitories.append(item)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.diagnostics.system_identity",
        description=(
            "Показывает, сколько строк получили бы системные ФИО, Т·н и телефон "
            "из карточки и старых столбцов. Ничего не меняет."
        ),
    )
    parser.add_argument("--json", action="store_true", help="напечатать отчёт структурой JSON")
    parser.add_argument("--dormitory", type=int, help="проверить только одно общежитие по id")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа `python -m app.diagnostics.system_identity`."""
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as error:
        return EXIT_ERROR if error.code else EXIT_OK
    session: Session | None = None
    try:
        session = db_module.SessionLocal()
        report = build_report(session, args.dormitory)
        if args.json:
            print(json.dumps(report.as_json(), ensure_ascii=False, indent=2))
        else:
            print(report.render_text())
        return EXIT_OK
    except Exception as error:  # команда не падает трейсбеком на копии базы
        print(f"Ошибка запуска диагностики: {type(error).__name__}: {error}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        if session is not None:
            session.close()


if __name__ == "__main__":
    sys.exit(main())
