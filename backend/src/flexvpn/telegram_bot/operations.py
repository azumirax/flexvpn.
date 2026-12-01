"""Phase 4-B bot facade: support, broadcasts, service lifecycle and late payment.

Each method opens its own short transaction around an authoritative domain service and
returns detached presentation values. Network work (provider reads, Telegram file I/O)
happens in the routers or async domain functions, never inside these transactions.
"""

import asyncio
import io
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from flexvpn import service_import, service_lifecycle, support
from flexvpn.access import PermissionCode, require_telegram_admin
from flexvpn.identity import VerifiedCustomerPrincipal, require_customer
from flexvpn.models import (
    AutoRenewAttempt,
    PaymentAttempt,
    PaymentPolicyVersion,
    PaymentReceipt,
    PaymentReview,
    ServiceOrder,
    StoredFile,
    Subscription,
)
from flexvpn.storage import FileService

PANEL_PERMISSIONS = (
    PermissionCode.SUPPORT_TICKETS_READ,
    PermissionCode.BROADCASTS_MANAGE,
    PermissionCode.BOT_APPEARANCE_MANAGE,
)


@dataclass(frozen=True)
class FilePayload:
    content: bytes
    content_type: str
    filename: str


@dataclass(frozen=True)
class LateState:
    available: bool
    claimed: bool


class OperationsMixin:
    engine: Engine
    _files: FileService | None = None

    @property
    def files(self) -> FileService:
        if self._files is None:
            from flexvpn.settings import Settings
            from flexvpn.storage import LocalPrivateStorage

            self._files = FileService(
                self.engine, LocalPrivateStorage(Settings().private_storage_root)
            )
        return self._files

    def _read_file(self, record: StoredFile) -> FilePayload:
        with self.files.open(record.id) as stream:
            content = stream.read()
        return FilePayload(content, record.content_type, record.original_filename or "file")

    # Admin panel visibility only; each action rechecks its own permission.
    def store_attachment(self, content: bytes, name: str | None) -> UUID:
        return support.store_attachment(self.files, content, name)

    def create_ticket(
        self,
        actor: VerifiedCustomerPrincipal,
        category: str,
        body: str | None,
        attachment_id: UUID | None,
        source_key: str,
        payment_attempt_id: UUID | None = None,
    ) -> support.TicketView:
        with Session(self.engine) as session, session.begin():
            ticket = support.create_ticket(
                session,
                actor,
                category=category,
                body=body,
                attachment_id=attachment_id,
                source_key=source_key,
                payment_attempt_id=payment_attempt_id,
            )
            return support.customer_ticket(session, actor, ticket.id)

    def reply_ticket(
        self,
        actor: VerifiedCustomerPrincipal,
        ticket_id: UUID,
        body: str | None,
        attachment_id: UUID | None,
        source_key: str,
    ) -> support.TicketView:
        with Session(self.engine) as session, session.begin():
            support.add_customer_message(
                session,
                actor,
                ticket_id,
                body=body,
                attachment_id=attachment_id,
                source_key=source_key,
            )
            return support.customer_ticket(session, actor, ticket_id)

    def tickets(self, actor: VerifiedCustomerPrincipal) -> list[support.TicketSummary]:
        with Session(self.engine) as session:
            return support.customer_tickets(session, actor)

    def ticket(self, actor: VerifiedCustomerPrincipal, ticket_id: UUID) -> support.TicketView:
        with Session(self.engine) as session:
            return support.customer_ticket(session, actor, ticket_id)

    def close_ticket(self, actor: VerifiedCustomerPrincipal, ticket_id: UUID) -> None:
        with Session(self.engine) as session, session.begin():
            support.close_by_customer(session, actor, ticket_id)

    def reopen_ticket(self, actor: VerifiedCustomerPrincipal, ticket_id: UUID) -> None:
        with Session(self.engine) as session, session.begin():
            support.reopen_by_customer(session, actor, ticket_id)

    def customer_attachment(
        self, actor: VerifiedCustomerPrincipal, message_id: UUID
    ) -> FilePayload:
        with Session(self.engine) as session:
            record = support.customer_attachment(session, actor, message_id)
            session.expunge(record)
        return self._read_file(record)

    # Support: admin side.
    def review_receipt(self, actor: VerifiedCustomerPrincipal, review_id: UUID) -> FilePayload:
        """Payment evidence for an authorized reviewer; reading never changes settlement."""
        with Session(self.engine) as session:
            require_telegram_admin(session, actor, PermissionCode.PAYMENT_REVIEW_READ)
            review = session.get(PaymentReview, review_id)
            receipt = (
                session.scalar(
                    select(PaymentReceipt)
                    .where(PaymentReceipt.attempt_id == review.attempt_id)
                    .order_by(PaymentReceipt.created_at.desc())
                    .limit(1)
                )
                if review
                else None
            )
            record = session.get(StoredFile, receipt.file_id) if receipt else None
            if record is None or record.status != "stored":
                raise LookupError("Receipt not found")
            session.expunge(record)
        payload = self._read_file(record)
        extension = {"image/png": "png", "image/jpeg": "jpg", "application/pdf": "pdf"}.get(
            payload.content_type, "bin"
        )
        return FilePayload(payload.content, payload.content_type, f"receipt.{extension}")

    # Broadcasts.
    def auto_recovery_request(
        self, actor: VerifiedCustomerPrincipal, sub_id: UUID
    ) -> tuple[UUID, UUID] | None:
        with Session(self.engine) as session:
            user_id = require_customer(session, actor)
            sub = session.get(Subscription, sub_id)
            if sub is None or sub.user_id != user_id or sub.confirmed_term_id is None:
                return None
            attempt = session.scalar(
                select(AutoRenewAttempt).where(
                    AutoRenewAttempt.subscription_id == sub.id,
                    AutoRenewAttempt.cycle_id == sub.confirmed_term_id,
                    AutoRenewAttempt.state == "confirmation",
                )
            )
            return (attempt.cycle_id, attempt.id) if attempt else None

    async def confirm_auto_recovery(
        self, actor: VerifiedCustomerPrincipal, sub_id: UUID, accept: bool
    ) -> None:
        from flexvpn import auto_renew
        from flexvpn.provisioning import runtime_adapter

        reference = await asyncio.to_thread(self.auto_recovery_request, actor, sub_id)
        if reference is None:
            raise ValueError("No recovery request is waiting")
        cycle_id, request_id = reference
        await auto_renew.confirm_recovery_ready(
            self.engine,
            actor,
            sub_id,
            cycle_id=cycle_id,
            request_id=request_id,
            accept=accept,
            key=f"telegram-recovery:{request_id}:{int(accept)}",
            factory=runtime_adapter,
        )

    # Service lifecycle.
    async def access_link(
        self, actor: VerifiedCustomerPrincipal, sub_id: UUID
    ) -> service_lifecycle.ServiceLinks:
        return await service_lifecycle.access_link(self.engine, actor, sub_id)

    async def add_previous_service(
        self, actor: VerifiedCustomerPrincipal, text: str
    ) -> service_import.Added:
        """Issue #110: register a service bought outside the bot from its link or config."""
        return await service_import.add_service(self.engine, actor, text)

    def timeline(self, actor: VerifiedCustomerPrincipal, sub_id: UUID) -> list[tuple[str, object]]:
        with Session(self.engine) as session:
            return list(service_lifecycle.timeline(session, actor, sub_id))

    def deletion_preview(
        self, actor: VerifiedCustomerPrincipal, sub_id: UUID
    ) -> service_lifecycle.DeletionPreview:
        with Session(self.engine) as session:
            return service_lifecycle.deletion_preview(session, actor, sub_id)

    def request_link_rotation(
        self, actor: VerifiedCustomerPrincipal, sub_id: UUID, key: str
    ) -> UUID:
        from flexvpn.link_rotation import request_rotation

        with Session(self.engine) as session, session.begin():
            return request_rotation(session, actor, sub_id, key=key)

    def link_rotation_status(self, actor: VerifiedCustomerPrincipal, sub_id: UUID) -> str | None:
        from flexvpn.link_rotation import latest

        with Session(self.engine) as session:
            return latest(session, actor, sub_id)

    def delete_service(self, actor: VerifiedCustomerPrincipal, sub_id: UUID) -> None:
        with Session(self.engine) as session, session.begin():
            service_lifecycle.request_deletion(session, actor, sub_id)

    # Late payment: separate manual-review path after the normal window expires.
    def _late_attempt(
        self, session: Session, actor: VerifiedCustomerPrincipal, order_id: UUID
    ) -> PaymentAttempt | None:
        user_id = require_customer(session, actor)
        order = session.get(ServiceOrder, order_id)
        if (
            order is None
            or order.purchaser_user_id != user_id
            or order.status not in ("pending", "reserved")
        ):
            return None
        attempt = session.scalar(
            select(PaymentAttempt)
            .where(PaymentAttempt.order_id == order_id)
            .order_by(PaymentAttempt.created_at.desc())
            .limit(1)
        )
        if (
            attempt is None
            or attempt.status not in ("expired", "awaiting_evidence")
            # A timely receipt is already under review; late payment is not its path.
            or attempt.evidence_submitted_at is not None
        ):
            return None
        at = session.scalar(select(func.clock_timestamp()))
        policy = session.get(PaymentPolicyVersion, attempt.policy_version_id)
        assert at is not None and policy is not None
        if not (
            attempt.deadline
            <= at
            < attempt.deadline + timedelta(seconds=policy.late_window_seconds)
        ):
            return None
        if session.scalar(
            select(PaymentReview.decision).where(PaymentReview.attempt_id == attempt.id)
        ):
            return None
        return attempt

    def late_state(self, actor: VerifiedCustomerPrincipal, order_id: UUID) -> LateState:
        from flexvpn.models import LatePaymentClaim

        with Session(self.engine) as session:
            attempt = self._late_attempt(session, actor, order_id)
            if attempt is None:
                return LateState(False, False)
            claimed = session.scalar(
                select(LatePaymentClaim.id).where(LatePaymentClaim.attempt_id == attempt.id)
            )
            return LateState(True, claimed is not None)

    def create_late_claim(self, actor: VerifiedCustomerPrincipal, order_id: UUID) -> None:
        from flexvpn.payments import create_late_claim

        with Session(self.engine) as session, session.begin():
            attempt = self._late_attempt(session, actor, order_id)
            if attempt is None:
                raise LookupError("Late payment unavailable")
            create_late_claim(
                session, actor, attempt.public_token, key=f"telegram-late:{attempt.id}"
            )

    def submit_late_receipt(
        self,
        actor: VerifiedCustomerPrincipal,
        order_id: UUID,
        content: bytes,
        content_type: str,
        key: str,
    ) -> None:
        from flexvpn.payments import submit_receipt

        with Session(self.engine) as session:
            attempt = self._late_attempt(session, actor, order_id)
            if attempt is None:
                raise LookupError("Late payment unavailable")
            token = attempt.public_token
        submit_receipt(
            self.engine,
            self.files,
            actor,
            token,
            key=key,
            source=io.BytesIO(content),
            content_type=content_type,
            submission_type="late",
        )
