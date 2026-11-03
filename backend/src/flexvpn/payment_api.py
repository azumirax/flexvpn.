"""SMS ingress and minimal protected review/health transport; no customer login issuer."""

import asyncio
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import undefer

from flexvpn.access import PermissionCode, PermissionDenied
from flexvpn.admin_auth import AdminDatabase, CurrentAdmin
from flexvpn.models import BankDestination, BankParser, SmsDestinationMapping, SmsDevice
from flexvpn.payment_review import DecisionInput, ReviewView, decide_review, read_review
from flexvpn.sms_config import authorize, now, policy
from flexvpn.sms_gateway import MAX_BODY_BYTES, GatewayRejected, ingest
from flexvpn.storage import FileService, LocalPrivateStorage

router = APIRouter()


@router.post("/webhooks/sms/{device_id}", status_code=202)
async def sms_webhook(device_id: UUID, request: Request) -> dict[str, str]:
    if request.url.scheme != "https":
        raise HTTPException(400, "HTTPS required")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_BODY_BYTES:
            raise HTTPException(413, "Webhook too large")
    files = FileService(
        request.app.state.database_engine,
        LocalPrivateStorage(request.app.state.settings.private_storage_root),
    )
    try:
        event_id = await asyncio.to_thread(
            ingest,
            request.app.state.database_engine,
            files,
            device_id,
            bytes(raw),
            timestamp=request.headers.get("x-timestamp"),
            signature=request.headers.get("x-signature"),
            https=True,
        )
    except GatewayRejected:
        raise HTTPException(401, "Webhook rejected") from None
    return {"event_id": str(event_id)}


@router.get("/admin/payments/reviews/{review_id}")
def review_detail(review_id: UUID, session: AdminDatabase, actor: CurrentAdmin) -> ReviewView:
    try:
        return read_review(session, actor, review_id)
    except PermissionDenied:
        raise HTTPException(403, "Review permission required") from None
    except LookupError:
        raise HTTPException(404, "Review not found") from None


@router.post("/admin/payments/reviews/{review_id}/decision")
def review_decision(
    review_id: UUID,
    data: DecisionInput,
    request: Request,
    session: AdminDatabase,
    actor: CurrentAdmin,
) -> dict[str, str]:
    key = request.headers.get("idempotency-key")
    if not key or len(key) > 200:
        raise HTTPException(400, "Idempotency-Key required")
    try:
        identity = decide_review(session, actor, review_id, data, key=key)
        return {"review_id": str(identity)}
    except PermissionDenied:
        raise HTTPException(403, "Financial permission required") from None
    except LookupError:
        raise HTTPException(404, "Review not found") from None
    except ValueError as error:
        # Machine codes only (already_decided, receipt_already_used, plan_sold_out, ...);
        # never another customer's or payment's details.
        from flexvpn.idempotency import IdempotencyConflict, OperationInProgress

        code = getattr(error, "code", None)
        detail = (
            code
            if isinstance(code, str)
            else "idempotency_conflict"
            if isinstance(error, IdempotencyConflict)
            else "in_progress"
            if isinstance(error, OperationInProgress)
            else "decision_unavailable"
        )
        raise HTTPException(409, detail) from None


@router.get("/admin/payments/devices")
def devices(
    session: AdminDatabase, actor: CurrentAdmin, include_archived: bool = False
) -> list[dict[str, object]]:
    """A server snapshot at ``observed_at``: refreshing re-reads it, it never pings a phone."""
    from flexvpn.models import SmsConnectivityIncident, SmsDevicePing
    from flexvpn.payment_matching import device_health
    from flexvpn.sms_connectivity import STABLE, connectivity
    from flexvpn.sms_readiness import effective_mode

    try:
        authorize(session, actor, PermissionCode.SMS_READ)
    except PermissionDenied:
        raise HTTPException(403, "SMS read permission required") from None
    settings, current = policy(session), now(session)
    result: list[dict[str, object]] = []
    # Issue #78: an archived phone appears only through the archive filter.
    query = select(SmsDevice).options(undefer(SmsDevice.archived_at)).order_by(SmsDevice.id)
    if not include_archived:
        query = query.where(SmsDevice.archived_at.is_(None))
    for device in session.scalars(query):
        mappings = []
        for mapping, parser in session.execute(
            select(SmsDestinationMapping, BankParser)
            .join(BankDestination, BankDestination.id == SmsDestinationMapping.destination_id)
            .join(BankParser, BankParser.bank_id == BankDestination.bank_id)
            .where(SmsDestinationMapping.device_id == device.id, SmsDestinationMapping.enabled)
        ):
            # Configuration only; connectivity is reported separately (Issues #40, #44).
            effective = effective_mode(
                settings, mapping_enabled=True, device_enabled=device.enabled, parser=parser
            )
            mappings.append(
                {
                    "destination_id": str(mapping.destination_id),
                    "sim_number": mapping.sim_number,
                    "bank_id": str(parser.bank_id),
                    "effective_mode": effective,
                }
            )
        ping = session.get(SmsDevicePing, device.id)
        incident = session.scalar(
            select(SmsConnectivityIncident).where(
                SmsConnectivityIncident.device_id == device.id,
                SmsConnectivityIncident.closed_at.is_(None),
            )
        )
        contact = device.last_authenticated_at
        result.append(
            {
                "id": str(device.id),
                "label": device.label,
                "external_id": device.external_id,
                "enabled": device.enabled,
                "archived_at": device.archived_at,
                "observed_at": current,
                "connectivity": connectivity(device, current, settings),
                "health": device_health(device, current, settings),
                "suspect_after_seconds": settings.heartbeat_stale_seconds,
                "offline_after_seconds": settings.heartbeat_offline_seconds,
                "contact_at": contact,
                "contact_age_seconds": int((current - contact).total_seconds())
                if contact
                else None,
                "last_ping_received_at": ping.last_received_at if ping else None,
                "ping_status": device.ping_status,
                "last_heartbeat": device.last_heartbeat_at,
                "observed_interval_seconds": ping.observed_interval_seconds if ping else None,
                "health_checks": ping.health_checks if ping else None,
                "last_sms": device.last_sms_at,
                "last_app_start": device.last_app_start_at,
                "incident": {
                    "state": incident.state,
                    "opened_at": incident.opened_at,
                    "last_contact_before_at": incident.last_contact_before_at,
                    "last_offline_at": incident.last_offline_at,
                    "last_resumed_at": incident.last_resumed_at,
                    "outage_count": incident.outage_count,
                    "stable_at": incident.healthy_since + STABLE
                    if incident.healthy_since
                    else None,
                }
                if incident
                else None,
                "destinations": mappings,
            }
        )
    return result


@router.get("/admin/payments/sms/{event_id}")
def sms_result(event_id: UUID, session: AdminDatabase, actor: CurrentAdmin) -> dict[str, object]:
    """Protected test/shadow result and production interpretation, without raw content."""
    from flexvpn.models import SmsEvent, SmsProcessing

    try:
        authorize(session, actor, PermissionCode.SMS_READ)
    except PermissionDenied:
        raise HTTPException(403, "SMS read permission required") from None
    event = session.get(SmsEvent, event_id)
    result = session.get(SmsProcessing, event_id)
    if event is None:
        raise HTTPException(404, "Evidence not found")
    return {
        "event_id": str(event.id),
        "is_test": event.is_test,
        "mode": event.mode_at_ingest,
        "sender": event.sender,
        "device_received_at": event.device_received_at,
        "ingested_at": event.received_at,
        "signature_at": event.signature_at,
        "parser": result.interpretation if result else None,
        "destination_id": str(result.destination_id) if result and result.destination_id else None,
        "candidates": result.candidate_ids if result else [],
        "outcome": result.outcome if result else "PENDING",
        "reasons": result.reasons if result else [],
    }


@router.get("/admin/payments/reviews/{review_id}/receipts/{receipt_id}")
def review_receipt(
    review_id: UUID, receipt_id: UUID, request: Request, session: AdminDatabase, actor: CurrentAdmin
) -> object:
    from fastapi import Response

    from flexvpn.models import PaymentReceipt

    view = review_detail(review_id, session, actor)
    if receipt_id not in view.receipt_ids:
        raise HTTPException(404, "Receipt not found in this review")
    receipt = session.get(PaymentReceipt, receipt_id)
    assert receipt is not None
    files = FileService(
        request.app.state.database_engine,
        LocalPrivateStorage(request.app.state.settings.private_storage_root),
    )
    with files.open(receipt.file_id) as stream:
        content = stream.read()
    return Response(
        content,
        media_type=receipt.content_type,
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": "attachment",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/admin/payments/sms/{event_id}/raw")
def sms_raw(
    event_id: UUID, request: Request, session: AdminDatabase, actor: CurrentAdmin
) -> object:
    from fastapi import Response

    from flexvpn.models import SmsEvent

    try:
        authorize(session, actor, PermissionCode.SMS_READ)
    except PermissionDenied:
        raise HTTPException(403, "SMS read permission required") from None
    event = session.get(SmsEvent, event_id)
    if event is None:
        raise HTTPException(404, "Evidence not found")
    files = FileService(
        request.app.state.database_engine,
        LocalPrivateStorage(request.app.state.settings.private_storage_root),
    )
    with files.open(event.raw_file_id) as stream:
        content = stream.read()
    return Response(
        content,
        media_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": "attachment",
            "X-Content-Type-Options": "nosniff",
        },
    )
