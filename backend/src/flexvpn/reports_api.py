"""Business dashboard, report listing and audited CSV/XLSX export endpoints (Phase 5-B3).

Every endpoint re-reads the actor's permissions; aggregates need `business_dashboard.read`
and each report family keeps its own read permission(s) with GLOBAL scope. Reads never write
or trigger any financial/provider effect; only an export appends its audited intent record.
Business expenses (spec §3, 2026-12-01) are read with `business_dashboard.read` and recorded
with `pricing.manage` as well; they feed the profit statement only and never post to the ledger.
"""

from collections.abc import Iterator
from datetime import date, timedelta
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flexvpn import business_reports as reports
from flexvpn.access import PermissionCode, Scope, permission_scope
from flexvpn.admin_auth import CurrentAdmin
from flexvpn.admin_management_api import Database, Reference
from flexvpn.admin_sessions import (
    AuthenticatedAdmin,
    AuthenticationRequired,
    current_admin_id,
    require_admin_permission,
)
from flexvpn.audit import AuditAction, AuditTarget, record_admin_action
from flexvpn.idempotency import Outcome, execute_once
from flexvpn.models import BusinessExpense, Product, ProviderConnection, ReportExport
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


# ------------------------------------------------------------------ business expenses

Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=100)]
MAX_EXPENSE_RIAL = 10**15


class ExpenseInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    kind: Literal["monthly", "one_time"]
    # None = the amount is not known yet; the profit of its days is shown as uncertain.
    amount_rial: int | None = Field(default=None, gt=0, le=MAX_EXPENSE_RIAL, strict=True)
    starts_on: date | None = None  # default: today (Tehran)
    ends_on: date | None = None
    provider_connection_id: UUID | None = None
    product_id: UUID | None = None
    server_name: str | None = Field(default=None, max_length=200)
    includes_traffic: bool = False
    note: str | None = Field(default=None, max_length=1000)
    # Edit only: a monthly amount, link or traffic change counts from this day; earlier days keep
    # their figures. On or before the start date the expense is corrected in place.
    effective_from: date | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        self.server_name = self.server_name or None
        self.note = self.note or None
        targets = (self.provider_connection_id, self.product_id, self.server_name)
        if sum(value is not None for value in targets) > 1:
            raise ValueError("One link at most: panel, product or server")
        if self.kind == "one_time" and (self.ends_on or self.includes_traffic):
            raise ValueError("A one-time expense has no end date or traffic coverage")
        if self.includes_traffic and self.server_name:
            raise ValueError("Traffic coverage needs the whole business, a panel or a product")
        if self.starts_on and self.ends_on and self.ends_on < self.starts_on:
            raise ValueError("The end date is before the start date")
        return self


class ExpenseView(BaseModel):
    id: UUID
    title: str
    kind: str
    amount_rial: int | None
    starts_on: date
    ends_on: date | None
    provider_connection_id: UUID | None
    product_id: UUID | None
    server_name: str | None
    target_name: str | None
    includes_traffic: bool
    note: str | None


class Choice(BaseModel):
    id: UUID
    name: str


class ExpenseList(BaseModel):
    items: list[ExpenseView]
    panels: list[Choice]
    products: list[Choice]
    today: date
    can_manage: bool


def _can_manage(session: Session, admin_id: UUID) -> bool:
    return all(
        permission_scope(session, admin_id, code) is Scope.GLOBAL
        for code in (PermissionCode.BUSINESS_DASHBOARD_READ, PermissionCode.PRICING_MANAGE)
    )


def _manager(session: Session, actor: AuthenticatedAdmin) -> UUID:
    admin_id = current_admin_id(session, actor)
    if not _can_manage(session, admin_id):
        raise HTTPException(403, "Admin permission required")
    return admin_id


@router.get("/business/expenses", response_model=ExpenseList)
def list_expenses(session: Database, actor: CurrentAdmin) -> ExpenseList:
    require_admin_permission(session, actor, PermissionCode.BUSINESS_DASHBOARD_READ)
    panels = {row.id: row.name for row in session.scalars(select(ProviderConnection))}
    products = {row.id: row.name for row in session.scalars(select(Product))}
    rows = session.scalars(
        select(BusinessExpense).order_by(
            BusinessExpense.starts_on.desc(), BusinessExpense.created_at.desc()
        )
    )
    return ExpenseList(
        items=[
            ExpenseView(
                id=row.id,
                title=row.title,
                kind=row.kind,
                amount_rial=row.amount_rial,
                starts_on=row.starts_on,
                ends_on=row.ends_on,
                provider_connection_id=row.provider_connection_id,
                product_id=row.product_id,
                server_name=row.server_name,
                target_name=(
                    panels.get(row.provider_connection_id) if row.provider_connection_id else None
                )
                or (products.get(row.product_id) if row.product_id else None)
                or row.server_name,
                includes_traffic=row.includes_traffic,
                note=row.note,
            )
            for row in rows
        ],
        panels=[Choice(id=key, name=name) for key, name in panels.items()],
        products=[Choice(id=key, name=name) for key, name in products.items()],
        today=reports.local_date(reports.now_at(session)),
        can_manage=_can_manage(session, current_admin_id(session, actor)),
    )


TERMS = ("amount_rial", "provider_connection_id", "product_id", "server_name", "includes_traffic")


def _apply(row: BusinessExpense, data: ExpenseInput, starts_on: date) -> None:
    for name in (*TERMS, "title", "kind", "ends_on", "note"):
        setattr(row, name, getattr(data, name))
    row.starts_on = starts_on


def _check_links(session: Session, data: ExpenseInput) -> None:
    if data.provider_connection_id and not session.get(
        ProviderConnection, data.provider_connection_id
    ):
        raise HTTPException(422, "invalid")
    if data.product_id and not session.get(Product, data.product_id):
        raise HTTPException(422, "invalid")


def _saved(session: Session, admin_id: UUID, expense_id: UUID) -> Outcome:
    record_admin_action(
        session,
        actor_admin_id=admin_id,
        action=AuditAction.EXPENSE_SAVED,
        target_type=AuditTarget.EXPENSE,
        target_id=expense_id,
    )
    return Outcome("business.expense", expense_id)


@router.post("/business/expenses", response_model=Reference)
def create_expense(
    data: ExpenseInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    admin_id = _manager(session, actor)
    _check_links(session, data)
    if data.effective_from is not None:
        raise HTTPException(422, "invalid")

    def effect() -> Outcome:
        starts_on = data.starts_on or reports.local_date(reports.now_at(session))
        if data.ends_on and data.ends_on < starts_on:
            raise HTTPException(422, "invalid")
        row = BusinessExpense(created_by_admin_id=admin_id)
        _apply(row, data, starts_on)
        session.add(row)
        session.flush()
        return _saved(session, admin_id, row.id)

    outcome = execute_once(
        session,
        scope=f"business.expense.create.{admin_id}",
        key=key,
        request=data.model_dump(mode="json"),
        effect=effect,
    )
    return Reference(id=outcome.result_id)


@router.post("/business/expenses/{expense_id}", response_model=Reference)
def update_expense(
    expense_id: UUID, data: ExpenseInput, key: Key, session: Database, actor: CurrentAdmin
) -> Reference:
    """Title, note and end date change in place. A monthly expense whose terms change from a day
    after its start is ended the day before and continued by a new row, so the days already
    reported keep their figures; anything else is a correction in place."""
    admin_id = _manager(session, actor)
    _check_links(session, data)

    def effect() -> Outcome:
        row = session.get(BusinessExpense, expense_id, with_for_update=True)
        if row is None:
            raise LookupError("Expense not found")
        starts_on = data.starts_on or row.starts_on
        changed = any(getattr(row, name) != getattr(data, name) for name in TERMS)
        since = data.effective_from
        split = (
            since is not None
            and changed
            and row.kind == data.kind == "monthly"
            and row.starts_on < since
            and (row.ends_on is None or since <= row.ends_on)
        )
        if split:
            assert since is not None
            if data.ends_on and data.ends_on < since:
                raise HTTPException(422, "invalid")
            row.ends_on = since - timedelta(days=1)
            row.updated_at = reports.now_at(session)
            row = BusinessExpense(created_by_admin_id=admin_id)
            _apply(row, data, since)
            session.add(row)
        else:
            if data.ends_on and data.ends_on < starts_on:
                raise HTTPException(422, "invalid")
            _apply(row, data, starts_on)
            row.updated_at = reports.now_at(session)
        session.flush()
        return _saved(session, admin_id, row.id)

    outcome = execute_once(
        session,
        scope=f"business.expense.update.{admin_id}",
        key=key,
        request={"id": str(expense_id), **data.model_dump(mode="json")},
        effect=effect,
    )
    return Reference(id=outcome.result_id)


@router.post("/business/expenses/{expense_id}/remove", status_code=204)
def remove_expense(expense_id: UUID, session: Database, actor: CurrentAdmin) -> None:
    """Permanent removal of a mistaken entry (one confirmation in the Admin); audited."""
    admin_id = _manager(session, actor)
    row = session.get(BusinessExpense, expense_id, with_for_update=True)
    if row is None:
        raise LookupError("Expense not found")
    session.delete(row)
    record_admin_action(
        session,
        actor_admin_id=admin_id,
        action=AuditAction.EXPENSE_DELETED,
        target_type=AuditTarget.EXPENSE,
        target_id=expense_id,
    )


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
