"""Модели таблиц."""

from app.models.activation import ActivationToken
from app.models.arrival_plan import ArrivalPlan, ArrivalSettings, ArrivalVisit
from app.models.audit import AuditEvent
from app.models.base import Base
from app.models.company_details import CompanyDetails
from app.models.crm import CrmCard
from app.models.custom_tab import CustomTab, CustomTabEntry
from app.models.dashboard_block import DashboardBlock, DashboardLayout
from app.models.document import Document
from app.models.dormitory import Dormitory
from app.models.dormitory_history import DormitoryDataEvent
from app.models.dormitory_template import DormitoryTemplate
from app.models.hostel import Hostel, HostelCell, HostelOccupancyChange, HostelTemplate
from app.models.import_job import ImportJob
from app.models.inflow import PersonnelInflow
from app.models.invoice import Invoice, InvoiceDocument, InvoiceItem
from app.models.mail_template import MailTemplate
from app.models.notification_builder import PersonalNotification
from app.models.organization import Organization, OrganizationMember
from app.models.outflow import PersonnelOutflow
from app.models.outflow_reason import OutflowReason
from app.models.payment import PaymentEntry
from app.models.personnel import (
    Employee,
    EmployeeAlias,
    EmployeeEvent,
    EmployeeMerge,
    EmployeeNote,
    EmployeePlan,
    EmployeeSeparation,
    PersonnelBinding,
    PersonnelPreferences,
)
from app.models.personnel_builder import PersonnelBuilder
from app.models.personnel_import_job import PersonnelImportJob, PersonnelImportProgress
from app.models.push import PushSubscription
from app.models.recovery_request import RecoveryRequest
from app.models.report import ReportCell, ReportRow
from app.models.report_readiness import ReportReadiness
from app.models.report_template import ReportTemplate, ReportTemplateRow
from app.models.resident import Resident, ResidentHistory
from app.models.role_permission import RolePermission
from app.models.solution import OrganizationSolution, Solution
from app.models.statistics_report import StatisticsReport
from app.models.table_column import ArchiveEntry, TableColumn
from app.models.table_import_job import TableImportJob
from app.models.table_view import TableView
from app.models.tariff import Tariff
from app.models.telegram import (
    NotificationDelivery,
    NotificationRule,
    TelegramLink,
)
from app.models.uploaded_file import UploadedFile
from app.models.user import User

__all__ = [
    "ActivationToken",
    "ArchiveEntry",
    "ArrivalPlan",
    "ArrivalSettings",
    "ArrivalVisit",
    "AuditEvent",
    "Base",
    "CompanyDetails",
    "CrmCard",
    "CustomTab",
    "CustomTabEntry",
    "DashboardBlock",
    "DashboardLayout",
    "Document",
    "Dormitory",
    "DormitoryDataEvent",
    "DormitoryTemplate",
    "Employee",
    "EmployeeAlias",
    "EmployeeEvent",
    "EmployeeMerge",
    "EmployeeNote",
    "EmployeePlan",
    "EmployeeSeparation",
    "Hostel",
    "HostelCell",
    "HostelOccupancyChange",
    "HostelTemplate",
    "ImportJob",
    "Invoice",
    "InvoiceDocument",
    "InvoiceItem",
    "MailTemplate",
    "NotificationDelivery",
    "NotificationRule",
    "Organization",
    "OrganizationMember",
    "OrganizationSolution",
    "OutflowReason",
    "PaymentEntry",
    "PersonalNotification",
    "PersonnelBinding",
    "PersonnelBuilder",
    "PersonnelImportJob",
    "PersonnelImportProgress",
    "PersonnelInflow",
    "PersonnelOutflow",
    "PersonnelPreferences",
    "PushSubscription",
    "RecoveryRequest",
    "ReportCell",
    "ReportReadiness",
    "ReportRow",
    "ReportTemplate",
    "ReportTemplateRow",
    "Resident",
    "ResidentHistory",
    "RolePermission",
    "Solution",
    "StatisticsReport",
    "TableColumn",
    "TableImportJob",
    "TableView",
    "Tariff",
    "TelegramLink",
    "UploadedFile",
    "User",
]
