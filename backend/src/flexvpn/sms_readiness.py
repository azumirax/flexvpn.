"""SMS verification readiness from configuration only (Issues #40, #42).

Phone telemetry (Ping status, battery, heartbeat age) never enters these answers: an
authenticated bank SMS from an enabled device proves its own transport, and connectivity is
reported separately by ``sms_connectivity``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from flexvpn.models import (
    Bank,
    BankDestination,
    BankParser,
    SmsDestinationMapping,
    SmsDevice,
    SmsSender,
)
from flexvpn.sms_config import SmsPolicyInput, policy


def effective_mode(
    settings: SmsPolicyInput,
    *,
    mapping_enabled: bool,
    device_enabled: bool,
    parser: BankParser | None,
) -> str:
    """What a production credit through this mapping would get: AUTO, MANUAL, SHADOW or OFF."""
    if not mapping_enabled or not device_enabled or parser is None or parser.mode == "OFF":
        return "OFF"
    if parser.mode != "AUTO":
        return "SHADOW"
    if parser.suspended or settings.verification_mode != "SMS_ASSISTED":
        return "MANUAL"
    return "AUTO"


# Reasons about the SMS route itself. Card and bank states only gate new quotes: an existing
# attempt on an archived card still settles from its mapped SMS.
ROUTE_REASONS = frozenset(
    {
        "NO_MAPPING",
        "DEVICE_DISABLED",
        "MAPPING_CONFLICT",
        "PARSER_MISSING",
        "PARSER_SHADOW",
        "PARSER_SUSPENDED",
        "NO_SENDER",
    }
)


@dataclass
class Readiness:
    """Whether new checkouts on a card can be verified by bank SMS; ``reasons`` when not."""

    destination_id: UUID
    ready: bool
    reasons: list[str] = field(default_factory=list)
    mapping_ids: list[UUID] = field(default_factory=list)

    @property
    def route_ready(self) -> bool:
        return not ROUTE_REASONS.intersection(self.reasons)


def destination_readiness(
    session: Session, destination_ids: Iterable[UUID] | None = None
) -> dict[UUID, Readiness]:
    """Configuration readiness of card destinations for SMS-verified new payments.

    Ready means: an active payment-eligible card of an active bank, at least one enabled mapping
    on an enabled device, an enabled production sender and a live AUTO parser for its bank, and no
    enabled mapping elsewhere receiving the same account on the same device and SIM (that makes
    every such credit ambiguous). Bounded: a few indexed queries per call, no telemetry.
    """
    query = select(BankDestination, Bank).join(Bank, Bank.id == BankDestination.bank_id)
    if destination_ids is not None:
        ids = list(destination_ids)
        if not ids:
            return {}
        query = query.where(BankDestination.id.in_(ids))
    rows = session.execute(query).all()
    if not rows:
        return {}
    bank_ids = {bank.id for _, bank in rows}
    parsers = {
        p.bank_id: p
        for p in session.scalars(select(BankParser).where(BankParser.bank_id.in_(bank_ids)))
    }
    senders = set(
        session.scalars(
            select(SmsSender.bank_id).where(
                SmsSender.bank_id.in_(bank_ids), SmsSender.enabled, ~SmsSender.is_test
            )
        )
    )
    enabled = list(
        session.execute(
            select(SmsDestinationMapping, SmsDevice.enabled)
            .join(SmsDevice, SmsDevice.id == SmsDestinationMapping.device_id)
            .where(SmsDestinationMapping.enabled)
        ).tuples()
    )
    slots: dict[tuple[UUID, int, str], set[UUID]] = {}
    for mapping, _ in enabled:
        key = (mapping.device_id, mapping.sim_number, mapping.account_hash)
        slots.setdefault(key, set()).add(mapping.destination_id)
    result: dict[UUID, Readiness] = {}
    for destination, bank in rows:
        reasons: list[str] = []
        if destination.kind != "card":
            reasons.append("NOT_CARD")
        if not destination.is_active:
            reasons.append("CARD_ARCHIVED")
        elif not destination.payment_eligible:
            reasons.append("NOT_ELIGIBLE")
        if not bank.is_active:
            reasons.append("BANK_INACTIVE")
        own = [(m, on) for m, on in enabled if m.destination_id == destination.id]
        if not own:
            reasons.append("NO_MAPPING")
        elif not any(on for _, on in own):
            reasons.append("DEVICE_DISABLED")
        elif all(
            len(slots[(m.device_id, m.sim_number, m.account_hash)]) > 1 for m, on in own if on
        ):
            reasons.append("MAPPING_CONFLICT")
        parser = parsers.get(bank.id)
        if parser is None or parser.mode == "OFF":
            reasons.append("PARSER_MISSING")
        elif parser.mode != "AUTO":
            reasons.append("PARSER_SHADOW")
        elif parser.suspended:
            reasons.append("PARSER_SUSPENDED")
        if bank.id not in senders:
            reasons.append("NO_SENDER")
        result[destination.id] = Readiness(
            destination.id, not reasons, reasons, [m.id for m, _ in own]
        )
    return result


def needs_manual_review(session: Session, destination_id: UUID) -> bool:
    """True when a payment to this card cannot be approved from bank SMS right now (#42):
    MANUAL verification mode, or no complete SMS route for the card. Configuration only."""
    if policy(session).verification_mode != "SMS_ASSISTED":
        return True
    readiness = destination_readiness(session, [destination_id]).get(destination_id)
    return readiness is None or not readiness.route_ready
