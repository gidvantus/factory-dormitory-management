"""Предварительное сравнение и подтверждение перевода проживающего."""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.resident_outflow import ResidentOutflowPreview
from app.schemas.transfer_columns import TransferColumnChoice, TransferWarning


class TransferPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_dormitory_id: int = Field(ge=1, le=2147483647)
    month: date

    @field_validator("month")
    @classmethod
    def first_day(cls, value: date) -> date:
        if value.day != 1:
            raise ValueError("Укажите первый день месяца")
        return value


class TransferResidentRequest(TransferPreviewRequest):
    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirm_loss: bool = Field(default=False, strict=True)
    reason: str = Field(min_length=1, max_length=255)
    departure_date: date

    @field_validator("reason")
    @classmethod
    def nonempty_reason(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Укажите причину оттока")
        return value

    @field_validator("departure_date")
    @classmethod
    def representable_end(cls, value: date) -> date:
        if value == date.max:
            raise ValueError("Укажите корректную дату оттока")
        return value


class TransferPreviewResponse(BaseModel):
    target_dormitory_id: int
    matched_columns: list[str]
    warnings: list[TransferWarning]
    empty_columns: list[str]
    preview_token: str
    column_choices: list[TransferColumnChoice] = Field(default_factory=list)
    outflow: ResidentOutflowPreview


class TransferResidentResponse(BaseModel):
    outflow_id: int
    inflow_id: int
