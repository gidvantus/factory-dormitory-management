"""Машинные коды причин 409 и исключение с кодом для preview-эндпоинтов.

Коды не попадают в тело ответа: контракт API не меняется. Они нужны только
серверному логу, чтобы одинаковый текст `detail` разных веток был различим.
"""

from enum import StrEnum

from fastapi import HTTPException


class DeletionConflictCode(StrEnum):
    """Причины 409 при предпросмотре удаления строки."""

    DISABLED_COLUMN = "deletion.disabled_column"
    TABLE_NOT_WRITABLE = "deletion.table_not_writable"
    STAY_AMBIGUOUS = "deletion.stay_ambiguous"
    DEPARTURE_AMBIGUOUS = "deletion.departure_ambiguous"
    TRANSFER_LINKED = "deletion.transfer_linked"
    HISTORY_OTHER_DORMITORY = "deletion.history_other_dormitory"
    HISTORY_UNLINKED = "deletion.history_unlinked"
    PAYMENTS_OTHER_DORMITORY = "deletion.payments_other_dormitory"
    ARRIVAL_PLAN_OTHER_DORMITORY = "deletion.arrival_plan_other_dormitory"
    ARRIVAL_PLAN_LINK = "deletion.arrival_plan_link"
    INFLOW_SOURCE_CHANGED = "deletion.inflow_source_changed"
    INFLOW_UNLINKED = "deletion.inflow_unlinked"
    OUTFLOW_OTHER_DORMITORY = "deletion.outflow_other_dormitory"
    RESIDENT_OTHER_DORMITORY = "deletion.resident_other_dormitory"


class CancellationConflictCode(StrEnum):
    """Причины 409 при предпросмотре отмены заселения."""

    CLOSED_MISSING_LINK = "settlement.closed.missing_link"
    CLOSED_TRANSFER = "settlement.closed.transfer"
    CLOSED_NOT_OUTFLOW = "settlement.closed.not_outflow"
    CLOSED_OUTFLOW_AMBIGUOUS = "settlement.closed.outflow_ambiguous"
    CLOSED_OUTFLOW_MISMATCH = "settlement.closed.outflow_mismatch"
    CLOSED_SOURCE_EVENT_MISSING = "settlement.closed.source_event_missing"
    CLOSED_ARRIVAL_PLAN_LINK = "settlement.closed.arrival_plan_link"
    CLOSED_OTHER_DORMITORY = "settlement.closed.other_dormitory"
    CLOSED_OCCUPANCY_UNLINKED = "settlement.closed.occupancy_unlinked"
    NOT_SETTLED = "cancellation.not_settled"
    RECORDS_UNAVAILABLE = "cancellation.records_unavailable"
    TABLE_NOT_WRITABLE = "cancellation.table_not_writable"
    RECORDS_CHANGED = "cancellation.records_changed"
    EMPLOYEE_MISMATCH = "cancellation.employee_mismatch"
    ARRIVAL_PLAN_LINK = "cancellation.arrival_plan_link"


class PreviewConflict(HTTPException):
    """409 с машинным кодом причины; `detail` и статус ответа как у HTTPException."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(status_code=409, detail=detail)
        self.code = code
