"""Конструктор отчёта: строки, формулы и автоматически сохраняемые ячейки."""

from collections.abc import Callable, Mapping
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Annotated, NamedTuple

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import read_cache
from app.access import SUBSCRIBED_USER_RESPONSES, OwnDormitory, SubscribedUser
from app.db import get_db
from app.membership_access import membership_for_user
from app.models.dashboard_block import DashboardLayout
from app.models.report import ReportCell, ReportRow
from app.models.user import User
from app.report_defaults import REPORT_METRIC_BLOCK_NAMES
from app.report_formula import (
    DivisionByZero,
    FormulaError,
    compile_formula,
    format_number,
    formula_calculator,
    validate_row_formulas,
)
from app.role_permissions import permissions_for
from app.schemas.report import (
    CreateReportRowRequest,
    MoveReportRowRequest,
    ReportResponse,
    ReportRowResponse,
    SaveReportCellRequest,
    SaveReportCellsRequest,
    UpdateReportRowRequest,
)
from app.schemas.table_column import (
    ArrivalPlanReportLink,
    PlaceReportLink,
    ReportLink,
    ReportSourceLink,
    report_link_adapter,
)
from app.schemas.user import ErrorResponse
from app.section_state import require_section_writable, require_standard_add_row
from app.sql_diagnostics import stage
from app.table_data import (
    Record,
    linked_counts_validated,
    linked_place_values_bulk,
    lock_dormitory,
    validate_link,
)
from app.table_pagination import Paging, page_items

router = APIRouter(
    prefix="/dormitories/{dormitory_id}/report",
    tags=["reports"],
    responses={
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        **SUBSCRIBED_USER_RESPONSES,
    },
)
DbSession = Annotated[Session, Depends(get_db)]
DormitoryId = Annotated[int, Path(ge=1, le=2147483647)]
RowId = Annotated[int, Path(ge=1, le=2147483647)]


def get_rows(db: Session, dormitory_id: int) -> list[ReportRow]:
    """Строки отчёта общежития — из кэша чтения запроса (`read_cache`).

    Запрос один и тот же: `WHERE dormitory_id = … ORDER BY position, id`. Кэш
    нужен, чтобы дашборд читал строки всех общежитий одним `SELECT` заранее, а
    отчёт внутри цикла уже не ходил в базу за тем же. Без предварительного
    чтения функция делает тот же запрос сама.
    """
    return read_cache.report_rows(db, dormitory_id)


def get_row(db: Session, dormitory_id: int, row_id: int) -> ReportRow:
    row = db.get(ReportRow, row_id)
    if row is None or row.dormitory_id != dormitory_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Строка не найдена")
    return row


REPORT_STRUCTURE_FORBIDDEN_DETAIL = "Нет права на изменение структуры отчёта"


def require_report_structure(user: User, db: Session) -> None:
    """Структуру «Общего отчёта» меняет должность с отдельным правом (#360).

    Ячейки остаются редактируемыми: право закрывает только строки — создание,
    переименование, формулу, перемещение и удаление.
    """
    membership = membership_for_user(db, user)
    if (
        membership is not None
        and membership.deactivated_at is None
        and not permissions_for(
            db, membership.organization_id, membership.role
        ).report_structure_enabled
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, REPORT_STRUCTURE_FORBIDDEN_DETAIL)


def check_names_and_formulas(formulas: dict[str, str | None]) -> None:
    try:
        validate_row_formulas(formulas)
    except (FormulaError, RecursionError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc


def row_response(row: ReportRow) -> ReportRowResponse:
    return ReportRowResponse(
        id=row.id,
        name=row.name,
        metric_key=row.metric_key,
        position=row.position,
        formula=row.formula,
        display_percent=bool(row.formula) and row.display_percent,
        link=row.link,
        values={},
        errors={},
    )


class ReportPage(ReportResponse):
    total: int
    page: int
    outline: list[ReportRowResponse]


class _ReportValue(NamedTuple):
    """Строка отчёта без ORM-атрибутов в горячем цикле расчёта по дням."""

    id: int
    has_link: bool
    calculator: Callable[[Callable[[str], Decimal]], Decimal] | None
    stored: dict[str, str] | None
    errors: Mapping[date, str]


@router.get("", response_model=ReportResponse | ReportPage, summary="Общий отчёт за период")
def report_with_block_names(
    dormitory_id: DormitoryId,
    user: SubscribedUser,
    db: DbSession,
    from_date: Annotated[date, Query(alias="from")],
    to_date: Annotated[date, Query(alias="to")],
    dormitory: OwnDormitory,
    paging: Paging,
) -> ReportResponse | ReportPage:
    report = read_report(dormitory_id, user, db, from_date, to_date, dormitory)
    settings = (
        db.scalar(
            select(DashboardLayout.builtin_settings).where(
                DashboardLayout.organization_id == dormitory.organization_id
            )
        )
        or {}
    )
    for row in report.rows:
        if row.metric_key:
            row.metric_block_name = settings.get(row.metric_key, {}).get(
                "name", REPORT_METRIC_BLOCK_NAMES[row.metric_key]
            )
    if paging.page is None:
        return report
    key = paging.sort_column
    if key and key != "name" and "-" not in key:
        raise HTTPException(422, "Этот столбец недоступен для сортировки")

    def order(row: ReportRowResponse) -> str | None:
        return row.name if key == "name" else row.values.get(key or "")

    page = page_items(
        report.rows,
        paging,
        ranks={},
        row_key=lambda row: str(row.id),
        search=lambda row: (row.name,),
        order=order if key else None,
    )
    return ReportPage(
        from_date=from_date,
        to_date=to_date,
        rows=page.rows,
        total=page.total,
        page=page.page,
        outline=[
            row.model_copy(update={"values": {}, "errors": {}, "percent_dates": set()})
            for row in report.rows
        ],
    )


def read_report(
    dormitory_id: DormitoryId,
    _user: SubscribedUser | None,
    db: DbSession,
    from_date: Annotated[date, Query(alias="from")],
    to_date: Annotated[date, Query(alias="to")],
    _dormitory: OwnDormitory,
    *,
    exclude_places: bool = False,
) -> ReportResponse:
    if from_date > to_date or (to_date - from_date).days > 365:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Выберите период не длиннее года")
    days = [from_date + timedelta(days=offset) for offset in range((to_date - from_date).days + 1)]
    iso_by_date = {day: day.isoformat() for day in days}
    with stage("report_load"):
        rows = get_rows(db, dormitory_id)
        result = [row_response(row) for row in rows]
        if not rows:
            return ReportResponse(from_date=from_date, to_date=to_date, rows=result)
        # Только значения: ORM-объекты ячеек здесь не нужны, а их создание на
        # 85 тысячах строк стоит дороже самого чтения. Значения раскладываются
        # сразу по строкам ответа: промежуточный `dict` на 85 тыс. ключей
        # `(row_id, date)` больше не нужен.
        cells = db.execute(
            select(ReportCell.row_id, ReportCell.report_date, ReportCell.value).where(
                ReportCell.row_id.in_([row.id for row in rows]),
                ReportCell.report_date >= from_date,
                ReportCell.report_date <= to_date,
            )
        )
        stored: dict[int, dict[str, str]] = {row.id: {} for row in rows}
        for row_id, report_date, value in cells:
            stored[row_id][iso_by_date[report_date]] = value
        compiled = {row.id: formula_calculator(row.formula) for row in rows if row.formula}
        computed_rows: list[tuple[ReportRowResponse, str]] = []
        for row, output in zip(rows, result, strict=True):
            if row.formula or row.link:
                computed_rows.append((output, row.name))
            else:
                output.values = stored[row.id]
    linked_values: dict[int, Mapping[date, int | Decimal]] = {}
    link_errors: dict[int, str] = {}
    daily_link_errors: dict[int, dict[date, str]] = {}
    source_records: dict[str, list[Record]] = {}
    with stage("report_links"):
        parsed_links: dict[int, tuple[ReportRowResponse, ReportSourceLink]] = {}
        with stage("link_validate"):
            for row, output in zip(rows, result, strict=True):
                if not row.link:
                    continue
                try:
                    link = validate_link(
                        db, dormitory_id, report_link_adapter.validate_python(row.link)
                    )
                except (HTTPException, ValueError) as exc:
                    detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
                    link_errors[row.id] = f"Проверьте связь: {detail}"
                    continue
                parsed_links[row.id] = output, link

        with stage("link_arrivals"):
            # Ошибка строки заездов не должна ронять весь дашборд: раньше цикл
            # строк был под общим `try/except`, и битая связь давала ошибку
            # только своей строке.
            try:
                for row_id, (_, link) in parsed_links.items():
                    if isinstance(link, ArrivalPlanReportLink):
                        linked_values[row_id] = read_cache.arrival_counts(
                            db, dormitory_id, from_date, to_date
                        )
            except (HTTPException, ValueError) as exc:
                detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
                for row_id, (_, link) in parsed_links.items():
                    if isinstance(link, ArrivalPlanReportLink):
                        link_errors[row_id] = f"Проверьте связь: {detail}"

        place_links = {
            row_id: link
            for row_id, (_, link) in parsed_links.items()
            if isinstance(link, PlaceReportLink)
        }
        if place_links:
            with stage("link_places"):
                if exclude_places:
                    for row_id in place_links:
                        link_errors[row_id] = (
                            "Проверьте связь: Строка отчёта зависит от размещения персонала"
                        )
                else:
                    # Ошибка группы размещения (легаси/частичные данные хостела
                    # в `place_days`, `ValidationError` — это `ValueError`)
                    # обрабатывается внутри `linked_place_values_bulk`: в
                    # `link_errors`/`daily_link_errors` попадают только строки
                    # сломанной группы. Внешний `try` — последний рубеж для
                    # ошибки до разбиения на группы, чтобы не отдать 500.
                    try:
                        place_values = linked_place_values_bulk(
                            db, dormitory_id, place_links, from_date, to_date
                        )
                    except (HTTPException, ValueError) as exc:
                        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
                        for row_id in place_links:
                            link_errors[row_id] = f"Проверьте связь: {detail}"
                    else:
                        for row_id in place_links:
                            output = parsed_links[row_id][0]
                            values, errors, percent_days = place_values[row_id]
                            linked_values[row_id] = values
                            daily_link_errors[row_id] = errors
                            output.percent_dates = {day.isoformat() for day in percent_days}

        with stage("link_counts"):
            for row_id, (_, link) in parsed_links.items():
                if not isinstance(link, ReportLink):
                    continue
                try:
                    if link.table_key not in source_records:
                        source_records[link.table_key] = read_cache.records(
                            db, dormitory_id, link.table_key
                        )
                    linked_values[row_id] = linked_counts_validated(
                        db,
                        dormitory_id,
                        link,
                        source_records[link.table_key],
                        from_date,
                        to_date,
                    )
                except (HTTPException, ValueError) as exc:
                    detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
                    link_errors[row_id] = f"Проверьте связь: {detail}"
    # Значения связей приводятся к Decimal один раз: иначе `Decimal(count)`
    # вызывался на каждый день каждой связанной строки.
    with stage("link_convert"):
        linked_values_decimal = {
            row_id: {day: Decimal(value) for day, value in values.items()}
            for row_id, values in linked_values.items()
        }
    with stage("report_days"):
        infos = {
            row.name: _ReportValue(
                id=row.id,
                has_link=bool(row.link),
                calculator=compiled.get(row.id),
                stored=stored.get(row.id),
                errors=daily_link_errors.get(row.id, {}),
            )
            for row in rows
        }
        formatted: dict[Decimal, str] = {}
        for day in days:
            iso_day = iso_by_date[day]
            day_cache: dict[str, Decimal] = {}

            def value_for(
                name: str,
                *,
                day: date = day,
                iso_day: str = iso_day,
                cache: dict[str, Decimal] = day_cache,
            ) -> Decimal:
                if name in cache:
                    return cache[name]
                info = infos.get(name)
                if info is None:
                    raise FormulaError(f"Строка не найдена: {name}")
                if info.has_link:
                    if error := link_errors.get(info.id) or info.errors.get(day):
                        raise FormulaError(error)
                    value = linked_values_decimal[info.id].get(day, Decimal(0))
                elif info.calculator is not None:
                    value = info.calculator(value_for)
                else:
                    values = info.stored
                    text = values.get(iso_day) if values is not None else None
                    if text is None:
                        value = Decimal(0)
                    else:
                        try:
                            value = Decimal(text.replace(",", "."))
                            if not value.is_finite():
                                raise InvalidOperation
                        except InvalidOperation as exc:
                            raise FormulaError(f"В строке «{name}» за {day} не число") from exc
                cache[name] = value
                return value

            for output, name in computed_rows:
                try:
                    number = value_for(name)
                    rendered = formatted.get(number)
                    if rendered is None:
                        rendered = formatted[number] = format_number(number)
                    output.values[iso_day] = rendered
                except (FormulaError, InvalidOperation, OverflowError) as exc:
                    output.errors[iso_day] = str(exc)
                    if isinstance(exc, DivisionByZero) and exc.empty_inputs:
                        output._empty_division_dates.add(iso_day)

    return ReportResponse(from_date=from_date, to_date=to_date, rows=result)


@router.post(
    "/rows",
    response_model=ReportRowResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Добавить строку отчёта",
)
def create_row(
    dormitory_id: DormitoryId,
    payload: CreateReportRowRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> ReportRowResponse:
    require_report_structure(_user, db)
    require_standard_add_row(db, dormitory_id, "report")
    lock_dormitory(db, dormitory_id)
    if payload.link and payload.formula:
        raise HTTPException(422, "Выберите формулу или связь с таблицей")
    link = validate_link(db, dormitory_id, payload.link) if payload.link else None
    rows = get_rows(db, dormitory_id)
    if any(row.name.casefold() == payload.name.casefold() for row in rows):
        raise HTTPException(status.HTTP_409_CONFLICT, "Строка с таким названием уже есть")
    check_names_and_formulas(
        {**{row.name: row.formula for row in rows}, payload.name: payload.formula}
    )
    row = ReportRow(
        dormitory_id=dormitory_id,
        name=payload.name,
        formula=payload.formula,
        display_percent=bool(payload.formula) and payload.display_percent,
        link=link.model_dump() if link else None,
        position=max((item.position for item in rows), default=0) + 1,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Строка с таким названием уже есть") from exc
    db.refresh(row)
    return row_response(row)


@router.patch("/rows/{row_id}", response_model=ReportRowResponse, summary="Изменить строку отчёта")
def update_row(
    dormitory_id: DormitoryId,
    row_id: RowId,
    payload: UpdateReportRowRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> ReportRowResponse:
    require_report_structure(_user, db)
    require_section_writable(db, dormitory_id, "report")
    lock_dormitory(db, dormitory_id)
    row = get_row(db, dormitory_id, row_id)
    if not payload.model_fields_set:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Укажите изменение")
    if "name" in payload.model_fields_set and payload.name is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Укажите название строки")
    rows = get_rows(db, dormitory_id)
    old_name = row.name
    new_name = payload.name if payload.name is not None else old_name
    if row.metric_key and "formula" in payload.model_fields_set and payload.formula is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Обязательная строка должна оставаться формулой"
        )
    if any(item.id != row.id and item.name.casefold() == new_name.casefold() for item in rows):
        raise HTTPException(status.HTTP_409_CONFLICT, "Строка с таким названием уже есть")
    replacements = {
        item.id: item.formula.replace(f"[{old_name}]", f"[{new_name}]") if item.formula else None
        for item in rows
    }
    if "formula" in payload.model_fields_set:
        replacements[row.id] = payload.formula
    link = (
        (payload.link.model_dump() if payload.link else None)
        if "link" in payload.model_fields_set
        else row.link
    )
    if link:
        if replacements[row.id] or row.metric_key:
            raise HTTPException(422, "Выберите формулу или связь с таблицей")
        link = validate_link(
            db, dormitory_id, report_link_adapter.validate_python(link)
        ).model_dump()
    check_names_and_formulas(
        {new_name if item.id == row.id else item.name: replacements[item.id] for item in rows}
    )
    if row.formula is None and row.link is None and (replacements[row.id] is not None or link):
        db.execute(delete(ReportCell).where(ReportCell.row_id == row.id))
    for item in rows:
        item.formula = replacements[item.id]
    row.name = new_name
    row.link = link
    if row.formula is None or "display_percent" in payload.model_fields_set:
        row.display_percent = bool(row.formula) and payload.display_percent
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Строка с таким названием уже есть") from exc
    db.refresh(row)
    return row_response(row)


@router.patch("/rows/{row_id}/move", response_model=ReportRowResponse, summary="Переместить строку")
def move_row(
    dormitory_id: DormitoryId,
    row_id: RowId,
    payload: MoveReportRowRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> ReportRowResponse:
    require_report_structure(_user, db)
    require_section_writable(db, dormitory_id, "report")
    rows = get_rows(db, dormitory_id)
    index = next((index for index, row in enumerate(rows) if row.id == row_id), None)
    if index is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Строка не найдена")
    neighbor_index = index + (-1 if payload.direction == "up" else 1)
    if neighbor_index < 0 or neighbor_index >= len(rows):
        raise HTTPException(status.HTTP_409_CONFLICT, "Строку нельзя переместить дальше")
    row = rows[index]
    neighbor = rows[neighbor_index]
    row.position, neighbor.position = neighbor.position, row.position
    from app.table_views import clear_view_order

    clear_view_order(db, _dormitory.organization_id, f"dormitory-{dormitory_id}", "report", "rows")
    db.commit()
    db.refresh(row)
    return row_response(row)


@router.delete("/rows/{row_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Удалить строку")
def delete_row(
    dormitory_id: DormitoryId,
    row_id: RowId,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> None:
    require_report_structure(_user, db)
    require_section_writable(db, dormitory_id, "report")
    row = get_row(db, dormitory_id, row_id)
    if row.metric_key:
        raise HTTPException(status.HTTP_409_CONFLICT, "Обязательную строку нельзя удалить")
    from app.models.hostel import Hostel
    from app.personnel_builder_dependencies import builder_dependencies

    users = builder_dependencies(db, dormitory_id, {f"report:{dormitory_id}"}, row_id=str(row_id))
    users.extend(
        sorted(
            {
                f"Размещение персонала · {hostel.name} · {item['name']}"
                for hostel in db.scalars(select(Hostel).where(Hostel.dormitory_id == dormitory_id))
                for rows in hostel.layouts.values()
                for item in rows
                if not item.get("archived")
                and (link := item.get("link"))
                and link.get("table_key") == "report"
                and link.get("row_id") == row_id
            }
        )
    )
    if users:
        raise HTTPException(409, "Строка используется в связях: " + ", ".join(users))
    for item in get_rows(db, dormitory_id):
        if item.id != row_id and item.formula and row.name in compile_formula(item.formula)[1]:
            raise HTTPException(status.HTTP_409_CONFLICT, "На строку ссылаются другие формулы")
    db.execute(delete(ReportCell).where(ReportCell.row_id == row_id))
    db.delete(row)
    db.commit()


def require_manual_row(row: ReportRow) -> None:
    if row.formula:
        raise HTTPException(status.HTTP_409_CONFLICT, "Формульную строку нельзя заполнить вручную")
    if row.link:
        raise HTTPException(status.HTTP_409_CONFLICT, "Связанную строку нельзя заполнить вручную")


def write_cells(db: Session, changes: dict[tuple[int, date], str | None]) -> None:
    coordinates = list(changes)
    existing = {}
    for start in range(0, len(coordinates), 400):
        matches = db.scalars(
            select(ReportCell).where(
                tuple_(ReportCell.row_id, ReportCell.report_date).in_(
                    coordinates[start : start + 400]
                )
            )
        )
        existing.update({(cell.row_id, cell.report_date): cell for cell in matches})
    for (row_id, report_date), value in changes.items():
        cell = existing.get((row_id, report_date))
        if value is None:
            if cell is not None:
                db.delete(cell)
        elif cell is None:
            db.add(ReportCell(row_id=row_id, report_date=report_date, value=value))
        elif cell.value != value:
            cell.value = value
            cell.updated_at = func.now()


@router.put("/cells", status_code=status.HTTP_204_NO_CONTENT, summary="Вставить диапазон в отчёт")
def save_cells(
    dormitory_id: DormitoryId,
    payload: SaveReportCellsRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> None:
    lock_dormitory(db, dormitory_id)
    require_section_writable(db, dormitory_id, "report")
    rows = {row.id: row for row in get_rows(db, dormitory_id)}
    for row_id in {cell.row_id for cell in payload.cells}:
        if row_id not in rows:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Строка не найдена")
        require_manual_row(rows[row_id])
    changes = {(cell.row_id, cell.report_date): cell.value for cell in payload.cells}
    if len(changes) != len(payload.cells):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Ячейки в диапазоне повторяются")
    write_cells(db, changes)
    db.commit()


@router.put(
    "/rows/{row_id}/cells/{report_date}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Автоматически сохранить ячейку",
)
def save_cell(
    dormitory_id: DormitoryId,
    row_id: RowId,
    report_date: date,
    payload: SaveReportCellRequest,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> None:
    require_section_writable(db, dormitory_id, "report")
    lock_dormitory(db, dormitory_id)
    require_manual_row(get_row(db, dormitory_id, row_id))
    write_cells(db, {(row_id, report_date): payload.value})
    db.commit()
