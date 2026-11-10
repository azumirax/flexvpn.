"""Issue #93: owner-run report and controlled cleanup of stored text that spells the internal
project name.

Nothing visible depends on this tool: the bot, notifications, the payment page and the Admin
already show the brand (or a neutral name) instead (`brand_guard`, the bot's Telegram guard,
display normalization). It exists so the owner can also fix the *stored* data, deliberately:

    python -m flexvpn.brand_cleanup report
        Read-only. Lists where stored, visible text still names the project: the latest
        version of every Admin setting (texts, templates, support, channels, guides, ...),
        plans, categories, current TestOffer versions and live service labels. Only kinds,
        record IDs and field paths are printed: never customer data, never the stored text.

    python -m flexvpn.brand_cleanup labels
    python -m flexvpn.brand_cleanup labels --apply --expect N
        Service labels are display-only rows. The first form is a dry run. The second renames
        exactly the N labels the dry run listed («تست FlexVPN» → «تست», per-customer suffix
        when needed) in one transaction, and refuses if the count changed. Take a backup first
        (Admin → Backups); old labels are not kept elsewhere.

Admin-managed settings, plans and TestOffers are fixed in the Admin (the Brand page replaces
the name in bot texts and notification templates; plans and offers are renamed in their
editors, which keeps versions and audit). Orders, payments, ledger entries, provider accounts
and usernames, subscriptions, audit logs, SMS, receipts, tickets and messages already sent are
never read for rewriting and never changed.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, create_engine, func, select
from sqlalchemy.orm import Session

from flexvpn import brand_guard
from flexvpn.models import (
    CustomerConfiguration,
    Product,
    ProductCategory,
    ServicePresentation,
    TestOfferVersion,
)
from flexvpn.service_labels import GENERIC_LABEL, _available_label
from flexvpn.sms_config import pipeline_lock


@dataclass(frozen=True)
class Finding:
    kind: str
    record_id: str
    field: str
    fix: str


@dataclass(frozen=True)
class LabelChange:
    subscription_id: UUID
    user_id: UUID
    label: str
    normalized: str


def _strings(value: Any, path: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield path or "$", value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _strings(item, f"{path}[{index}]")


def _named(text: str | None) -> bool:
    return brand_guard.contains_internal(text, strict=True)


def report(session: Session) -> list[Finding]:
    found: list[Finding] = []
    latest = (
        select(CustomerConfiguration.kind, func.max(CustomerConfiguration.created_at))
        .group_by(CustomerConfiguration.kind)
        .subquery()
    )
    rows = session.scalars(
        select(CustomerConfiguration).join(
            latest,
            (latest.c.kind == CustomerConfiguration.kind)
            & (latest.c.max == CustomerConfiguration.created_at),
        )
    )
    for row in rows:
        for path, text in _strings(row.settings):
            if _named(text):
                fix = (
                    "Admin: Brand page (replace with {{brand}})"
                    if row.kind in ("content", "notifications")
                    else "Admin: save a new commercial brand"
                    if row.kind == "brand"
                    else f"Admin: edit the '{row.kind}' settings"
                )
                found.append(Finding(f"setting:{row.kind}", str(row.id), path, fix))
    for product in session.scalars(select(Product)):
        if _named(product.name):
            found.append(Finding("plan", str(product.id), "name", "Admin: rename the plan"))
    for category in session.scalars(select(ProductCategory)):
        for field in ("name", "description"):
            if _named(getattr(category, field)):
                found.append(
                    Finding("category", str(category.id), field, "Admin: edit the category")
                )
    newest = (
        select(TestOfferVersion.offer_id, func.max(TestOfferVersion.created_at))
        .group_by(TestOfferVersion.offer_id)
        .subquery()
    )
    for version in session.scalars(
        select(TestOfferVersion).join(
            newest,
            (newest.c.offer_id == TestOfferVersion.offer_id)
            & (newest.c.max == TestOfferVersion.created_at),
        )
    ):
        for field in ("display_name", "description"):
            if _named(getattr(version, field)):
                found.append(
                    Finding(
                        "test_offer",
                        str(version.offer_id),
                        field,
                        "Admin: edit the TestOffer (saves a new version)",
                    )
                )
    for change in label_plan(session):
        found.append(
            Finding(
                "service_label",
                str(change.subscription_id),
                "label",
                "python -m flexvpn.brand_cleanup labels",
            )
        )
    return found


def _rename(session: Session) -> list[LabelChange]:
    """Rename live labels that spell the internal name, one by one, so per-customer uniqueness
    (`uq_service_label_customer_live`) also holds between two renamed labels."""
    rows = session.scalars(
        select(ServicePresentation)
        .where(ServicePresentation.released_at.is_(None))
        .order_by(ServicePresentation.user_id, ServicePresentation.subscription_id)
        .with_for_update()
    ).all()
    changes: list[LabelChange] = []
    for row in rows:
        if not brand_guard.contains_internal(row.label):
            continue
        wanted = brand_guard.clean_name(row.label, None) or GENERIC_LABEL
        label, normalized, _ = _available_label(
            session, row.user_id, wanted, subscription_id=row.subscription_id
        )
        row.label, row.normalized_label = label, normalized
        session.flush()
        changes.append(LabelChange(row.subscription_id, row.user_id, label, normalized))
    return changes


def label_plan(session: Session) -> list[LabelChange]:
    """Dry run: exactly the renames `apply_labels` would make, computed and rolled back."""
    nested = session.begin_nested()
    try:
        return _rename(session)
    finally:
        nested.rollback()


def apply_labels(session: Session, *, expect: int) -> list[LabelChange]:
    """Rename exactly `expect` labels (the dry run's count) or, by raising, nothing at all."""
    pipeline_lock(session)
    changes = _rename(session)
    if len(changes) != expect:
        raise ValueError(
            f"{len(changes)} labels need a change, not {expect}; "
            "run the dry run again and review it."
        )
    return changes


def main(argv: list[str] | None = None, engine: Engine | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m flexvpn.brand_cleanup",
        description="Report and clean stored text that names the internal project (Issue #93).",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("report", help="read-only report (IDs and fields only)")
    labels = commands.add_parser("labels", help="dry run, or rename live service labels")
    labels.add_argument("--apply", action="store_true", help="write the changes")
    labels.add_argument("--expect", type=int, help="the count the dry run printed")
    args = parser.parse_args(argv)
    if engine is None:
        from flexvpn.settings import Settings

        engine = create_engine(Settings().database_url.get_secret_value())
    out = sys.stdout
    if args.command == "report":
        with Session(engine) as session:
            findings = report(session)
        for item in findings:
            out.write(f"{item.kind}\t{item.record_id}\t{item.field}\t{item.fix}\n")
        out.write(f"{len(findings)} stored fields name the internal project.\n")
        return 0
    if not args.apply:
        with Session(engine) as session:
            plan = label_plan(session)
        for change in plan:
            out.write(f"would rename\t{change.subscription_id}\t-> {change.label}\n")
        out.write(
            f"{len(plan)} service labels need a change. Apply with: "
            f"python -m flexvpn.brand_cleanup labels --apply --expect {len(plan)}\n"
        )
        return 0
    if args.expect is None:
        parser.error("--apply needs --expect N (the count of the dry run)")
    try:
        with Session(engine) as session, session.begin():
            plan = apply_labels(session, expect=args.expect)
    except ValueError as error:
        out.write(f"Nothing changed: {error}\n")
        return 2
    for change in plan:
        out.write(f"renamed\t{change.subscription_id}\t-> {change.label}\n")
    out.write(f"{len(plan)} service labels renamed.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
