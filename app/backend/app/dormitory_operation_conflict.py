"""Коды отказов и диагностика предварительных проверок Притока."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Literal

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)


class OperationConflict(HTTPException):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__(status.HTTP_409_CONFLICT, message)
        self.reason = reason


@contextmanager
def log_preview_conflict(
    operation: Literal["row_deletion", "settlement_cancellation"],
    dormitory_id: int,
    table: str,
    row_id: int,
) -> Iterator[None]:
    try:
        yield
    except HTTPException as error:
        if table == "inflow" and error.status_code == status.HTTP_409_CONFLICT:
            reason = error.reason if isinstance(error, OperationConflict) else "unknown_conflict"
            logger.warning(
                "preview_conflict operation=%s dormitory_id=%d table=%s row_id=%d reason=%s",
                operation,
                dormitory_id,
                table,
                row_id,
                reason,
            )
        raise
