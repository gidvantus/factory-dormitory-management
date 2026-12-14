"""Конструктор и порядок блоков дашборда в пределах организации пользователя.

Раскладка, блоки и лимит «до 100 блоков» — свои у каждой организации: чужая
раскладка другую не двигает, чужой блок отвечает `404`, как несуществующий.
`organization_id` в ответы не попадает — контракт `/api/dashboard/layout` тот же.
"""

from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import read_cache
from app.access import SUBSCRIBED_USER_RESPONSES, SubscribedUser, scoped_dormitories
from app.api.organization import Membership
from app.dashboard_blocks import (
    calculate_widget,
    check_revision,
    layout_response,
    layout_row,
    source_catalog,
    validate_config,
)
from app.dashboard_summary_sources import (
    selected_summary_reports,
    summary_report_catalog,
    summary_report_metrics,
    validate_summary_report_sources,
    visible_summary_report,
)
from app.db import get_db
from app.models.dashboard_block import DashboardBlock
from app.report_readiness import today_moscow
from app.schemas.dashboard import DashboardSummaryReportSeries
from app.schemas.dashboard_block import (
    CatalogDormitory,
    DashboardSummaryPreview,
    DashboardSummaryReportSource,
    DashboardSummarySettings,
    LayoutMutation,
    LayoutResponse,
    WidgetConfig,
    WidgetDefinition,
    WidgetMutation,
    WidgetResult,
)

router = APIRouter(
    prefix="/dashboard", tags=["dashboard-blocks"], responses={**SUBSCRIBED_USER_RESPONSES}
)
DbSession = Annotated[Session, Depends(get_db)]
BlockId = Annotated[int, Path(ge=1)]


@router.post("/preview", response_model=WidgetResult)
def preview_block(
    payload: WidgetConfig,
    user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    from_date: Annotated[date, Query(alias="from")],
    to_date: Annotated[date, Query(alias="to")],
) -> WidgetResult:
    if from_date > to_date or (to_date - from_date).days > 365:
        raise HTTPException(422, "Выберите период не длиннее года")
    validate_config(db, payload, membership.organization_id)
    end = min(to_date, today_moscow()) if from_date <= today_moscow() else None
    if payload.source_kind == "arrival_plan" or payload.display == "summary":
        end = to_date
    dormitories = scoped_dormitories(db, membership.organization_id)
    return calculate_widget(
        db, user, WidgetDefinition(id=0, config=payload), dormitories, from_date, end, {}
    )


@router.get("/sources", response_model=list[CatalogDormitory])
def read_sources(
    _user: SubscribedUser, membership: Membership, db: DbSession
) -> list[CatalogDormitory]:
    result = source_catalog(db, membership.organization_id)
    db.commit()
    return result


@router.get("/summary/report-rows", response_model=list[DashboardSummaryReportSource])
def read_summary_report_rows(
    _user: SubscribedUser, membership: Membership, db: DbSession
) -> list[DashboardSummaryReportSource]:
    return summary_report_catalog(
        db, membership, scoped_dormitories(db, membership.organization_id)
    )


@router.post("/summary/preview", response_model=dict[str, DashboardSummaryReportSeries])
def preview_summary_reports(
    payload: DashboardSummaryPreview,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
    from_date: Annotated[date, Query(alias="from")],
    to_date: Annotated[date, Query(alias="to")],
) -> dict[str, DashboardSummaryReportSeries]:
    if from_date > to_date or (to_date - from_date).days > 365:
        raise HTTPException(422, "Выберите период не длиннее года")
    if not payload.sources:
        return {}
    dormitories = scoped_dormitories(db, membership.organization_id)
    stored = DashboardSummarySettings.model_validate(
        layout_row(db, membership.organization_id).summary_settings
    )
    validate_summary_report_sources(db, membership, dormitories, payload.sources, stored)
    end = min(to_date, today_moscow())
    if end < from_date:
        return summary_report_metrics(payload.sources, [], {})
    days = [from_date + timedelta(days=index) for index in range((end - from_date).days + 1)]
    visible = [dorm for dorm in dormitories if visible_summary_report(membership, dorm)]
    ids = [dorm.id for dorm in visible]
    read_cache.set_dormitory_scope(db, ids)
    read_cache.prefetch_report_rows(db, ids)
    reports = {dorm.id: read_cache.report(db, dorm.id, dorm, from_date, end) for dorm in visible}
    return summary_report_metrics(payload.sources, days, reports)


@router.get("/layout", response_model=LayoutResponse)
def read_layout(_user: SubscribedUser, membership: Membership, db: DbSession) -> LayoutResponse:
    return layout_response(db, membership.organization_id)


@router.put("/layout", response_model=LayoutResponse)
def update_layout(
    payload: LayoutMutation, _user: SubscribedUser, membership: Membership, db: DbSession
) -> LayoutResponse:
    organization_id = membership.organization_id
    layout = layout_row(db, organization_id, lock=True)
    check_revision(layout, payload.revision)
    previous = layout_response(db, organization_id, layout)
    keys = set(previous.order)
    if (
        len(payload.order) != len(keys)
        or set(payload.order) != keys
        or len(set(payload.hidden)) != len(payload.hidden)
        or not set(payload.hidden) <= keys
    ):
        raise HTTPException(422, "Укажите каждый существующий блок ровно один раз")
    if payload.summary_settings is not None:
        sources = selected_summary_reports(payload.summary_settings)
        if sources:
            validate_summary_report_sources(
                db,
                membership,
                scoped_dormitories(db, organization_id),
                sources,
                previous.summary_settings,
            )
        layout.summary_settings = payload.summary_settings.model_dump(mode="json")
    layout.order, layout.hidden = payload.order, payload.hidden
    if payload.builtin_settings is not None:
        layout.builtin_settings = {
            key: config.model_dump() for key, config in payload.builtin_settings.items()
        }
    layout.revision += 1
    db.commit()
    return layout_response(db, organization_id, layout)


@router.post("/blocks", response_model=LayoutResponse, status_code=201)
def create_block(
    payload: WidgetMutation, user: SubscribedUser, membership: Membership, db: DbSession
) -> LayoutResponse:
    organization_id = membership.organization_id
    layout = layout_row(db, organization_id, lock=True)
    check_revision(layout, payload.revision)
    # Лимит считается в пределах организации: 100 блоков одной организации
    # не исчерпывают его для другой.
    block_count = db.scalar(
        select(func.count())
        .select_from(DashboardBlock)
        .where(DashboardBlock.organization_id == organization_id)
    )
    if (block_count or 0) >= 100:
        raise HTTPException(422, "На дашборде можно создать до 100 пользовательских блоков")
    config = validate_config(db, payload.config, organization_id)
    block = DashboardBlock(
        config=config.model_dump(mode="json"),
        created_by_id=user.id,
        organization_id=organization_id,
    )
    db.add(block)
    db.flush()
    layout.order = [*layout.order, f"custom:{block.id}"]
    layout.revision += 1
    db.commit()
    return layout_response(db, organization_id, layout)


def own_block(db: Session, organization_id: int, block_id: int) -> DashboardBlock:
    """Блок этой организации; чужой неотличим от несуществующего — тот же `404`."""
    block = db.scalar(
        select(DashboardBlock).where(
            DashboardBlock.id == block_id, DashboardBlock.organization_id == organization_id
        )
    )
    if block is None:
        raise HTTPException(404, "Блок не найден")
    return block


@router.put("/blocks/{block_id}", response_model=LayoutResponse)
def update_block(
    block_id: BlockId,
    payload: WidgetMutation,
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> LayoutResponse:
    organization_id = membership.organization_id
    layout = layout_row(db, organization_id, lock=True)
    check_revision(layout, payload.revision)
    block = own_block(db, organization_id, block_id)
    payload_config = validate_config(db, payload.config, organization_id)
    block.config = payload_config.model_dump(mode="json")
    layout.revision += 1
    db.commit()
    return layout_response(db, organization_id, layout)


@router.delete("/blocks/{block_id}", response_model=LayoutResponse)
def delete_block(
    block_id: BlockId,
    revision: Annotated[int, Query(ge=0)],
    _user: SubscribedUser,
    membership: Membership,
    db: DbSession,
) -> LayoutResponse:
    organization_id = membership.organization_id
    layout = layout_row(db, organization_id, lock=True)
    check_revision(layout, revision)
    block = own_block(db, organization_id, block_id)
    db.delete(block)
    key = f"custom:{block_id}"
    layout.order = [item for item in layout.order if item != key]
    layout.hidden = [item for item in layout.hidden if item != key]
    layout.revision += 1
    db.commit()
    return layout_response(db, organization_id, layout)
