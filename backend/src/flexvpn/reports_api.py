"""Business dashboard, report listing and audited CSV/XLSX export endpoints (Phase 5-B3).

Every endpoint re-reads the actor's permissions; aggregates need `business_dashboard.read`
and each report family keeps its own read permission(s) with GLOBAL scope. Reads never write
or trigger any financial/provider effect; only an export appends its audited intent record.
Monthly business expenses (spec §3.1) are read with `business_dashboard.read` and written by the
owner only; they feed the profit statement and never post to the ledger. The owner also turns
the automatic Telegram reports on or off and chooses their admins (spec §3.2).
"""

from collections.abc import Iterator
from datetime import date
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from flexvpn import business_reports as reports
from flexvpn.access import (
    PermissionCode,
    Scope,
    effective_access,
    has_permission,
    permission_scope,
)
from flexvpn.admin_auth import CurrentAdmin
from flexvpn.admin_management_api import Database
from flexvpn.admin_sessions import (
    AuthenticatedAdmin,
    AuthenticationRequired,
    current_admin_id,
    require_admin_permission,
)
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.models import BusinessReportSetting, MonthlyExpense, ReportExport
from flexvpn.report_export import csv_stream, xlsx_stream
from flexvpn.scheduled_reports import KINDS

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


# ------------------------------------------------------------------ monthly expenses

MAX_EXPENSE_RIAL = 10**15
Amount = Annotated[int | None, Field(ge=0, le=MAX_EXPENSE_RIAL, strict=True)]


class MonthExpenses(BaseModel):
    """Totals in rial for one Jalali month; None = not entered (never taken as zero)."""

    model_config = ConfigDict(extra="forbid")
    panels_rial: Amount = None
    servers_rial: Amount = None
    traffic_rial: Amount = None
    ip_rial: Amount = None
    other_rial: Amount = None
    # Also deduct the plans' per-GB cost of services sold (false: these totals already cover it).
    per_gb_cost: bool = True


class SaveExpenses(MonthExpenses):
    # The month the form was opened for: a form left open into a new month never writes it.
    month: date


class MonthView(MonthExpenses):
    month: date
    label: str
    total_rial: int
    missing: list[str]


class ExpensesView(BaseModel):
    current: MonthView
    # Earlier months as saved (newest first); they never change from this page.
    history: list[MonthView]
    can_edit: bool


def _month_view(costs: reports.Costs, month: date) -> MonthView:
    row = costs.months.get(month)
    total, missing = costs.month(month)
    return MonthView(
        month=month,
        label=reports.jalali_label(month),
        total_rial=total,
        missing=missing,
        per_gb_cost=costs.per_gb(month),
        **{name: getattr(row, name) if row else None for name in reports.EXPENSE_FIELDS},
    )


def _owner(session: Session, actor: AuthenticatedAdmin) -> UUID:
    admin_id = current_admin_id(session, actor)
    if not effective_access(session, admin_id).is_owner:
        raise HTTPException(403, "Admin permission required")
    return admin_id


@router.get("/business/expenses", response_model=ExpensesView)
def monthly_expenses(session: Database, actor: CurrentAdmin) -> ExpensesView:
    require_admin_permission(session, actor, PermissionCode.BUSINESS_DASHBOARD_READ)
    costs = reports.load_costs(session)
    current = reports.jalali_month_start(costs.today)
    return ExpensesView(
        current=_month_view(costs, current),
        history=[
            _month_view(costs, month)
            for month in sorted(costs.months, reverse=True)
            if month < current
        ],
        can_edit=effective_access(session, current_admin_id(session, actor)).is_owner,
    )


@router.post("/business/expenses", response_model=ExpensesView)
def save_monthly_expenses(
    data: SaveExpenses, session: Database, actor: CurrentAdmin
) -> ExpensesView:
    """Owner only: set the current Jalali month's totals (absolute values, so a repeated request
    has the same effect). Earlier months are never written here."""
    admin_id = _owner(session, actor)
    month = reports.jalali_month_start(reports.local_date(reports.now_at(session)))
    if data.month != month:
        raise HTTPException(409, "expense_month_changed")
    values = {
        **data.model_dump(exclude={"month"}),
        "updated_by_admin_id": admin_id,
        "updated_at": func.now(),
    }
    row_id = session.scalar(
        insert(MonthlyExpense)
        .values(id=uuid4(), month=month, **values)
        .on_conflict_do_update(index_elements=["month"], set_=values)
        .returning(MonthlyExpense.id)
    )
    assert row_id is not None
    record_admin_action(
        session,
        actor_admin_id=admin_id,
        action=AuditAction.EXPENSE_SAVED,
        target_type=AuditTarget.EXPENSE,
        target_id=row_id,
    )
    session.expire_all()
    return monthly_expenses(session, actor)


# ------------------------------------------------------------------ automatic Telegram reports


class ReportSettingView(BaseModel):
    kind: Literal["daily", "weekly", "monthly"]
    enabled: bool
    admin_ids: list[UUID]


class ReportRecipient(BaseModel):
    admin_id: UUID
    label: str


class ReportSettingsView(BaseModel):
    reports: list[ReportSettingView]
    # Active admins who may read business figures: the only ones a report can go to.
    admins: list[ReportRecipient]


class SaveReportSetting(ReportSettingView):
    model_config = ConfigDict(extra="forbid")
    admin_ids: list[UUID] = Field(max_length=200)


def _report_recipients(session: Session) -> list[ReportRecipient]:
    from flexvpn.models import Admin, TelegramIdentity, User
    from flexvpn.notifications import admin_label

    rows = session.scalars(
        select(Admin.id)
        .join(User, User.id == Admin.user_id)
        .join(TelegramIdentity, TelegramIdentity.user_id == Admin.user_id)
        .where(Admin.is_active.is_(True), User.is_active.is_(True))
        .order_by(Admin.created_at, Admin.id)
    ).all()
    return [
        ReportRecipient(admin_id=admin_id, label=admin_label(session, admin_id))
        for admin_id in rows
        if has_permission(session, admin_id, PermissionCode.BUSINESS_DASHBOARD_READ)
    ]


@router.get("/business/report-settings", response_model=ReportSettingsView)
def report_settings(session: Database, actor: CurrentAdmin) -> ReportSettingsView:
    """Owner only: which automatic reports are on and which admins receive each."""
    _owner(session, actor)
    rows = {row.kind: row for row in session.scalars(select(BusinessReportSetting))}
    admins = _report_recipients(session)
    eligible = {admin.admin_id for admin in admins}
    return ReportSettingsView(
        reports=[
            ReportSettingView(
                kind=kind,
                enabled=bool(rows[kind].enabled) if kind in rows else False,
                # A deactivated admin or one without business read no longer counts as chosen.
                admin_ids=[a for a in rows[kind].admin_ids if a in eligible]
                if kind in rows
                else [],
            )
            for kind in KINDS
        ],
        admins=admins,
    )


@router.post("/business/report-settings", response_model=ReportSettingsView)
def save_report_setting(
    data: SaveReportSetting, session: Database, actor: CurrentAdmin
) -> ReportSettingsView:
    """Owner only: absolute on/off and recipients of one report (a repeat has the same effect).
    Only active admins with `business_dashboard.read` can be chosen; each send checks again."""
    admin_id = _owner(session, actor)
    allowed = {row.admin_id for row in _report_recipients(session)}
    stored = set(
        session.scalar(
            select(BusinessReportSetting.admin_ids).where(BusinessReportSetting.kind == data.kind)
        )
        or ()
    )
    chosen = list(dict.fromkeys(data.admin_ids))
    # A newly added admin must be eligible; one already stored who lost access or was
    # deactivated is simply dropped, so it never blocks a change or turning the report off.
    if any(item not in allowed and item not in stored for item in chosen):
        raise HTTPException(422, "report_recipient_not_allowed")
    chosen = [item for item in chosen if item in allowed]
    values = {
        "enabled": data.enabled,
        "admin_ids": chosen,
        "updated_by_admin_id": admin_id,
        "updated_at": func.now(),
    }
    row_id = session.scalar(
        insert(BusinessReportSetting)
        .values(id=uuid4(), kind=data.kind, **values)
        .on_conflict_do_update(index_elements=["kind"], set_=values)
        .returning(BusinessReportSetting.id)
    )
    assert row_id is not None
    record_admin_action(
        session,
        actor_admin_id=admin_id,
        action=AuditAction.REPORT_SETTING_SAVED,
        target_type=AuditTarget.REPORT_SETTING,
        target_id=row_id,
    )
    session.expire_all()
    return report_settings(session, actor)


# ------------------------------------------------------------------ reports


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
