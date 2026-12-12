"""Входные данные раздела персонала."""

from datetime import date as CalendarDate
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictStr,
    field_validator,
    model_validator,
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class IdentityFields(StrictModel):
    full_name: str | None = Field(default=None, max_length=255)
    personnel_number: str | None = Field(default=None, max_length=40)
    phone: str | None = Field(default=None, max_length=30)

    @field_validator("full_name", "personnel_number", "phone")
    @classmethod
    def nonempty(cls, value: str | None) -> str | None:
        return value or None


class IdentityChoice(IdentityFields):
    mode: Literal["existing", "new", "pending"]
    employee_id: UUID | None = None
    check_token: str = Field(min_length=64, max_length=64)

    @model_validator(mode="after")
    def valid_choice(self) -> "IdentityChoice":
        if self.mode == "existing" and not self.employee_id:
            raise ValueError("Выберите существующую карточку")
        if self.mode != "existing" and not any((self.full_name, self.personnel_number, self.phone)):
            raise ValueError("Укажите хотя бы ФИО, табельный номер или телефон")
        return self


class RecordCreate(StrictModel):
    dormitory_id: int = Field(ge=1)
    table_key: str = Field(pattern=r"^(residents|inflow|outflow|archive|custom_[1-9][0-9]*)$")
    identity: IdentityChoice
    values: dict[str, Any] = Field(default_factory=dict)
    entry_columns: dict[Literal["full_name", "phone"], int] | None = None


class RecordByEmployee(StrictModel):
    """Строка таблицы общежития создаётся только по существующей карточке."""

    dormitory_id: int = Field(ge=1)
    table_key: str = Field(pattern=r"^(residents|inflow|outflow|archive|custom_[1-9][0-9]*)$")
    employee_id: UUID
    values: dict[str, Any] = Field(default_factory=dict)


class RecordLink(StrictModel):
    dormitory_id: int = Field(ge=1)
    table_key: str = Field(pattern=r"^(residents|inflow|outflow|archive|custom_[1-9][0-9]*)$")
    row_id: int = Field(ge=1)
    identity: IdentityChoice


class EmployeeUpdate(IdentityFields):
    """Правка карточки в обычной форме.

    `personnel_number` меняется здесь же (#360): номер проверяется на
    уникальность в пределах организации, конфликт возвращает `409`. Значение
    участника объединённой карточки принимается без смены, как и раньше.
    """

    identity_status: Literal["pending", "confirmed"] = "confirmed"


class LegacyBackfillInput(StrictModel):
    """Подтверждение backfill: по умолчанию только сухой прогон (#348)."""

    dry_run: bool = True


class EmployeeCreate(StrictModel):
    """Новая карточка напрямую из раздела «Персонал» (#339).

    Табельный номер обязателен: он ключ в пределах организации. ФИО и телефон
    необязательны.
    """

    full_name: str | None = Field(default=None, max_length=255)
    personnel_number: str = Field(min_length=1, max_length=40)
    phone: str | None = Field(default=None, max_length=30)

    @field_validator("full_name", "phone")
    @classmethod
    def nonempty(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("personnel_number")
    @classmethod
    def number_required(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Укажите табельный номер")
        return value


class PersonnelNumberInput(StrictModel):
    """Исправление табельного номера владельцем организации (#339).

    Оставлено для совместимости: обычная форма карточки тоже меняет номер с той
    же проверкой уникальности (#360).
    """

    personnel_number: str = Field(min_length=1, max_length=40)

    @field_validator("personnel_number")
    @classmethod
    def number_required(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Укажите табельный номер")
        return value


CardIdentityField = Literal["full_name", "personnel_number", "phone"]


class CardFieldChoice(StrictModel):
    field: CardIdentityField
    value: str | None = Field(max_length=255)
    token: str = Field(min_length=64, max_length=64)


class NoteInput(StrictModel):
    text: str = Field(min_length=1, max_length=1500)


class ArrivalPerson(StrictModel):
    id: UUID
    full_name: str = Field(default="", max_length=255)
    custom_values: dict[str, StrictStr | StrictBool] = Field(default_factory=dict, max_length=240)

    @field_validator("full_name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Недопустимый символ в ФИО")
        return " ".join(value.split())


class ArrivalInput(StrictModel):
    date: CalendarDate
    dormitory_id: int = Field(ge=1)
    count: int = Field(ge=1, le=10000, strict=True)
    names: list[str] = Field(default_factory=list, max_length=10000)
    people: list[ArrivalPerson] | None = Field(default=None, max_length=10000)
    custom_values: dict[str, StrictStr | StrictBool] = Field(default_factory=dict, max_length=240)
    settings_revision: int | None = Field(default=None, ge=0, strict=True)

    @field_validator("names")
    @classmethod
    def valid_names(cls, names: list[str]) -> list[str]:
        normalized = [" ".join(name.split()) for name in names]
        if any(not name or len(name) > 255 or "\x00" in name for name in normalized):
            raise ValueError("Каждое ФИО должно содержать от 1 до 255 символов")
        return normalized

    @model_validator(mode="after")
    def valid_count(self) -> "ArrivalInput":
        if len(self.names) > self.count:
            raise ValueError("Количество ФИО не должно превышать количество приезжающих")
        if self.people is not None:
            if len(self.people) != self.count:
                raise ValueError("Число строк людей должно совпадать с количеством человек")
            if len({person.id for person in self.people}) != len(self.people):
                raise ValueError("Идентификаторы людей должны отличаться")
            names = [person.full_name for person in self.people if person.full_name]
            if "names" in self.model_fields_set and self.names != names:
                raise ValueError("ФИО должны совпадать со строками людей")
            self.names = names
            if self.settings_revision is None:
                raise ValueError("Передайте ревизию настроек полей")
        return self


class ArrivalUpdate(ArrivalInput):
    revision: int = Field(ge=0)


class EmployeeArrivalInput(StrictModel):
    date: CalendarDate
    dormitory_id: int = Field(ge=1, le=2147483647)
    values: dict[str, StrictStr | StrictBool] = Field(default_factory=dict, max_length=40)


class EmployeeProfileLookup(StrictModel):
    full_name: str = Field(min_length=1, max_length=255)


class PlanInput(StrictModel):
    date: CalendarDate
    end: CalendarDate
    dormitory_id: int = Field(ge=1)
    confirmed: bool = False
    comment: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def valid_dates(self) -> "PlanInput":
        if self.end < self.date:
            raise ValueError("Окончание вахты должно быть не раньше заезда")
        return self


class PlanUpdate(StrictModel):
    confirmed: bool


class BindingInput(StrictModel):
    fields: dict[
        Literal["full_name", "personnel_number", "phone", "shift_start", "shift_end", "reason"], int
    ]
    convert_phone_to_text: bool = False


ListFilter = Literal["all", "current", "ending"]


class FinishedShift(BaseModel):
    id: int
    employee_id: str
    full_name: str | None
    dormitory_id: int
    departure_date: CalendarDate
    notes: str | None


class EmployeeColumnFilter(StrictModel):
    field: str = Field(min_length=1, max_length=255)
    operator: Literal["contains", "equals", "empty", "filled", "from", "to"]
    value: str = Field(default="", max_length=255)

    @field_validator("field")
    @classmethod
    def supported_field(cls, value: str) -> str:
        if value == "shift_decision":
            raise ValueError("Фильтр по решению об окончании вахты больше не поддерживается")
        return value


class PersonnelExportInput(StrictModel):
    name: str = Field(default="Выбранные сотрудники", min_length=1, max_length=120)
    employee_ids: list[UUID] = Field(min_length=1, max_length=5000)
    columns: list[list[int]] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def export_limits(self) -> "PersonnelExportInput":
        if len(set(self.employee_ids)) != len(self.employee_ids):
            raise ValueError("Сотрудники в выгрузке не должны повторяться")
        if any(not ids or len(ids) > 1000 or any(id < 1 for id in ids) for ids in self.columns):
            raise ValueError("Некорректный столбец выгрузки")
        return self


class SavedListPeriod(StrictModel):
    start: CalendarDate = Field(alias="from")
    to: CalendarDate

    @model_validator(mode="after")
    def chronological(self) -> "SavedListPeriod":
        if self.start > self.to:
            raise ValueError("Дата «От» должна быть не позже даты «До»")
        return self


class SavedList(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=120)
    filter: ListFilter = "all"
    dormitory: int | None = Field(default=None, ge=1)
    days: int = Field(default=5, ge=1, le=365)
    period: SavedListPeriod | None = None
    query: str = Field(default="", max_length=255)
    scope: list[int] = Field(default_factory=list, max_length=1000)
    column_filters: list[EmployeeColumnFilter] = Field(default_factory=list, max_length=10)


class Block(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    kind: Literal["residents", "ending", "contacts", "plans", "saved"]
    title: str = Field(min_length=1, max_length=120)
    scope: list[int] = Field(default_factory=list, max_length=1000)
    days: int = Field(default=5, ge=1, le=365)
    limit: int = Field(default=4, ge=1, le=20)
    wide: bool = False
    saved_list_id: str | None = Field(default=None, max_length=80)


class PersonnelSourceModel(StrictModel):
    """Строка-источник в карточке сотрудника."""

    table_key: str
    row_id: int
    dormitory_id: int
    source_name: str
    values: dict[str, Any]


class PersonnelEmployeeModel(StrictModel):
    """Карточка сотрудника — тот же набор полей, что отдаёт рабочая поверхность."""

    id: str
    full_name: str | None = None
    personnel_number: str | None = None
    phone: str | None = None
    identity_status: str
    member_ids: list[str]
    sources: list[PersonnelSourceModel]
    current: list[PersonnelSourceModel]
    history_dormitory_ids: list[int]
    variants: dict[str, list[str]]


class EmployeePage(StrictModel):
    """Страница сотрудников: `total` и `pages` считаются по всему списку (#247)."""

    items: list[PersonnelEmployeeModel]
    total: int
    # Сводка по всем фильтрам срока (#375): страница считает их из того же
    # отбора, поэтому клиенту не нужны отдельные запросы `per_page=1`.
    totals: dict[str, int]
    page: int
    per_page: int
    pages: int


class BlockEvent(StrictModel):
    date: str
    count: int


class BlockDormitory(StrictModel):
    id: int
    name: str
    client_name: str | None = None
    is_archived: bool
    count: int


class BlockPreview(StrictModel):
    """Превью блока рабочей поверхности при `?employees=none` (#247).

    Подписи дат, цвета и легенда диаграммы остаются на клиенте: здесь только
    данные, которые раньше он считал по полному массиву сотрудников.
    """

    id: str
    kind: Literal["residents", "ending", "contacts", "plans", "saved"]
    title: str
    count: int
    items: list[PersonnelEmployeeModel]
    events: list[BlockEvent]
    dorms: list[BlockDormitory]
    missing_list: bool


class PreferencesInput(StrictModel):
    revision: int = Field(ge=0)
    blocks: list[Block] = Field(max_length=20)
    lists: list[SavedList] = Field(default_factory=list, max_length=50)
    employee_list_columns: list[Annotated[str, Field(min_length=1, max_length=255)]] | None = Field(
        default=None, max_length=1000
    )

    @model_validator(mode="after")
    def unique_ids(self) -> "PreferencesInput":
        for values in (self.blocks, self.lists):
            if len({item.id for item in values}) != len(values):
                raise ValueError("Идентификаторы элементов должны быть уникальны")
        columns = self.employee_list_columns
        if columns is not None and len(set(columns)) != len(columns):
            raise ValueError("Столбцы списка сотрудников не должны повторяться")
        if any(id < 1 for block in self.blocks for id in block.scope) or any(
            id < 1 for item in self.lists for id in item.scope
        ):
            raise ValueError("Некорректное общежитие в блоке")
        return self
