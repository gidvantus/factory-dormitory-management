"""Проверяемые настройки столбцов и связей отчёта."""

from typing import Annotated, Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

BuiltinTableKey = Literal["residents", "inflow", "outflow", "advance", "settlement", "archive"]
TableKey = BuiltinTableKey | Annotated[str, Field(pattern=r"^custom_[1-9][0-9]{0,9}$")]
ColumnKind = Literal["text", "number", "date", "checkbox", "select", "action", "hostel"]


class ColumnOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    archived: bool = False

    @field_validator("label")
    @classmethod
    def label_not_blank(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value or "\x00" in value:
            raise ValueError("Укажите название варианта")
        return value


class ColumnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    kind: ColumnKind
    options: list[ColumnOption] = Field(default_factory=list, max_length=200)
    client_id: int | None = Field(default=None, le=-1, ge=-2147483647)
    fill: "CellFill | None" = None

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value or "\x00" in value:
            raise ValueError("Укажите название столбца")
        return value


class ColumnResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    table_key: TableKey
    builtin_key: str | None
    name: str
    kind: str
    position: int
    options: list[dict[str, Any]]
    archived: bool
    fill: "CellFill | None" = None
    type_change_reason: str | None = None
    # Системный named-столбец (`SYSTEM_NAMED`): у притока/оттока так опознаётся
    # «Телефон». Его значение подтягивается из карточки и в ячейке не редактируется.
    system_named: bool = False


class CellFill(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["pick", "lookup"]
    source: TableKey | Literal["personnel"]
    field: str = Field(min_length=1, max_length=64)
    match_column_id: int | None = Field(default=None, ge=-2147483647, le=2147483647)
    update: Literal["live", "copy"] = "live"

    @field_validator("field")
    @classmethod
    def canonical_field(cls, value: str) -> str:
        if value.lstrip("-").isdecimal():
            number = int(value)
            if number == 0 or abs(number) > 2147483647:
                raise ValueError("Некорректный идентификатор столбца")
            return str(number)
        return value


class CellSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_id: str | None = Field(default=None, min_length=1, max_length=64)


class CellRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str | bool | int | float | None


class ReportLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table_key: TableKey
    column_id: int = Field(ge=1)
    operator: Literal["equals", "not_empty"] = "equals"
    value: str | bool | int | float | None = None
    date_column_id: int | None = Field(default=None, ge=1)


PlaceMetric = Literal[
    "residents_m",
    "residents_f",
    "residents_total",
    "paid_m",
    "paid_f",
    "paid_total",
    "free_m",
    "free_f",
    "free_total",
]


class PlaceReportLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table_key: Literal["places"]
    hostel_id: int | None = Field(default=None, ge=1)
    metric: PlaceMetric


class ArrivalPlanReportLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    table_key: Literal["arrival_plan"]


ReportSourceLink = ReportLink | PlaceReportLink | ArrivalPlanReportLink
report_link_adapter: TypeAdapter[ReportSourceLink] = TypeAdapter(cast(Any, ReportSourceLink))
