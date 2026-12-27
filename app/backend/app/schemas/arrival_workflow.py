"""Серверные действия над одной строкой человека в плане заездов."""

from datetime import date as CalendarDate
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.schemas.personnel import StrictModel


class ArrivalPersonAction(StrictModel):
    revision: int = Field(ge=0, strict=True)


class RescheduleArrival(ArrivalPersonAction):
    dormitory_id: int = Field(ge=1, le=2147483647, strict=True)
    date: CalendarDate


class VisitMark(StrictModel):
    plan_id: UUID
    person_id: UUID
    revision: int = Field(ge=0, strict=True)
    status: Literal["arrived", "no_show"]


class ArrivalMappingInput(StrictModel):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    mappings: dict[str, Annotated[int, Field(gt=0, le=2147483647, strict=True)] | None] = Field(
        max_length=60
    )
