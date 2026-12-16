"""Импорт персонала из Excel: шаблон, разбор и частичное применение (#339).

Импорт идёт по образцу таблиц общежитий: файл `.xlsx`, лимит 20 МБ и 10 000
строк, частичное применение. Ключ строки — табельный номер в пределах
организации: валидные строки создают карточки, проблемные попадают в отчёт и не
роняют остальные.

Шаблон — три колонки: «ФИО», «Табельный номер», «Телефон». Табельный номер
обязателен. Номер читается как текст: ведущие нули значимы (`007` ≠ `7`).
"""

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, Protection
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.personnel import Employee, normalized_personnel_number
from app.personnel import add_aliases, event, organization_identity_lock

MAX_BYTES = 20 * 1024 * 1024
MAX_UNCOMPRESSED = 100 * 1024 * 1024
MAX_ROWS = 10_000
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SHEET_TITLE = "Сотрудники"
HEADERS = ("ФИО", "Табельный номер", "Телефон")
HEADER_KEYS: Mapping[str, str] = {
    "фио": "full_name",
    "ф и о": "full_name",
    "фио сотрудника": "full_name",
    "табельный номер": "personnel_number",
    "таб номер": "personnel_number",
    "табельный №": "personnel_number",
    "телефон": "phone",
    "телефон сотрудника": "phone",
}
TEMPLATE_ERROR = "Файл не похож на шаблон импорта персонала — скачайте шаблон заново"
MAX_ROWS_ERROR = "В файле больше 10 000 строк — разделите импорт на части"
TOTAL_ROWS_ERROR = "В шаблоне нет заполненных данных для импорта"

KIND_EXISTING = "existing"
KIND_DUPLICATE = "duplicate"
KIND_ERROR = "error"
KIND_CONFLICT = "conflict"
REASON_EMPTY = "Не заполнен табельный номер"
REASON_DUPLICATE = "Дубль в файле"
REASON_EXISTING = "Номер уже есть в базе"
REASON_CONFLICT = "Конфликт: номер совпал у нескольких карточек"
FIELD_LIMITS: Mapping[str, tuple[str, int]] = {
    "full_name": ("ФИО", 255),
    "personnel_number": ("Табельный номер", 40),
    "phone": ("Телефон", 30),
}
LONG_FIELD = "{label} длиннее {limit} символов"

RowProgress = Callable[[int, int], None]


class TemplateError(Exception):
    """Файл не является шаблоном импорта персонала."""


@dataclass(frozen=True)
class ParsedRow:
    row: int
    full_name: str
    personnel_number: str
    phone: str


@dataclass(frozen=True)
class ImportOutcome:
    total_rows: int = 0
    created: int = 0
    skipped_existing: int = 0
    skipped_duplicate: int = 0
    errors: int = 0
    conflicts: int = 0
    report: list[dict[str, Any]] = field(default_factory=list)


def _text(value: object) -> str:
    """Текст ячейки: пробелы схлопнуты, числовые номера — без экспоненты."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).split())


def build_template() -> bytes:
    """Шаблон импорта: три колонки, шапка под защитой, строки для заполнения."""
    workbook = Workbook()
    sheet = workbook.active
    assert isinstance(sheet, Worksheet)
    sheet.title = SHEET_TITLE
    for index, header in enumerate(HEADERS, start=1):
        cell = sheet.cell(1, index, header)
        cell.font = Font(bold=True)
        cell.protection = Protection(locked=True)
        sheet.column_dimensions[cell.column_letter].width = 32
    sheet.freeze_panes = "A2"
    for row in range(2, 202):
        for column in range(1, 4):
            sheet.cell(row, column).protection = Protection(locked=False)
        # Табельный номер и телефон хранятся текстом: иначе Excel превращает
        # `007` в число `7`, а `+7…` теряет плюс ещё при заполнении шаблона (#339).
        for column in (2, 3):
            sheet.cell(row, column).number_format = "@"
    sheet.protection.sheet = True
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _open_sheet(content: bytes) -> Any:
    _check_zip(content)
    try:
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    except Exception as error:  # любое повреждение файла — «не шаблон»
        raise TemplateError(TEMPLATE_ERROR) from error
    sheet = workbook.active
    if sheet is None:
        raise TemplateError(TEMPLATE_ERROR)
    return sheet


def _check_zip(content: bytes) -> None:
    """Потолок распакованного размера: `.xlsx` — zip, и 20 МБ могут раздуться.

    `MAX_BYTES` ограничивает сжатый файл, но не его содержимое. Без проверки
    небольшой архив разворачивался бы в гигабайты и ронял процесс API.
    """
    try:
        with ZipFile(BytesIO(content)) as archive:
            total = sum(item.file_size for item in archive.infolist())
    except BadZipFile as error:
        raise TemplateError(TEMPLATE_ERROR) from error
    if total > MAX_UNCOMPRESSED:
        raise HTTPException(422, "Файл слишком большой в распакованном виде")


def _columns(sheet: Any) -> dict[str, int]:
    """Колонки шаблона по шапке: имя поля → номер колонки (с единицы)."""
    header = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
    columns: dict[str, int] = {}
    for index, value in enumerate(header, start=1):
        key = HEADER_KEYS.get(_text(value).casefold().replace("ё", "е"))
        if key is not None and key not in columns:
            columns[key] = index
    if "personnel_number" not in columns:
        raise TemplateError(TEMPLATE_ERROR)
    return columns


def _cell(values: Sequence[object], index: int | None) -> str:
    return _text(values[index - 1]) if index is not None and index <= len(values) else ""


def read_rows(content: bytes) -> list[ParsedRow]:
    """Строки файла: непустой табельный номер или строка с ошибкой в отчёте.

    Строки, где не заполнено ни одно поле, пропускаются: так шаблон с пустым
    запасом строк не даёт тысячи ошибок.
    """
    if not content or len(content) > MAX_BYTES:
        raise HTTPException(422, "Загрузите непустой файл .xlsx размером до 20 МБ")
    try:
        sheet = _open_sheet(content)
        columns = _columns(sheet)
    except TemplateError as error:
        raise HTTPException(422, str(error)) from error
    rows: list[ParsedRow] = []
    name_at = columns.get("full_name")
    number_at = columns["personnel_number"]
    phone_at = columns.get("phone")
    for number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        full_name = _cell(values, name_at)
        personnel_number = _cell(values, number_at)
        phone = _cell(values, phone_at)
        if not (full_name or personnel_number or phone):
            continue
        rows.append(ParsedRow(number, full_name, personnel_number, phone))
        if len(rows) > MAX_ROWS:
            # Прерываемся до накопления всего листа: файл с лишними строками
            # не должен занимать память целиком (#339).
            raise HTTPException(422, MAX_ROWS_ERROR)
    return rows


def apply_personnel_import(
    db: Session,
    organization_id: int,
    content: bytes,
    actor_id: int | None = None,
    on_progress: RowProgress | None = None,
) -> ImportOutcome:
    """Создать карточки по валидным строкам и собрать отчёт по проблемным."""
    rows = read_rows(content)
    if not rows:
        raise HTTPException(422, TOTAL_ROWS_ERROR)
    organization_identity_lock(db, organization_id)
    existing: dict[str, list[Employee]] = defaultdict(list)
    for employee in db.scalars(
        select(Employee).where(
            Employee.organization_id == organization_id,
            Employee.personnel_number_norm != "",
            Employee.merged_into_id.is_(None),
        )
    ):
        existing[employee.personnel_number_norm].append(employee)

    seen: dict[str, int] = {}
    report: list[dict[str, Any]] = []
    created = skipped_existing = skipped_duplicate = errors = conflicts = 0
    total = len(rows)
    for index, parsed in enumerate(rows, start=1):
        number = parsed.personnel_number
        norm = normalized_personnel_number(number)
        base = {
            "row": parsed.row,
            "full_name": parsed.full_name,
            "personnel_number": number,
            "phone": parsed.phone,
        }
        too_long = [
            LONG_FIELD.format(label=label, limit=limit)
            for field, (label, limit) in FIELD_LIMITS.items()
            if len(str(base[field] or "")) > limit
        ]
        if too_long:
            # Колонки карточки — VARCHAR(255/40/30): слишком длинная ячейка
            # не должна ронять весь файл на PostgreSQL (#339).
            errors += 1
            report.append(
                {
                    **base,
                    "kind": KIND_ERROR,
                    "reason": "; ".join(too_long),
                    "employee_id": None,
                }
            )
        elif not norm:
            errors += 1
            report.append({**base, "kind": KIND_ERROR, "reason": REASON_EMPTY, "employee_id": None})
        elif norm in seen:
            skipped_duplicate += 1
            report.append(
                {
                    **base,
                    "kind": KIND_DUPLICATE,
                    "reason": f"{REASON_DUPLICATE}: строка {seen[norm]}",
                    "employee_id": None,
                }
            )
        elif matches := existing.get(norm, []):
            if len(matches) > 1:
                conflicts += 1
                report.append(
                    {**base, "kind": KIND_CONFLICT, "reason": REASON_CONFLICT, "employee_id": None}
                )
            else:
                skipped_existing += 1
                report.append(
                    {
                        **base,
                        "kind": KIND_EXISTING,
                        "reason": REASON_EXISTING,
                        "employee_id": matches[0].id,
                    }
                )
            seen[norm] = parsed.row
        else:
            employee = Employee(
                organization_id=organization_id,
                full_name=parsed.full_name or None,
                personnel_number=number,
                phone=parsed.phone or None,
                identity_status="confirmed",
            )
            db.add(employee)
            db.flush()
            add_aliases(
                db,
                employee.id,
                {
                    "full_name": employee.full_name,
                    "personnel_number": employee.personnel_number,
                    "phone": employee.phone,
                },
            )
            event(
                db,
                employee.id,
                "identity",
                "Создана карточка сотрудника · импорт",
                actor_id,
                snapshot={"personnel_number": number, "source": "import"},
            )
            created += 1
            seen[norm] = parsed.row
        if on_progress is not None:
            on_progress(index, total)
    db.flush()
    return ImportOutcome(
        total_rows=total,
        created=created,
        skipped_existing=skipped_existing,
        skipped_duplicate=skipped_duplicate,
        errors=errors,
        conflicts=conflicts,
        report=report,
    )


def make_skipped_workbook(report: Sequence[dict[str, Any]]) -> bytes:
    """XLSX с проблемными строками — то же, что видно в отчёте импорта."""
    workbook = Workbook()
    sheet = workbook.active
    assert isinstance(sheet, Worksheet)
    sheet.title = "Пропущенные строки"
    headers = ("Строка", "ФИО", "Табельный номер", "Телефон", "Причина")
    for index, header in enumerate(headers, start=1):
        sheet.cell(1, index, header).font = Font(bold=True)
        sheet.column_dimensions[get_column_letter(index)].width = 24
    for offset, item in enumerate(report, start=2):
        sheet.cell(offset, 1, item.get("row"))
        sheet.cell(offset, 2, item.get("full_name") or "")
        sheet.cell(offset, 3, item.get("personnel_number") or "")
        sheet.cell(offset, 4, item.get("phone") or "")
        sheet.cell(offset, 5, item.get("reason") or "")
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
