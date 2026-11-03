"""Delete or archive (Issue #78, spec §6.4): the only code shared by the removable entities.

Each domain module decides its own outcome with an explicit, short dependency check
(``*_removal_plan``). A row without protected history is deleted; any other is archived: hidden
from lists and pickers with its history intact. Database constraints are the final guard: a
physical delete runs in a SAVEPOINT, and an unexpected foreign key or trigger refusal is
reported as ``removal_dependency``, never a raw error.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import ColumnElement, event, func, select
from sqlalchemy.exc import IntegrityError, InternalError
from sqlalchemy.orm import Session

from flexvpn.admin_directory import ManagementError, Stale

Outcome = Literal["delete", "archive"]
OUTCOMES: tuple[Outcome, ...] = ("delete", "archive")


@dataclass(frozen=True)
class RemovalPlan:
    """What removing a row would do now: the outcome, why, and what else changes."""

    outcome: Outcome
    counts: dict[str, int] = field(default_factory=dict)
    effects: tuple[str, ...] = ()
    blocker: str | None = None

    def view(self) -> dict[str, object]:
        return {
            "outcome": self.outcome,
            "counts": dict(self.counts),
            "effects": list(self.effects),
            "blocker": self.blocker,
        }


def history_free(counts: dict[str, int], *names: str) -> bool:
    return all(counts.get(name, 0) == 0 for name in names)


def count(session: Session, model: type[Any], *conditions: ColumnElement[bool]) -> int:
    return session.scalar(select(func.count()).select_from(model).where(*conditions)) or 0


def check_expected(plan: RemovalPlan, expected: str) -> None:
    """Refuse a blocked removal, and any outcome other than the one the admin was shown."""
    if expected not in OUTCOMES:
        raise ValueError("Unknown removal outcome")
    if plan.blocker is not None:
        raise ManagementError(plan.blocker)
    if plan.outcome != expected:
        raise Stale()


def reason_text(reason: str) -> str:
    reason = reason.strip()
    if not 1 <= len(reason) <= 1000:
        raise ValueError("Reason is required")
    return reason


def guarded_delete(session: Session, delete: Callable[[], None]) -> None:
    """Run a physical delete in a SAVEPOINT; a database refusal leaves everything unchanged."""
    try:
        with session.begin_nested():
            delete()
            session.flush()
    except (IntegrityError, InternalError):
        raise ManagementError("removal_dependency") from None


def after_commit(session: Session, action: Callable[[], None]) -> None:
    """Best-effort cleanup once the removal is committed; cancelled by a rollback.

    ``action`` must re-check in its own transaction that what it cleans up is still unused: a
    SAVEPOINT that is rolled back while the outer transaction commits does not cancel it.
    """
    pending = [True]

    def run(_: Session) -> None:
        if not pending[0]:
            return
        pending[0] = False
        try:
            action()
        except Exception:  # noqa: BLE001 - cleanup never fails a committed removal
            import logging

            logging.getLogger(__name__).warning("Post-removal cleanup failed")

    def cancel(_: Session) -> None:
        pending[0] = False

    event.listen(session, "after_commit", run)
    event.listen(session, "after_rollback", cancel)
