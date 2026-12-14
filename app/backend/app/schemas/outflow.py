"""Поля таблицы оттока персонала."""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.table_column import ColumnResponse


class ReasonChoice(BaseModel):
    value: str
    label: str


class OutflowFields(BaseModel):
    reason_column: ColumnResponse | None
    departure_column: ColumnResponse | None
    reasons: list[ReasonChoice]


class UpdateOutflowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    departure_date: date | None = None
    personnel_number: str | None = Field(default=None, max_length=40)
    full_name: str | None = Field(default=None, max_length=255)
    shift_start: date | None = None
    reason: str | None = Field(default=None, max_length=255)
    notes: str | None = Field(default=None, max_length=5000)
    additional_info: str | None = Field(default=None, max_length=5000)

    @field_validator("personnel_number", "full_name", "reason", "notes", "additional_info")
    @classmethod
    def trim_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class OutflowResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    custom_values: dict[str, str | bool | int | float | None] = Field(default_factory=dict)

    id: int
    employee_id: str | None = None
    evicted_at: datetime | None = None
    departure_date: date | None
    personnel_number: str | None
    full_name: str | None
    shift_start: date | None
    reason: str | None
    notes: str | None
    additional_info: str | None


class OutflowListRow(OutflowResponse):
    is_transfer_departure: bool = False


class OutflowEvictionPreview(BaseModel):
    preview_token: str


class OutflowEvictionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")
