"""Business dashboard, report listing and audited CSV/XLSX export endpoints (Phase 5-B3).

Every endpoint re-reads the actor's permissions; aggregates need `business_dashboard.read`
and each report family keeps its own read permission(s) with GLOBAL scope. Reads never write
or trigger any financial/provider effect; only an export appends its audited intent record.
"""

from collections.abc import Iterator
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flexvpn import business_reports as reports
from flexvpn.access import PermissionCode, Scope, permission_scope
from flexvpn.admin_auth import CurrentAdmin
from flexvpn.admin_management_api import Database
from flexvpn.admin_sessions import (
    AuthenticatedAdmin,
    AuthenticationRequired,
    current_admin_id,
    require_admin_permission,
)
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import ReportExport
from flexvpn.report_export import csv_stream, xlsx_stream

router = APIRouter(prefix="/admin", tags=["business reports"])
MAX_REPORT_PAGE = 100


@router.get("/business/dashboard", response_model=reports.Dashboard)
def business_dashboard(session: Database, actor: CurrentAdmin) -> reports.Dashboard:
    require_admin_permission(session, actor, PermissionCode.BUSINESS_DASHBOARD_READ)
    return reports.dashboard(session)


@router.get("/business/sales-series", response_model=reports.Series)
def sales_series(
    session: Database,
    actor: CurrentAdmin,
    granularity: Literal["day", "month"] = "day",
    length: Annotated[int, Query(ge=1, le=reports.MAX_SERIES_DAYS)] = 30,
) -> reports.Series:
    require_admin_permission(session, actor, PermissionCode.BUSINESS_DASHBOARD_READ)
    return reports.sales_series(session, granularity, length)


class TopCustomersView(reports.TopCustomers):
    # Profile shortcuts are shown only with an independent GLOBAL users.read grant.
    can_open_profile: bool


@router.get("/business/top-customers", response_model=TopCustomersView)
def top_customers(
    session: Database,
    actor: CurrentAdmin,
    period: Literal["all", "month", "30d"] = "all",
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 10,
) -> TopCustomersView:
    require_admin_permission(session, actor, PermissionCode.BUSINESS_DASHBOARD_READ)
    result = reports.top_customers(session, period_key=period, page=page, page_size=page_size)
    profile = permission_scope(session, actor.admin_id, PermissionCode.USERS_READ) is Scope.GLOBAL
    return TopCustomersView(**result.model_dump(), can_open_profile=profile)


class ColumnView(BaseModel):
    key: str
    label: str
    kind: str
    labels: dict[str, str]


class ReportView(BaseModel):
    key: str
    title: str
    columns: list[ColumnView]
    kinds: list[str]
    states: list[str]
    date_note: str
    can_export: bool


def _view(spec: reports.ReportSpec, can_export: bool) -> ReportView:
    return ReportView(
        key=spec.key,
        title=spec.title,
        columns=[
            ColumnView(key=c.key, label=c.label, kind=c.kind, labels=c.labels) for c in spec.columns
        ],
        kinds=sorted(spec.kinds),
        states=sorted(spec.states),
        date_note=spec.date_note,
        can_export=can_export,
    )


def _visible(session: Session, admin_id: UUID) -> list[reports.ReportSpec]:
    """Reports this admin may read; none at all is a 403, never an empty success."""
    specs = [spec for spec in reports.REPORTS.values() if reports.allowed(session, admin_id, spec)]
    if not specs:
        raise HTTPException(403, "Admin permission required")
    return specs


@router.get("/reports", response_model=list[ReportView])
def list_reports(session: Database, actor: CurrentAdmin) -> list[ReportView]:
    admin_id = current_admin_id(session, actor)
    specs = _visible(session, admin_id)
    export = permission_scope(session, admin_id, PermissionCode.REPORTS_EXPORT) is Scope.GLOBAL
    return [_view(spec, export) for spec in specs]


def _spec(session: Session, actor: AuthenticatedAdmin, key: str) -> reports.ReportSpec:
    admin_id = current_admin_id(session, actor)
    _visible(session, admin_id)
    spec = reports.REPORTS.get(key)
    if spec is None:
        raise LookupError("Unknown report")
    if not reports.allowed(session, admin_id, spec):
        raise HTTPException(403, "Admin permission required")
    return spec


def _filters(
    spec: reports.ReportSpec,
    date_from: date | None,
    date_to: date | None,
    kind: str | None,
    state: str | None,
) -> reports.ReportFilters:
    filters = reports.ReportFilters(date_from, date_to, kind or None, state or None)
    try:
        reports.validate_filters(spec, filters)
    except ValueError:
        raise HTTPException(422, "Invalid report filter") from None
    return filters


class ReportPage(BaseModel):
    report: str
    items: list[dict[str, object]]
    page: int
    page_size: int
    total: int


@router.get("/reports/{key}", response_model=ReportPage)
def report_rows(
    key: str,
    session: Database,
    actor: CurrentAdmin,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_REPORT_PAGE)] = 25,
    date_from: date | None = None,
    date_to: date | None = None,
    kind: Annotated[str | None, Query(max_length=64)] = None,
    state: Annotated[str | None, Query(max_length=64)] = None,
) -> ReportPage:
    spec = _spec(session, actor, key)
    filters = _filters(spec, date_from, date_to, kind, state)
    return ReportPage(
        report=spec.key,
        items=reports.page_rows(session, spec, filters, page=page, page_size=page_size),
        page=page,
        page_size=page_size,
        total=reports.count_rows(session, spec, filters),
    )


class ExportInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["csv", "xlsx"]
    date_from: date | None = None
    date_to: date | None = None
    kind: str | None = None
    state: str | None = None


MEDIA = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


@router.post("/reports/{key}/export")
def export_report(
    key: str, data: ExportInput, request: Request, actor: CurrentAdmin
) -> StreamingResponse:
    engine = request.app.state.database_engine
    with Session(engine) as session:
        try:
            spec = _spec(session, actor, key)
        except AuthenticationRequired:
            raise HTTPException(401, "Admin authentication required") from None
        except LookupError:
            raise HTTPException(404, "not_found") from None
    filters = _filters(spec, data.date_from, data.date_to, data.kind, data.state)
    limit = request.app.state.settings.report_export_max_rows
    # One REPEATABLE READ snapshot backs both the audited row count and the streamed file.
    stream = Session(engine.execution_options(isolation_level="REPEATABLE READ"))
    try:
        total = reports.count_rows(stream, spec, filters)
        with Session(engine) as session, session.begin():
            admin_id = current_admin_id(session, actor)
            export_allowed = (
                permission_scope(session, admin_id, PermissionCode.REPORTS_EXPORT) is Scope.GLOBAL
            )
            if not export_allowed or not reports.allowed(session, admin_id, spec):
                raise HTTPException(403, "Admin permission required")
            if total > limit:
                raise HTTPException(409, "export_too_large")
            record = ReportExport(
                actor_admin_id=admin_id,
                report=spec.key,
                format=data.format,
                filters=filters.as_json(),
                row_count=total,
            )
            session.add(record)
            session.flush()
            record_admin_action(
                session,
                actor_admin_id=admin_id,
                action=AuditAction.REPORT_EXPORTED,
                target_type=AuditTarget.REPORT_EXPORT,
                target_id=record.id,
            )
            export_id: UUID = record.id
            stamp = session.scalar(select(func.to_char(func.now(), "YYYYMMDD-HH24MISS")))
    except AuthenticationRequired:
        stream.close()
        raise HTTPException(401, "Admin authentication required") from None
    except BaseException:
        stream.close()
        raise

    def body() -> Iterator[bytes]:
        try:
            rows = reports.stream_rows(stream, spec, filters, limit=limit)
            if data.format == "csv":
                yield from csv_stream(spec.columns, rows)
            else:
                yield from xlsx_stream(spec.title, spec.columns, rows)
        finally:
            stream.close()

    # Issue #93: the downloaded file is named without the internal project name.
    filename = f"report-{spec.key}-{stamp}.{data.format}"
    return StreamingResponse(
        body(),
        media_type=MEDIA[data.format],
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-FlexVPN-Export": str(export_id),
            "X-FlexVPN-Rows": str(total),
        },
    )
