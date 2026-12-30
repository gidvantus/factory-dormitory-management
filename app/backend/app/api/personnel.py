"""Рабочая поверхность персонала и подтверждаемое связывание записей."""

import json
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Annotated, Any, Literal, cast
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app import audit, notification_rules, personnel_merge, personnel_page
from app.access import (
    OwnDormitory,
    SubscribedUser,
    own_dormitory,
    role_dormitories,
)
from app.api.organization import Membership
from app.arrival_settings import arrival_managers, settings_response
from app.db import get_db
from app.employee_card_columns import employee_card_conflicts, resolve_card_field
from app.employee_profile import load_profile
from app.finished_shifts import finished_shifts
from app.membership_access import ensure_membership_enabled
from app.models.custom_tab import CustomTabEntry
from app.models.dormitory import Dormitory
from app.models.inflow import PersonnelInflow
from app.models.outflow import PersonnelOutflow
from app.models.personnel import (
    Employee,
    EmployeeEvent,
    EmployeeMerge,
    EmployeeNote,
    EmployeePlan,
    PersonnelBinding,
    PersonnelPreferences,
    normalized_personnel_number,
)
from app.models.personnel_import_job import (
    ImportStatus,
    PersonnelImportJob,
    PersonnelImportProgress,
)
from app.models.resident import Resident
from app.models.table_column import ArchiveEntry
from app.models.user import User
from app.occupancy import (
    OCCUPANCY_TABLE_KEYS,
    occupied_for_groups,
    require_not_occupied,
)
from app.personnel import (
    IDENTITY_FIELDS,
    Row,
    add_aliases,
    cards_by_ids,
    check_identity,
    choose_identity,
    dormitory_list,
    employee_cards,
    employee_detail,
    employee_in_scope,
    event,
    fulfill_arrival,
    get_employee,
    group_ids,
    identity_lock,
    organization_identity_lock,
    page_selection,
    page_view,
    record_changed,
    source_columns_response,
    sync_card_identity,
    today,
    workspace,
    workspace_context,
)
from app.personnel_export import export_people
from app.personnel_import import (
    MAX_BYTES,
    build_template,
    make_skipped_workbook,
    read_rows,
)
from app.personnel_import_queue import lock_progress as lock_personnel_progress
from app.personnel_legacy import apply_backfill, build_report, page_report
from app.resident_identity import (
    checked_entry_fields,
    entry_fields_from,
    save_entry_fields,
    write_entry_identity,
)
from app.role_permissions import EXCHANGE_USER_RESPONSES, ExportUser, ImportUser
from app.schemas.inflow import UpdateInflowRequest
from app.schemas.outflow import UpdateOutflowRequest
from app.schemas.personnel import (
    BindingInput,
    CardFieldChoice,
    EmployeeColumnFilter,
    EmployeeCreate,
    EmployeePage,
    EmployeeProfileLookup,
    EmployeeUpdate,
    FinishedShift,
    IdentityFields,
    LegacyBackfillInput,
    ListFilter,
    NoteInput,
    PersonnelExportInput,
    PersonnelNumberInput,
    PlanInput,
    PlanUpdate,
    PreferencesInput,
    RecordByEmployee,
    RecordCreate,
    RecordLink,
)
from app.schemas.resident import UpdateResidentRequest
from app.schemas.table_column import TableKey
from app.section_state import STANDARD_ADD_ROW_SECTIONS, require_standard_add_row
from app.sql_diagnostics import stage
from app.table_data import (
    column_type_change_reason,
    ensure_columns,
    get_record,
    lock_dormitory,
    named_phone_column,
    normalize_value,
    read_columns,
    require_writable_table,
    validate_resident_gender,
)
from app.table_pagination import PageRequest, TablePage

router = APIRouter(prefix="/personnel", tags=["personnel"], responses=EXCHANGE_USER_RESPONSES)
DbSession = Annotated[Session, Depends(get_db)]


def dormitory_scope(db: Session, membership: Membership, *, active_only: bool = False) -> list[int]:
    """`id` доступных роли общежитий — область для выборок «по всем общежитиям».

    Само правило принадлежности живёт в `app.access.scoped_dormitories`; здесь
    только его проекция на `id` для функций домена, которым нужен список.
    Область сужается `curator_scope_blocks`: комендант читает строки и таблицы
    только своих домов. Кадровый поиск карточек (#422) от этой области не
    зависит и идёт по всей организации.
    """
    return [
        item.id
        for item in role_dormitories(db, membership)
        if not active_only or not item.is_archived
    ]


def json_response(payload: Any) -> Response:
    """Ответ из готового JSON без `jsonable_encoder` (#247).

    Собирать рабочую поверхность в Python дешевле, чем отдавать её словарём:
    энкодер FastAPI на объёме 1 467 296 байт тратил около 157 мс против 13.9 мс
    у `json.dumps`. Поэтому в ответе только типы JSON (даты — строки
    `YYYY-MM-DD`), а `default=` здесь намеренно не передан: значение, которое не
    сериализуется, — ошибка данных, и её ловит `test_personnel_contract.py`.

    `stage("serialize")` (#251) делает сериализацию видимой в разбивке
    `slow_sql_request`: без неё время ответа уходило в «прочее», и было неясно,
    сколько стоит тело, а сколько — выборки. Разметка ничего не меняет.
    """
    with stage("serialize"):
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return Response(content=body, media_type="application/json")


def column_rules(raw: str) -> tuple[personnel_page.ColumnRule, ...]:
    """`column_filters` — JSON-массив условий; разбор тот же, что у `SavedList`."""
    if not raw.strip():
        return ()
    try:
        values = TypeAdapter(list[EmployeeColumnFilter]).validate_json(raw)
    except ValidationError as error:
        raise HTTPException(
            status_code=422, detail="Некорректное условие фильтра по столбцам"
        ) from error
    return tuple(
        personnel_page.ColumnRule(value.field, value.operator, value.value) for value in values
    )


def period_bounds(start: date | None, end: date | None) -> tuple[str, str] | None:
    """Период панели персонала: обе границы или ни одной, «от» не позже «до»."""
    if start is None and end is None:
        return None
    if start is None or end is None:
        raise HTTPException(422, "Укажите обе даты периода")
    if start > end:
        raise HTTPException(422, "Дата «От» должна быть не позже даты «До»")
    return start.isoformat(), end.isoformat()


@router.get("", response_model=dict[str, Any])
def get_workspace(
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    employees: Annotated[Literal["full", "none"], Query()] = "full",
    dormitory: Annotated[int | None, Query(ge=1)] = None,
    days: Annotated[int, Query(ge=0, le=365)] = 5,
    period_from: Annotated[date | None, Query()] = None,
    period_to: Annotated[date | None, Query()] = None,
) -> Response:
    """Рабочая поверхность персонала.

    `employees=none` отдаёт рамку поверхности без карточек: страница людей приходит
    из `GET /api/personnel/employees`, а блоки — из `block_previews`, сводка — из
    `counts` (#247). `days` — тот же срок вахты, что у страницы: от него зависит
    число «Завершают вахту». Период (`period_from`/`period_to`) важнее срока и
    приходит из панели персонала. Умолчание `full` оставлено прежним, чтобы переход
    был пошаговым.
    """
    # Всё тело ручки — один этап `handler` (#309): `duration_ms - handler` — это
    # время вне обработчика (middleware, зависимости, ответ), а внутри видны
    # `context`, `settings`, `serialize` и более мелкие шаги домена.
    with stage("handler"):
        result = workspace(
            db,
            user,
            dormitory_scope(db, membership),
            organization_id=membership.organization_id,
            include_employees=employees == "full",
            include_previews=employees == "none",
            preview_dormitory=dormitory,
            days=days,
            period=period_bounds(period_from, period_to),
        )
        # Настройки заездов — отдельный этап (#237): он читает свои таблицы, но
        # ответ отдаётся одной ручкой, и в событии это разные строки разбивки.
        with stage("settings"):
            result["arrival_settings"] = settings_response(db, membership.organization_id)
            result["arrival_managers"] = arrival_managers(db, membership.organization_id)
        return json_response(result)


@router.get("/employees", response_model=EmployeePage)
def employees_page(
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    filter: Annotated[ListFilter, Query()] = "all",
    dormitory: Annotated[int | None, Query(ge=1)] = None,
    scope: Annotated[list[int] | None, Query()] = None,
    days: Annotated[int, Query(ge=0, le=365)] = 5,
    period_from: Annotated[date | None, Query()] = None,
    period_to: Annotated[date | None, Query()] = None,
    query: Annotated[str, Query(max_length=255)] = "",
    column_filters: Annotated[str, Query(max_length=4000)] = "",
    page: Annotated[int, Query(ge=1)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Response:
    """Страница сотрудников с серверной фильтрацией — те же правила, что в браузере.

    Набор и порядок людей проверяются теми же правилами, что и клиентский
    `filterPeople`, но отбор и сортировка идут в SQL (#251): читаются только `id`
    отобранных корней, а карточки собираются лишь для `per_page` строк страницы.
    Срез страницы — в Python по уже отсортированному списку `id`: `LIMIT` в SQL не
    идёт, потому что рядом нужен `total` по тому же отбору.
    """
    ids = dormitory_scope(db, membership, active_only=True)
    with stage("context"):
        context = workspace_context(db, ids, membership.organization_id)
    dormitories = dormitory_list(context)
    columns = source_columns_response(db, context) if column_filters.strip() else []
    criteria = personnel_page.ListCriteria(
        filter=filter,
        dormitory=dormitory,
        days=days,
        period=period_bounds(period_from, period_to),
        query=query,
        scope=tuple(scope or ()),
        column_filters=column_rules(column_filters),
    )
    selected, total, totals = page_view(
        db,
        context,
        criteria,
        day=today(),
        number=page,
        per_page=per_page,
        dormitories=dormitories,
        source_columns=columns,
    )
    items = cards_by_ids(db, context, selected)
    result = EmployeePage.model_validate(
        {
            "items": items,
            "total": total,
            "totals": totals,
            "page": page,
            "per_page": per_page,
            # Округление вверх без вещественной арифметики: 0 страниц при пустом списке.
            "pages": -(-total // per_page),
        }
    )
    # Тело собирается здесь, как и у поверхности: иначе двадцать карточек по
    # дороге проходят через `jsonable_encoder` — ровно та работа, которую убирает
    # тикет. Схему по-прежнему проверяет модель из `response_model`, поэтому
    # договор не меняется, а `test_personnel_contract.py` держит оба маршрута.
    #
    # Дамп в режиме `python`, а не `json`: `json_response` не принимает дату,
    # `Decimal` и `NaN`, и страница ведёт себя так же, как поверхность. В режиме
    # `json` Pydantic молча превратил бы их в строки, и правило «не JSON-тип в
    # теле — ошибка данных» действовало бы только на одном маршруте из двух.
    return json_response(result.model_dump())


def conflicting_cards(
    db: Session,
    organization_id: int,
    number: str | None,
    *,
    exclude: list[str] | None = None,
) -> list[Employee]:
    """Карточки организации с тем же табельным номером (#339)."""
    norm = normalized_personnel_number(number)
    if not norm:
        return []
    statement = select(Employee).where(
        Employee.organization_id == organization_id,
        Employee.personnel_number_norm == norm,
        Employee.merged_into_id.is_(None),
    )
    if exclude:
        statement = statement.where(Employee.id.notin_(exclude))
    return list(db.scalars(statement.order_by(Employee.id)))


def employee_brief(db: Session, employee: Employee, membership: Membership) -> dict[str, Any]:
    """Короткая карточка для ответа о конфликте номера: ФИО, номер, телефон, общежития."""
    context = workspace_context(
        db,
        dormitory_scope(db, membership),
        membership.organization_id,
        include_archived=False,
    )
    cards = cards_by_ids(db, context, [employee.id])
    card = cards[0] if cards else None
    dormitories = (
        sorted(
            {
                item["name"]
                for item in dormitory_list(context)
                if item["id"] in {source["dormitory_id"] for source in card["sources"]}
            }
        )
        if card
        else []
    )
    return {
        "id": employee.id,
        "full_name": (card or {}).get("full_name", employee.full_name),
        "personnel_number": (card or {}).get("personnel_number", employee.personnel_number),
        "phone": (card or {}).get("phone", employee.phone),
        "dormitories": dormitories,
    }


def change_personnel_number(
    db: Session,
    employee: Employee,
    number: str | None,
    membership: Membership,
    actor_id: int | None,
) -> None:
    """Записать карточке новый табельный номер с проверкой уникальности (#368).

    Единственный путь смены номера — и обычная правка карточки, и совместимая
    owner-ручка `POST /employees/{id}/personnel-number` идут сюда. Номер карточки
    сравнивается с номерами всей группы объединения: значение, которое карточка
    показывает от участника, сменой не считается и в корень не переписывается.
    Очистка номера у карточки, где он был, — `422`: номер ключ в организации.
    """
    ids = group_ids(db, employee.id)
    numbers = {
        normalized_personnel_number(value)
        for value in db.scalars(select(Employee.personnel_number).where(Employee.id.in_(ids)))
    }
    requested = normalized_personnel_number(number)
    if not requested:
        # Очистка проверяется по собственному номеру корня, а не по составу
        # группы: номер участника объединения карточка не хранит, и очистка
        # своего номера — `422`, даже если у участника номера нет (#368).
        if normalized_personnel_number(employee.personnel_number):
            raise HTTPException(422, "Укажите табельный номер")
        return
    if requested in numbers:
        return
    organization_identity_lock(db, membership.organization_id)
    matches = conflicting_cards(db, membership.organization_id, number, exclude=ids)
    if matches:
        raise HTTPException(
            409,
            detail={
                "message": "Сотрудник с таким табельным номером уже есть",
                "employee": employee_brief(db, matches[0], membership),
            },
        )
    before = employee.personnel_number
    employee.personnel_number = number
    sync_card_identity(db, employee.id, {"personnel_number": number})
    add_aliases(db, employee.id, {field: getattr(employee, field) for field in IDENTITY_FIELDS})
    event(
        db,
        employee.id,
        "identity",
        "Исправлен табельный номер",
        actor_id,
        snapshot={"before": before, "after": employee.personnel_number},
    )


@router.post("/employees", status_code=201)
def create_employee(
    payload: EmployeeCreate,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    """Новая карточка напрямую, без общежития и строки (#339).

    Ключ — табельный номер в пределах организации: совпадение возвращает `409`
    с уже существующей карточкой, новая не создаётся.
    """
    organization_identity_lock(db, membership.organization_id)
    matches = conflicting_cards(db, membership.organization_id, payload.personnel_number)
    if matches:
        raise HTTPException(
            409,
            detail={
                "message": "Сотрудник с таким табельным номером уже есть",
                "employee": employee_brief(db, matches[0], membership),
            },
        )
    employee = Employee(
        organization_id=membership.organization_id,
        full_name=payload.full_name,
        personnel_number=payload.personnel_number,
        phone=payload.phone,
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
        "Создана карточка сотрудника",
        user.id,
        snapshot={"personnel_number": employee.personnel_number},
    )
    db.commit()
    context = workspace_context(
        db,
        dormitory_scope(db, membership),
        membership.organization_id,
        include_archived=False,
    )
    card = cards_by_ids(db, context, [employee.id])
    return {"employee_id": employee.id, "employee": card[0] if card else None}


@router.post("/employees/{employee_id}/personnel-number")
def correct_personnel_number(
    employee_id: UUID,
    payload: PersonnelNumberInput,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, bool]:
    """Смена табельного номера отдельным действием (#339).

    Ручка оставлена для старых клиентов: роль владельца больше не требуется, и
    номер меняется тем же путём, что и обычная правка карточки (#368).
    """
    employee = employee_in_scope(
        db,
        str(employee_id),
        dormitory_scope(db, membership),
        organization_id=membership.organization_id,
    )
    change_personnel_number(db, employee, payload.personnel_number, membership, user.id)
    db.commit()
    return {"ok": True}


class PersonnelImportJobProgress(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    rows_processed: int
    rows_total: int


class PersonnelImportJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: ImportStatus
    detail: str | None
    filename: str | None
    total_rows: int
    created: int
    skipped_existing: int
    skipped_duplicate: int
    errors: int
    conflicts: int
    report: list[dict[str, Any]]
    progress: PersonnelImportJobProgress | None
    cancel_requested: bool

    @field_validator("progress", mode="before")
    @classmethod
    def hide_unknown_progress(cls, value: object) -> object:
        if isinstance(value, PersonnelImportProgress) and not value.rows_total:
            return None
        return value


def personnel_import_file(data: bytes, name: str) -> Response:
    filename = quote(name, safe="")
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"file.xlsx\"; filename*=UTF-8''{filename}"
            ),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/import/template")
def personnel_import_template(_user: ImportUser) -> Response:
    """Шаблон импорта персонала: ФИО, табельный номер, телефон."""
    return personnel_import_file(build_template(), "Шаблон-сотрудники.xlsx")


@router.post("/import/jobs", response_model=PersonnelImportJobResponse, status_code=202)
def enqueue_personnel_import(
    file: UploadFile,
    job_id: Annotated[UUID, Header(alias="Idempotency-Key")],
    user: ImportUser,
    membership: Membership,
    db: DbSession,
) -> PersonnelImportJob:
    """Поставить файл в очередь импорта персонала."""
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(422, "Выберите заполненный шаблон в формате .xlsx")
    content = file.file.read(MAX_BYTES + 1)
    # Ошибки файла (размер, шаблон, лимит строк) возвращаются сразу, а не в статусе.
    read_rows(content)
    checksum = sha256(content).hexdigest()
    request = (user.id, membership.organization_id, audit.is_impersonated(), checksum)
    job = db.get(PersonnelImportJob, job_id)
    if job is None:
        job = PersonnelImportJob(
            id=job_id,
            actor_id=user.id,
            organization_id=membership.organization_id,
            impersonated=audit.is_impersonated(),
            filename=file.filename,
            checksum=checksum,
            content=content,
            status="pending",
            progress=PersonnelImportProgress(rows_processed=0, rows_total=0),
        )
        db.add(job)
        try:
            db.commit()
        except IntegrityError:
            # Два одновременных повтора сходятся на одном ключе задания.
            db.rollback()
            winner = db.get(PersonnelImportJob, job_id)
            if winner is None:
                raise
            job = winner
    if (job.actor_id, job.organization_id, job.impersonated, job.checksum) != request:
        raise HTTPException(409, "Этот номер импорта уже использован для другого запроса")
    return job


def owned_personnel_job(
    job_id: UUID, user: User, membership: Membership, db: Session
) -> PersonnelImportJob:
    job = db.scalar(
        select(PersonnelImportJob)
        .where(PersonnelImportJob.id == job_id)
        .options(joinedload(PersonnelImportJob.progress))
        .execution_options(populate_existing=True)
    )
    if job is None or (
        job.actor_id,
        job.organization_id,
        job.impersonated,
    ) != (user.id, membership.organization_id, audit.is_impersonated()):
        raise HTTPException(404, "Задание импорта не найдено")
    return job


@router.get("/import/jobs/{job_id}", response_model=PersonnelImportJobResponse)
def personnel_import_status(
    job_id: UUID,
    user: ImportUser,
    membership: Membership,
    db: DbSession,
) -> PersonnelImportJob:
    return owned_personnel_job(job_id, user, membership, db)


@router.post("/import/jobs/{job_id}/cancel", response_model=PersonnelImportJobResponse)
def cancel_personnel_import(
    job_id: UUID,
    user: ImportUser,
    membership: Membership,
    db: DbSession,
) -> PersonnelImportJob:
    job = owned_personnel_job(job_id, user, membership, db)
    if job.status != "pending":
        return job
    # Свободное задание отменяем сразу, выполняемое получает запрос на откат.
    queued = db.scalar(
        select(PersonnelImportJob.id)
        .where(PersonnelImportJob.id == job_id, PersonnelImportJob.status == "pending")
        .with_for_update(skip_locked=True, key_share=True)
    )
    progress = lock_personnel_progress(db, job_id)
    db.refresh(job)
    if job.status == "pending":
        progress.cancel_requested = True
        if queued is not None:
            job.status = "cancelled"
            job.content = None
            progress.rows_processed = progress.rows_total = 0
        db.commit()
    return job


@router.get("/import/jobs/{job_id}/skipped")
def download_personnel_import_skipped(
    job_id: UUID,
    user: ImportUser,
    membership: Membership,
    db: DbSession,
) -> Response:
    """Проблемные строки импорта в XLSX — то же, что показывает отчёт."""
    job = owned_personnel_job(job_id, user, membership, db)
    return personnel_import_file(make_skipped_workbook(job.report or []), "Пропущенные-строки.xlsx")


@router.get("/legacy", response_model=dict[str, Any])
def legacy_report(
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    per_page: Annotated[int, Query(ge=1, le=500)] = 100,
) -> Response:
    """Legacy-строки без карточки по общежитиям организации (#348).

    Отчёт собирается на каждый запрос, поэтому после перезагрузки страницы он
    строится заново по текущим данным — отдельного сохранённого снимка нет.
    Строки без номера и с неоднозначным номером остаются здесь для ручного
    разбора; backfill связывает только однозначные.
    """
    items, summary = build_report(db, membership.organization_id)
    return json_response(page_report(items, summary, page, per_page))


@router.post("/legacy/backfill", response_model=dict[str, Any])
def legacy_backfill(
    payload: LegacyBackfillInput,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    """Связать legacy-строки с карточкой по однозначному номеру (#348).

    По умолчанию (`dry_run`) транзакция откатывается: это отчёт о том, что
    изменилось бы. Подтверждённый прогон доступен только владельцу организации;
    карточки не создаются, история и снимки строк не переписываются.
    """
    from app.role_permissions import is_owner_membership

    if not is_owner_membership(db, membership):
        raise HTTPException(403, "Привязку старых строк выполняет владелец организации")
    identity_lock(db)
    result = apply_backfill(db, membership.organization_id)
    if payload.dry_run:
        db.rollback()
    else:
        db.commit()
    return {**result, "dry_run": payload.dry_run}


@router.get("/lookup")
def lookup_employees(
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    query: Annotated[str, Query(max_length=255)] = "",
    limit: Annotated[int, Query(ge=1, le=20)] = 20,
    dormitory_id: Annotated[int | None, Query(ge=1)] = None,
) -> dict[str, Any]:
    """Поиск карточек по всей организации для пикера строки общежития (#350, #422).

    Доступен роли с разделом «Общежития» без «Персонал»: отдаёт только
    идентификаторы и ФИО/номер/телефон, без полного реестра и фильтров. Поиск
    идёт по корням организации без архивных карточек, включая карточки без
    строк и событий; алиасы слитых участников возвращают корень. С
    `dormitory_id` каждому элементу добавляется признак занятости в другом
    общежитии.
    """
    if not query.strip():
        return {"items": []}
    if dormitory_id is not None:
        own_dormitory(db, dormitory_id, membership)
    # Для поиска карточек строки общежитий не нужны: область пустая, а
    # кандидаты приходят из общего набора карточек организации.
    context = workspace_context(db, [], membership.organization_id)
    criteria = personnel_page.ListCriteria(filter="all", query=query.strip())
    selected, _total = page_selection(
        db,
        context,
        criteria,
        day=today(),
        number=1,
        per_page=limit,
        dormitories=dormitory_list(context),
        source_columns=[],
    )
    occupied: dict[str, dict[str, Any] | None] = {}
    if dormitory_id is not None:
        groups: dict[str, list[str]] = {root: [] for root in selected}
        for member, root in context.roots.items():
            if root in groups:
                groups[root].append(member)
        occupied = occupied_for_groups(db, groups, dormitory_id)
    return {
        "items": [
            {
                "id": root,
                "full_name": context.identities.get(root, {}).get("full_name"),
                "personnel_number": context.identities.get(root, {}).get("personnel_number"),
                "phone": context.identities.get(root, {}).get("phone"),
                "occupied": occupied.get(root) if dormitory_id is not None else None,
            }
            for root in selected
        ]
    }


@router.get("/finished-shifts", response_model=TablePage[FinishedShift])
def list_finished_shifts(
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    start: Annotated[date, Query(alias="from")],
    end: Annotated[date, Query(alias="to")],
    dormitory: Annotated[int | None, Query(ge=1)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    query: Annotated[str, Query(max_length=255)] = "",
) -> TablePage[FinishedShift]:
    period_bounds(start, end)
    if dormitory is None:
        ids = dormitory_scope(db, membership, active_only=True)
    else:
        selected = own_dormitory(db, dormitory, membership)
        ids = [] if selected.is_archived else [selected.id]
    return finished_shifts(db, ids, start, end, PageRequest(page=page, q=query))


@router.get("/cards", response_model=dict[str, Any])
def all_cards(_user: SubscribedUser, membership: Membership, db: DbSession) -> Response:
    """Все карточки сотрудников организации — для конструктора подвкладок.

    Конструктор считает формулы и связи по всему реестру, поэтому ему нужен каждый
    человек. Отдельная ручка отдаёт только карточки: рамку поверхности, планы и
    настройки конструктор уже получает из `GET /api/personnel?employees=none`
    (#261). Полный ответ той ручки больше не запрашивается.
    """
    context = workspace_context(
        db,
        dormitory_scope(db, membership),
        membership.organization_id,
        include_archived=False,
    )
    return json_response({"employees": employee_cards(db, context)})


@router.get("/employees/by-source")
def employee_by_source(
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    dormitory_id: Annotated[int, Query(ge=1)],
    table_key: Annotated[TableKey, Query()],
    row_id: Annotated[int, Query(ge=1)],
) -> dict[str, str]:
    """Корень карточки, к которой привязана строка-источник (#261).

    Нужен ячейке таблицы: сохранение может создать карточку, не вернув её `id`, и
    тогда клиенту нужен точечный ответ по (общежитие, таблица, строка), а не весь
    реестр сотрудников.
    """
    own_dormitory(db, dormitory_id, membership)
    models: dict[str, type[Row]] = {
        "residents": Resident,
        "inflow": PersonnelInflow,
        "outflow": PersonnelOutflow,
        "archive": ArchiveEntry,
    }
    if table_key.startswith("custom_"):
        custom = db.scalar(select(CustomTabEntry).where(CustomTabEntry.id == row_id))
        if custom is None or table_key != f"custom_{custom.tab_id}":
            raise HTTPException(404, "Запись не найдена")
        row: Row = custom
    else:
        model = models.get(table_key)
        if model is None:
            raise HTTPException(404, "Запись не найдена")
        found = cast(Row | None, db.scalar(select(model).where(model.id == row_id)))
        if found is None:
            raise HTTPException(404, "Запись не найдена")
        row = found
    if row.dormitory_id != dormitory_id:
        raise HTTPException(404, "Запись не найдена")
    if not row.employee_id:
        raise HTTPException(404, "Запись не связана с карточкой сотрудника")
    employee = employee_in_scope(
        db,
        row.employee_id,
        dormitory_scope(db, membership),
        organization_id=membership.organization_id,
    )
    return {"employee_id": employee.id}


@router.post("/export")
def export_selected(
    payload: PersonnelExportInput, user: ExportUser, membership: Membership, db: DbSession
) -> Response:
    data = workspace(
        db,
        user,
        dormitory_scope(db, membership),
        organization_id=membership.organization_id,
    )
    return Response(
        export_people(data, payload),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="personnel-{today()}.xlsx"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/check")
def check(
    payload: IdentityFields, _user: SubscribedUser, membership: Membership, db: DbSession
) -> dict[str, Any]:
    return check_identity(
        db,
        payload,
        dormitory_scope(db, membership),
        organization_id=membership.organization_id,
    )


@router.post("/records", status_code=201)
def create_record(
    payload: RecordCreate,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    # Права проверяются раньше блокировки: чужое общежитие не блокируется.
    own_dormitory(db, payload.dormitory_id, membership)
    lock_dormitory(db, payload.dormitory_id)
    if payload.identity.mode != "existing":
        # Строка общежития ссылается на карточку и не создаёт её (#350).
        raise HTTPException(422, "Создайте карточку в разделе «Персонал»")
    if payload.table_key in STANDARD_ADD_ROW_SECTIONS:
        require_standard_add_row(db, payload.dormitory_id, payload.table_key)
    else:
        require_writable_table(db, payload.dormitory_id, payload.table_key, data=True)
    columns = ensure_columns(db, payload.dormitory_id, payload.table_key)
    entry_columns = (
        {str(role): column for role, column in payload.entry_columns.items()}
        if payload.entry_columns is not None
        else None
    )
    if payload.table_key == "residents":
        checked_entry_fields(db, payload.dormitory_id, payload.identity.model_dump(), entry_columns)
    identity_lock(db)
    employee = choose_identity(
        db,
        payload.identity,
        dormitory_scope(db, membership),
        organization_id=membership.organization_id,
    )
    if payload.table_key in OCCUPANCY_TABLE_KEYS:
        require_not_occupied(db, employee.id, payload.dormitory_id)
    values = dict(payload.values)
    schemas: dict[str, type[BaseModel]] = {
        "residents": UpdateResidentRequest,
        "inflow": UpdateInflowRequest,
        "outflow": UpdateOutflowRequest,
    }
    schema = schemas.get(payload.table_key)
    if schema:
        for field in IDENTITY_FIELDS:
            if field in schema.model_fields:
                values.setdefault(
                    field, getattr(payload.identity, field) or getattr(employee, field)
                )
        try:
            fields = schema.model_validate(values).model_dump(exclude_unset=True)
        except ValidationError as exc:
            raise HTTPException(422, "Проверьте данные сотрудника и формат телефона") from exc
        if payload.table_key == "residents" and fields.get("gender") is not None:
            validate_resident_gender(db, payload.dormitory_id, fields["gender"])
        if (
            fields.get("shift_start")
            and fields.get("shift_end")
            and fields["shift_end"] < fields["shift_start"]
        ):
            raise HTTPException(422, "Конец вахты раньше начала")
        if payload.table_key == "residents" and fields.get("hostel_id"):
            # Место выбирается в самой таблице с её проверкой действующего месяца.
            raise HTTPException(422, "Выберите место проживания после добавления сотрудника")
        models: dict[str, type[Row]] = {
            "residents": Resident,
            "inflow": PersonnelInflow,
            "outflow": PersonnelOutflow,
        }
        model = models[payload.table_key]
        row: Row = model(dormitory_id=payload.dormitory_id, employee_id=employee.id, **fields)
    else:
        if values:
            raise HTTPException(422, "Дополнительные ячейки заполняются в исходной таблице")
        custom: dict[str, Any] = {}
        binding = db.scalar(
            select(PersonnelBinding).where(
                PersonnelBinding.dormitory_id == payload.dormitory_id,
                PersonnelBinding.table_key == payload.table_key,
            )
        )
        if binding:
            by_id = {col.id: col for col in columns if col.kind != "action"}
            for field, column_id in binding.fields.items():
                if column_id in by_id and field in IDENTITY_FIELDS:
                    value = getattr(payload.identity, field) or getattr(employee, field)
                    if value is not None:
                        custom[str(column_id)] = normalize_value(by_id[column_id], value)
        row = (
            CustomTabEntry(
                dormitory_id=payload.dormitory_id,
                tab_id=int(payload.table_key[7:]),
                employee_id=employee.id,
                custom_values=custom,
            )
            if payload.table_key.startswith("custom_")
            else ArchiveEntry(
                dormitory_id=payload.dormitory_id, employee_id=employee.id, custom_values=custom
            )
        )
    if isinstance(row, Resident):
        write_entry_identity(db, row, {"full_name", "phone"}, entry_columns)
    db.add(row)
    db.flush()
    record_changed(db, row, user.id, new_employee=payload.identity.mode != "existing")
    if isinstance(row, Resident):
        fulfill_arrival(db, row, user.id)
    event(
        db,
        employee.id,
        "identity",
        "Выбрана существующая карточка"
        if payload.identity.mode == "existing"
        else "Личность требует проверки"
        if payload.identity.mode == "pending"
        else "Создана карточка сотрудника",
        user.id,
        dormitory_id=row.dormitory_id,
        source_table=payload.table_key,
        source_id=row.id,
        snapshot={"choice": payload.identity.mode},
    )
    db.commit()
    # «Кадры» — второй писатель таблиц каталога: `create_record` создаёт строку
    # «Архива», пользовательской вкладки, «Проживающих», «Притока» и «Оттока».
    # Правило обязано срабатывать и здесь, а не только на кнопке «+».
    notification_rules.notify_row_written(
        db,
        dormitory_id=row.dormitory_id,
        table_key=payload.table_key,
        row_id=row.id,
        actor_id=user.id,
    )
    return {"row_id": row.id, "employee_id": employee.id}


@router.post("/rows", status_code=201)
def create_row(
    payload: RecordByEmployee,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    """Строка общежития по существующей карточке сотрудника (#350).

    Карточку здесь не создать: `employee_id` обязателен, а ФИО, табельный номер и
    телефон берутся из карточки и не принимаются из запроса.
    """
    own_dormitory(db, payload.dormitory_id, membership)
    lock_dormitory(db, payload.dormitory_id)
    if payload.table_key in STANDARD_ADD_ROW_SECTIONS:
        require_standard_add_row(db, payload.dormitory_id, payload.table_key)
    else:
        require_writable_table(db, payload.dormitory_id, payload.table_key, data=True)
    employee = employee_in_scope(
        db,
        str(payload.employee_id),
        dormitory_scope(db, membership),
        organization_id=membership.organization_id,
    )
    if payload.table_key in OCCUPANCY_TABLE_KEYS:
        require_not_occupied(db, employee.id, payload.dormitory_id)
    columns = ensure_columns(db, payload.dormitory_id, payload.table_key)
    values = dict(payload.values)
    schemas: dict[str, type[BaseModel]] = {
        "residents": UpdateResidentRequest,
        "inflow": UpdateInflowRequest,
        "outflow": UpdateOutflowRequest,
    }
    schema = schemas.get(payload.table_key)
    if schema:
        for field in IDENTITY_FIELDS:
            if field in schema.model_fields:
                values[field] = getattr(employee, field)
        try:
            fields = schema.model_validate(values).model_dump(exclude_unset=True)
        except ValidationError as exc:
            raise HTTPException(422, "Проверьте данные строки и формат телефона") from exc
        if payload.table_key == "residents" and fields.get("gender") is not None:
            validate_resident_gender(db, payload.dormitory_id, fields["gender"])
        if (
            fields.get("shift_start")
            and fields.get("shift_end")
            and fields["shift_end"] < fields["shift_start"]
        ):
            raise HTTPException(422, "Конец вахты раньше начала")
        if payload.table_key == "residents" and fields.get("hostel_id"):
            raise HTTPException(422, "Выберите место проживания после добавления сотрудника")
        models: dict[str, type[Row]] = {
            "residents": Resident,
            "inflow": PersonnelInflow,
            "outflow": PersonnelOutflow,
        }
        row: Row = models[payload.table_key](
            dormitory_id=payload.dormitory_id, employee_id=employee.id, **fields
        )
        phone_column = named_phone_column(columns, include_archived=True)
        if phone_column is not None and employee.phone:
            # Телефона нет в модели притока/оттока: непустой телефон карточки
            # пишется в named-столбец «Телефон» (#350, #366). Пустой телефон
            # карточки табличный не затирает.
            row.custom_values = {
                **(row.custom_values or {}),
                str(phone_column.id): normalize_value(phone_column, employee.phone),
            }
    else:
        by_id = {
            column.id: column
            for column in columns
            if not column.builtin_key and column.kind != "action"
        }
        available = {str(column.id): column for column in by_id.values() if not column.archived}
        binding = db.scalar(
            select(PersonnelBinding).where(
                PersonnelBinding.dormitory_id == payload.dormitory_id,
                PersonnelBinding.table_key == payload.table_key,
            )
        )
        bound_ids = {
            int(column_id)
            for field, column_id in (binding.fields.items() if binding else ())
            if field in IDENTITY_FIELDS
        }
        custom: dict[str, Any] = {}
        for key, value in values.items():
            column = available.get(str(key))
            if column is None or column.id in bound_ids:
                raise HTTPException(422, "Выберите столбцы этой таблицы для новых значений")
            custom[str(column.id)] = normalize_value(column, value)
        if binding:
            for field, column_id in binding.fields.items():
                column = by_id.get(int(column_id))
                if column is not None and field in IDENTITY_FIELDS:
                    value = getattr(employee, field)
                    if value is not None:
                        custom[str(column_id)] = normalize_value(column, value)
        row = (
            CustomTabEntry(
                dormitory_id=payload.dormitory_id,
                tab_id=int(payload.table_key[7:]),
                employee_id=employee.id,
                custom_values=custom,
            )
            if payload.table_key.startswith("custom_")
            else ArchiveEntry(
                dormitory_id=payload.dormitory_id,
                employee_id=employee.id,
                custom_values=custom,
            )
        )
    db.add(row)
    db.flush()
    if isinstance(row, Resident):
        # Столбцы личности, назначенные в окне добавления строки, получают данные карточки (#350).
        write_entry_identity(db, row, {"full_name", "phone"})
        db.flush()
    record_changed(db, row, user.id)
    if isinstance(row, Resident):
        fulfill_arrival(db, row, user.id)
    event(
        db,
        employee.id,
        "identity",
        "Создана строка по карточке сотрудника",
        user.id,
        dormitory_id=row.dormitory_id,
        source_table=payload.table_key,
        source_id=row.id,
        snapshot={"employee_id": employee.id},
    )
    db.commit()
    notification_rules.notify_row_written(
        db,
        dormitory_id=row.dormitory_id,
        table_key=payload.table_key,
        row_id=row.id,
        actor_id=user.id,
    )
    return {"row_id": row.id, "employee_id": employee.id}


@router.post("/link")
def link_record(
    payload: RecordLink,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    own_dormitory(db, payload.dormitory_id, membership)
    lock_dormitory(db, payload.dormitory_id)
    require_writable_table(db, payload.dormitory_id, payload.table_key, data=True)
    if payload.identity.mode != "existing":
        raise HTTPException(422, "Создайте карточку в разделе «Персонал»")
    identity_lock(db)
    row = get_record(db, payload.dormitory_id, payload.table_key, payload.row_id)
    if not isinstance(
        row, (Resident, PersonnelInflow, PersonnelOutflow, CustomTabEntry, ArchiveEntry)
    ):
        raise HTTPException(422, "Эта таблица не содержит записей персонала")
    employee = choose_identity(
        db,
        payload.identity,
        dormitory_scope(db, membership),
        organization_id=membership.organization_id,
    )
    old_id = row.employee_id
    if old_id and get_employee(db, old_id).id == employee.id:
        db.commit()
        return {"employee_id": employee.id}
    if payload.table_key in OCCUPANCY_TABLE_KEYS:
        require_not_occupied(db, employee.id, payload.dormitory_id)
    previous = list(
        db.scalars(
            select(EmployeeEvent).where(
                EmployeeEvent.source_table == payload.table_key, EmployeeEvent.source_id == row.id
            )
        )
    )
    for entry in previous:
        entry.employee_id = employee.id
    row.employee_id = employee.id
    db.flush()
    # Связывание — не источник данных карточки: непустые поля карточки
    # переносятся в строку, обратно ничего не пишется (#366).
    sync_card_identity(
        db, employee.id, {field: getattr(employee, field) for field in IDENTITY_FIELDS}
    )
    record_changed(
        db,
        row,
        user.id,
        kind="identity",
        title="Запись связана с карточкой сотрудника",
        new_employee=payload.identity.mode != "existing",
        write_identity=False,
    )
    event(
        db,
        employee.id,
        "identity",
        "Изменена связь исходной записи",
        user.id,
        dormitory_id=row.dormitory_id,
        source_table=payload.table_key,
        source_id=row.id,
        snapshot={
            "previous_employee_id": old_id,
            "employee_id": employee.id,
            "choice": payload.identity.mode,
        },
    )
    db.commit()
    return {"employee_id": employee.id}


@router.get("/employees/{employee_id}/profile")
def get_employee_profile(
    employee_id: UUID,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    dormitories = role_dormitories(db, membership)
    return load_profile(db, membership.organization_id, dormitories, employee_id=str(employee_id))


@router.post("/employee-profile/by-name")
def get_employee_profile_by_name(
    payload: EmployeeProfileLookup,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    dormitories = role_dormitories(db, membership)
    return load_profile(db, membership.organization_id, dormitories, full_name=payload.full_name)


@router.get("/employees/{employee_id}")
def detail(
    employee_id: UUID,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, Any]:
    dormitories = role_dormitories(db, membership)
    employee = employee_in_scope(
        db,
        str(employee_id),
        [dorm.id for dorm in dormitories],
        organization_id=membership.organization_id,
    )
    data = employee_detail(db, employee.id, [dorm.id for dorm in dormitories])
    conflicts = employee_card_conflicts(db, membership.organization_id, employee, dormitories)
    if conflicts:
        data["card_field_conflicts"] = conflicts
    return data


@router.post("/employees/{employee_id}/card-field-choice")
def choose_card_field(
    employee_id: UUID,
    payload: CardFieldChoice,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, bool]:
    identity_lock(db)
    dormitories = role_dormitories(db, membership)
    employee = employee_in_scope(
        db,
        str(employee_id),
        [dorm.id for dorm in dormitories],
        organization_id=membership.organization_id,
    )
    resolve_card_field(db, membership.organization_id, dormitories, employee, payload, user.id)
    sync_card_identity(db, employee.id, {payload.field: payload.value})
    db.commit()
    return {"ok": True}


@router.patch("/employees/{employee_id}")
def update_employee(
    employee_id: UUID,
    payload: EmployeeUpdate,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, bool]:
    identity_lock(db)
    item = employee_in_scope(
        db,
        str(employee_id),
        dormitory_scope(db, membership),
        organization_id=membership.organization_id,
    )
    before = {field: getattr(item, field) for field in IDENTITY_FIELDS}
    # Номер меняется обычной правкой карточки (#368): проверка уникальности,
    # блокировка организации, синхронизация строк и событие — те же, что у
    # совместимой owner-ручки. Значение, которое карточка показывает от
    # участника объединения, сменой не считается.
    if "personnel_number" in payload.model_fields_set:
        change_personnel_number(db, item, payload.personnel_number, membership, user.id)
    changes = payload.model_dump(exclude_unset=True, exclude={"personnel_number"})
    for field, value in changes.items():
        setattr(item, field, value)
    sync_card_identity(db, item.id, changes)
    add_aliases(db, item.id, {field: getattr(item, field) for field in IDENTITY_FIELDS})
    if changes:
        event(
            db,
            item.id,
            "identity",
            "Уточнены данные карточки сотрудника",
            user.id,
            snapshot={"before": before, "after": changes},
        )
    db.commit()
    return {"ok": True}


@router.post("/employees/{employee_id}/notes", status_code=201)
def add_note(
    employee_id: UUID,
    payload: NoteInput,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, bool]:
    identity_lock(db)
    employee = employee_in_scope(
        db,
        str(employee_id),
        dormitory_scope(db, membership),
        organization_id=membership.organization_id,
    )
    db.add(EmployeeNote(employee_id=employee.id, author_id=user.id, text=payload.text))
    event(db, employee.id, "note", "Добавлена заметка", user.id, snapshot={"text": payload.text})
    db.commit()
    return {"ok": True}


@router.put("/employees/{employee_id}/next-shift")
def save_next_shift(
    employee_id: UUID,
    payload: PlanInput,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, bool]:
    own_dormitory(db, payload.dormitory_id, membership)
    lock_dormitory(db, payload.dormitory_id)
    identity_lock(db)
    employee = employee_in_scope(
        db,
        str(employee_id),
        dormitory_scope(db, membership),
        organization_id=membership.organization_id,
    )
    dormitory = db.get(Dormitory, payload.dormitory_id)
    if dormitory is None or dormitory.is_archived:
        raise HTTPException(422, "Выберите действующее общежитие")
    ids = group_ids(db, employee.id)
    ends = list(
        db.scalars(
            select(Resident.shift_end).where(
                Resident.employee_id.in_(ids), Resident.shift_end.is_not(None)
            )
        )
    )
    earliest = max([today(), *[end + timedelta(days=1) for end in ends if end is not None]])
    if payload.date < earliest:
        raise HTTPException(
            422, "Следующая вахта должна начинаться после текущей и не раньше сегодняшнего дня"
        )
    plans = list(
        db.scalars(
            select(EmployeePlan).where(
                EmployeePlan.employee_id.in_(ids), EmployeePlan.kind == "arrival"
            )
        )
    )
    if len(plans) > 1:
        raise HTTPException(
            409, "После объединения осталось несколько планов. Отмените лишние перед изменением"
        )
    plan = (
        plans[0]
        if plans
        else EmployeePlan(employee_id=employee.id, kind="arrival", created_by_id=user.id)
    )
    for field, value in payload.model_dump().items():
        setattr(plan, field, value)
    db.add(plan)
    event(
        db,
        plan.employee_id,
        "plan",
        "Запланирована следующая вахта",
        user.id,
        dormitory_id=plan.dormitory_id,
        snapshot=payload.model_dump(mode="json"),
    )
    db.commit()
    return {"ok": True}


@router.patch("/plans/{plan_id}")
def confirm_plan(
    plan_id: UUID,
    payload: PlanUpdate,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, bool]:
    identity_lock(db)
    plan = db.get(EmployeePlan, str(plan_id))
    if plan is None or plan.dormitory_id not in dormitory_scope(db, membership):
        raise HTTPException(404, "План не найден")
    if plan.confirmed != payload.confirmed:
        plan.confirmed = payload.confirmed
        event(
            db,
            plan.employee_id,
            "plan",
            "План подтверждён" if plan.confirmed else "Снято подтверждение плана",
            user.id,
            dormitory_id=plan.dormitory_id,
        )
    db.commit()
    return {"ok": True}


@router.delete("/plans/{plan_id}", status_code=204)
def cancel_plan(plan_id: UUID, user: SubscribedUser, membership: Membership, db: DbSession) -> None:
    identity_lock(db)
    plan = db.get(EmployeePlan, str(plan_id))
    if plan is None or plan.dormitory_id not in dormitory_scope(db, membership):
        raise HTTPException(404, "План не найден")
    event(
        db,
        plan.employee_id,
        "plan",
        "План отменён",
        user.id,
        dormitory_id=plan.dormitory_id,
        snapshot={"kind": plan.kind, "date": plan.date.isoformat(), "comment": plan.comment},
    )
    db.delete(plan)
    db.commit()


@router.post("/merges/{merge_id}/undo")
def undo_merge(
    merge_id: UUID,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> dict[str, bool]:
    identity_lock(db)
    operation = db.get(EmployeeMerge, str(merge_id))
    if operation is None:
        raise HTTPException(404, "Операция объединения не найдена")
    # Операторское слияние переносит ссылки и историю физически: откат оставил бы
    # полувосстановленную карточку без строк, поэтому отменять его нельзя.
    if operation.reason == personnel_merge.MERGE_REASON:
        raise HTTPException(409, personnel_merge.MERGE_UNDO_UNSUPPORTED_DETAIL)
    # Объединение касается карточек, у которых нет своей организации: проверяем,
    # что хотя бы одна из них видна в общежитиях организации из сессии.
    employee_in_scope(
        db,
        operation.source_id,
        dormitory_scope(db, membership),
        organization_id=membership.organization_id,
    )
    if operation.undone_at:
        raise HTTPException(409, "Объединение уже отменено")
    source = db.get(Employee, operation.source_id)
    if source is None or source.merged_into_id != operation.target_id:
        raise HTTPException(409, "Связь карточек изменилась. Обновите страницу")
    source.merged_into_id = None
    operation.undone_at, operation.undone_by_id = datetime.now(UTC), user.id
    for id in (operation.source_id, operation.target_id):
        event(
            db,
            id,
            "identity",
            "Отменено объединение карточек",
            user.id,
            snapshot={"merge_id": operation.id},
        )
    db.commit()
    return {"ok": True}


def require_preferences_access(user: SubscribedUser, db: DbSession) -> None:
    """Деактивированному отказ приходит до разбора тела запроса."""
    ensure_membership_enabled(db, user)


@router.put("/preferences", dependencies=[Depends(require_preferences_access)])
def preferences(payload: PreferencesInput, user: SubscribedUser, db: DbSession) -> dict[str, Any]:
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    item = db.get(PersonnelPreferences, user.id)
    if (item.revision if item else 0) != payload.revision:
        raise HTTPException(
            409, "Настройки изменены в другом окне. Обновите страницу перед сохранением"
        )
    if not item:
        item = PersonnelPreferences(user_id=user.id, revision=0)
        db.add(item)
    settings = payload.model_dump(
        mode="json", by_alias=True, exclude={"revision", "employee_list_columns"}
    )
    columns = payload.employee_list_columns
    # Старые клиенты сохраняют блоки и списки отдельно от настройки столбцов.
    if "employee_list_columns" not in payload.model_fields_set:
        columns = (item.settings or {}).get("employee_list_columns")
    if columns is not None:
        settings["employee_list_columns"] = columns
    item.settings = settings
    item.revision += 1
    db.commit()
    return {"revision": item.revision, **item.settings}


@router.get("/bindings/{dormitory_id}/{table_key}")
def get_binding(
    dormitory_id: int,
    table_key: TableKey,
    _user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> dict[str, Any]:
    columns = read_columns(db, dormitory_id, table_key)
    item = db.scalar(
        select(PersonnelBinding).where(
            PersonnelBinding.dormitory_id == dormitory_id, PersonnelBinding.table_key == table_key
        )
    )
    result = {
        "fields": entry_fields_from(item, columns)
        if table_key == "residents"
        else item.fields
        if item
        else {},
        "columns": [
            {
                "id": c.id,
                "name": c.name,
                "kind": c.kind,
                "builtin_key": c.builtin_key,
                "has_fill": bool(c.fill),
                "can_convert_to_text": table_key == "residents"
                and c.kind == "number"
                # Чтение не берёт блокировку организации: проверка ничего не меняет.
                and column_type_change_reason(db, c, lock=False) is None,
            }
            for c in columns
            if not c.archived and c.kind != "action"
        ],
    }
    db.commit()
    return result


@router.put("/bindings/{dormitory_id}/{table_key}")
def save_binding(
    dormitory_id: int,
    table_key: TableKey,
    payload: BindingInput,
    user: SubscribedUser,
    db: DbSession,
    _dormitory: OwnDormitory,
) -> dict[str, bool]:
    if table_key == "residents":
        lock_dormitory(db, dormitory_id)
        require_writable_table(db, dormitory_id, table_key)
        for resident in save_entry_fields(
            db,
            dormitory_id,
            {str(role): column for role, column in payload.fields.items()},
            payload.convert_phone_to_text,
        ):
            record_changed(
                db, resident, user.id, kind="source", title="Настроены столбцы формы добавления"
            )
        db.commit()
        return {"ok": True}
    if not (table_key.startswith("custom_") or table_key == "archive"):
        raise HTTPException(422, "Основные таблицы уже связаны по встроенным полям")
    lock_dormitory(db, dormitory_id)
    require_writable_table(db, dormitory_id, table_key)
    columns = {
        c.id: c
        for c in ensure_columns(db, dormitory_id, table_key)
        if not c.archived and not c.builtin_key
    }
    if len(set(payload.fields.values())) != len(payload.fields):
        raise HTTPException(422, "Один столбец нельзя назначить нескольким полям")
    for field, column_id in payload.fields.items():
        col = columns.get(column_id)
        if col and col.fill:
            raise HTTPException(
                409, "Связанный столбец нельзя назначить полю персонала. Выберите ручной столбец."
            )
        kinds = (
            ("date",)
            if field.startswith("shift_")
            else ("text", "number")
            if field == "personnel_number"
            else ("text",)
        )
        if col is None or col.kind not in kinds:
            raise HTTPException(422, "Выберите столбцы подходящего типа из этой таблицы")
    item = db.scalar(
        select(PersonnelBinding).where(
            PersonnelBinding.dormitory_id == dormitory_id, PersonnelBinding.table_key == table_key
        )
    ) or PersonnelBinding(dormitory_id=dormitory_id, table_key=table_key)
    item.fields = {str(field): column_id for field, column_id in payload.fields.items()}
    db.add(item)
    db.flush()
    binding_model: type[CustomTabEntry | ArchiveEntry] = (
        CustomTabEntry if table_key.startswith("custom_") else ArchiveEntry
    )
    rows = select(binding_model).where(binding_model.dormitory_id == dormitory_id)
    if binding_model is CustomTabEntry:
        rows = rows.where(CustomTabEntry.tab_id == int(table_key[7:]))
    for row in db.scalars(rows):
        record_changed(
            db,
            cast(Row, row),
            user.id,
            kind="source",
            title="Настроено сопоставление полей таблицы",
        )
    db.commit()
    return {"ok": True}
