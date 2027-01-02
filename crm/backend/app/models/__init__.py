"""Модели таблиц сервиса CRM."""

from app.models.base import Base
from app.models.crm import (
    CrmCard,
    CrmConnector,
    CrmConnectorApplication,
    CrmFunnel,
    CrmFunnelStatus,
    CrmStatus,
)

__all__ = [
    "Base",
    "CrmCard",
    "CrmConnector",
    "CrmConnectorApplication",
    "CrmFunnel",
    "CrmFunnelStatus",
    "CrmStatus",
]
