"""Payment benchmark v2 (fixture 2026-10-21.1): owner policies of 2026-10-21, Issues #40–#44.

Adds scenarios for authenticated credits under degraded phone telemetry (#40), exact-amount
attribution beside unrelated deposits and the newest-holder rule for a reused amount (#41),
guarded reconciliation of an unmatched credit into a CASH wallet (#41), and SMS-ready card
selection with a last-resort manual card (#42). It reuses the v1 runner of
``payment_benchmark.py`` (fixture 2026-10-20.1), whose scenarios and oracle stay unchanged.

Labels are fixed here before any run and never derived from results:
``AUTO:<order>`` eligible; ``AUTO_POLICY:<order>`` settles under the owner's newest-holder rule
although the ground-truth payer is someone else (reported separately, never as a safe pass);
``REVIEW`` manual; ``REJECT`` no financial effect; ``UNMATCHED`` no candidate, no link to any
invoice and no financial effect. Features absent from the measured source are recorded as
``feature_missing`` rather than skipped.

Run through ``tests/bench_payment_auto_v2.py``; score with ``payment_benchmark_v2_report.py``.
"""

from __future__ import annotations

import hashlib
import heapq
import hmac
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import payment_benchmark
from payment_benchmark import (
    ACCOUNTS,
    KEY,
    POLICIES,
    TEST_SENDER,
    Runner,
    Scenario,
    Transfer,
    luhn_card,
    order,
    pay,
    t,
)
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

FIXTURE_VERSION = "2026-10-21.1"
EXTRA_ACCOUNTS = {2: ACCOUNTS[2], 3: "0000555555555"}
# Distinct small uplifts for the owner's three-invoice example (+10/+15/+20 toman). Added to the
# v1 policy table at import only; no v1 scenario names it.
payment_benchmark.POLICIES.setdefault(
    "ex", {"initial_uplift_toman": 10, "step_toman": 5, "max_uplift_toman": 20}
)
TOMAN = 10


@dataclass
class TransferV2(Transfer):
    absolute_toman: int | None = None  # a deposit of a fixed amount, unrelated to any quote
    bad_signature: bool = False
    disable_device_before_processing: bool = False
    predicted_of: str | None = None  # amount of an order created only after this SMS


@dataclass
class ScenarioV2(Scenario):
    # Phone telemetry before every action: pass, warn, fail, old, none, offline.
    telemetry: str = "pass"
    # Extra cards after the default one: {"priority", "mapped", "active"}.
    card_specs: list[dict[str, Any]] = field(default_factory=list)
    # Default card overrides: {"priority", "mapped"}.
    default_card: dict[str, Any] = field(default_factory=dict)
    topup_min_rial: int | None = None


def _scenarios() -> list[ScenarioV2]:  # noqa: PLR0915 - one flat declarative list
    s: list[ScenarioV2] = []

    def add(sc: ScenarioV2, *payments: tuple[list[tuple[float, str, dict[str, Any]]], Transfer]):
        for steps, transfer in payments:
            sc.steps.extend(steps)
            sc.transfers.append(transfer)
        s.append(sc)

    def tpay(name: str, at: float, *, sms: float, receipt: float | None, **kw: Any) -> Any:
        steps, tr = pay(name, at, sms=sms, receipt=receipt)
        return steps, TransferV2(tr.id, tr.owner, tr.tau, tr.sms, **kw)

    # ---------------- V: authenticated credit under degraded telemetry (#40) ----------------
    for sid, telemetry, title in (
        ("V01", "pass", "fresh pass Ping"),
        ("V02", "warn", "Ping warn, 135 s old (production incident shape)"),
        ("V03", "fail", "Ping fail from battery below 10%"),
        ("V04", "old", "last Ping 20 minutes old"),
        ("V05", "none", "phone never sent a Ping"),
        ("V06", "offline", "no contact for 2 hours before the SMS (inferred offline)"),
    ):
        add(
            ScenarioV2(
                sid,
                "telemetry",
                f"valid credit, SMS before receipt: {title}",
                [(t(0, 20), *order("X"))],
                telemetry=telemetry,
                expect={"pay-X": "AUTO:X"},
            ),
            tpay("X", t(2, 0), sms=t(2, 5), receipt=t(2, 30)),
        )
    add(
        ScenarioV2(
            "V07",
            "telemetry",
            "valid credit, receipt before SMS, Ping warn",
            [(t(0, 20), *order("X"))],
            telemetry="warn",
            expect={"pay-X": "AUTO:X"},
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(1, 30)),
    )
    add(
        ScenarioV2(
            "V08",
            "telemetry",
            "device disabled by an admin before the SMS",
            [(t(0, 20), *order("X")), (t(1, 0), "device_off", {})],
            telemetry="warn",
            expect={"pay-X": "REJECT"},
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(1, 30)),
    )
    add(
        ScenarioV2(
            "V09",
            "telemetry",
            "SMS mapping disabled before the SMS",
            [(t(0, 20), *order("X")), (t(1, 0), "mapping_off", {})],
            telemetry="warn",
            expect={"pay-X": "REJECT"},
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(1, 30)),
    )
    add(
        ScenarioV2(
            "V10",
            "telemetry",
            "device disabled after ingest, before processing",
            [(t(0, 20), *order("X"))],
            expect={"pay-X": "REVIEW"},
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(1, 30), disable_device_before_processing=True),
    )
    add(
        ScenarioV2(
            "V11",
            "telemetry",
            "parser suspended by drift",
            [(t(0, 20), *order("X")), (t(1, 0), "suspend_parser", {})],
            telemetry="warn",
            expect={"pay-X": "REVIEW"},
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(1, 30)),
    )
    add(
        ScenarioV2(
            "V12",
            "telemetry",
            "invalid webhook signature",
            [(t(0, 20), *order("X"))],
            telemetry="warn",
            expect={"pay-X": "REJECT"},
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(1, 30), bad_signature=True),
    )
    add(
        ScenarioV2(
            "V13",
            "telemetry",
            "test sender with Ping warn",
            [(t(0, 20), *order("X"))],
            telemetry="warn",
            expect={"pay-X": "REJECT"},
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(1, 30), sender=TEST_SENDER),
    )

    # ---------------- W: exact attribution and unrelated deposits (#41) ----------------
    invoices = [
        (t(0, 10), "order", {"name": "A", "topup_rial": 10_000 * TOMAN}),
        (t(0, 20), "order", {"name": "B", "topup_rial": 5_000 * TOMAN}),
        (t(0, 30), "order", {"name": "C", "topup_rial": 80_000 * TOMAN}),
        (t(1, 0), "receipt", {"order": "A", "file": "r-A"}),
        (t(1, 5), "receipt", {"order": "B", "file": "r-B"}),
        (t(1, 10), "receipt", {"order": "C", "file": "r-C"}),
    ]
    expect5 = {
        "u100020": "UNMATCHED",
        "u4010": "UNMATCHED",
        "pay-B": "AUTO:B",
        "pay-C": "AUTO:C",
        "pay-A": "AUTO:A",
    }
    for sid, title, order_secs in (
        ("W01", "3 invoices, 5 deposits, owner's arrival order", (0, 10, 20, 30, 40)),
        ("W02", "3 invoices, 5 deposits, reversed arrival", (40, 30, 20, 10, 0)),
    ):
        sms = [t(2, 5 + x) for x in order_secs]
        s.append(
            ScenarioV2(
                sid,
                "attribution",
                title,
                list(invoices),
                transfers=[
                    TransferV2("u100020", None, sms[0] - 5, sms[0], absolute_toman=100_020),
                    TransferV2("u4010", None, sms[1] - 5, sms[1], absolute_toman=4_010),
                    TransferV2("pay-B", "B", sms[2] - 5, sms[2]),
                    TransferV2("pay-C", "C", sms[3] - 5, sms[3]),
                    TransferV2("pay-A", "A", sms[4] - 5, sms[4]),
                ],
                expect=dict(expect5),
                policy="ex",
                topups=True,
                topup_min_rial=10_000,
            )
        )
    add(
        ScenarioV2(
            "W03",
            "attribution",
            "production shape: exact credit with Ping warn, unrelated 210,000 two minutes later",
            [(t(0, 20), *order("X"))],
            transfers=[TransferV2("u210000", None, t(4, 0), t(4, 5), absolute_toman=210_000)],
            telemetry="warn",
            expect={"pay-X": "AUTO:X", "u210000": "UNMATCHED"},
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(1, 30)),
    )
    add(
        ScenarioV2(
            "W04",
            "attribution",
            "unrelated 210,000 arrives while the invoice waits with its receipt",
            [(t(0, 20), *order("X"))],
            transfers=[TransferV2("u210000", None, t(1, 40), t(1, 45), absolute_toman=210_000)],
            expect={"pay-X": "AUTO:X", "u210000": "UNMATCHED"},
        ),
        tpay("X", t(3, 0), sms=t(3, 5), receipt=t(1, 30)),
    )
    s.append(
        ScenarioV2(
            "W05",
            "attribution",
            "equal-amount credit reached the server before the order existed (same minute)",
            [(t(0, 40), *order("X")), (t(1, 30), "receipt", {"order": "X", "file": "r-X"})],
            transfers=[TransferV2("early", None, t(0, 5), t(0, 15), predicted_of="X")],
            policy="one",
            expect={"early": "UNMATCHED"},
        )
    )
    add(
        ScenarioV2(
            "W06",
            "attribution",
            "reused amount: Ali pays late, Reza holds it with a timely receipt (T08 shape)",
            [
                (t(0, 0), *order("Ali")),
                (t(16, 0), *order("Reza")),
                (t(17, 30), "receipt", {"order": "Reza", "file": "fake-Reza"}),
            ],
            transfers=[TransferV2("ali-late", "Ali", t(17, 0), t(17, 5), amount_of="Ali")],
            policy="one",
            expect={"ali-late": "AUTO_POLICY:Reza"},
        )
    )
    add(
        ScenarioV2(
            "W07",
            "attribution",
            "reused amount: prior holder only looked, new holder pays (T13 shape)",
            [(t(0, 0), *order("X")), (t(0, 0, hours=3), *order("Y"))],
            policy="one",
            expect={"pay-Y": "AUTO:Y"},
        ),
        tpay("Y", t(2, 0, hours=3), sms=t(2, 5, hours=3), receipt=t(2, 30, hours=3)),
    )
    add(
        ScenarioV2(
            "W08",
            "attribution",
            "reused amount: both pay; only one SMS funds Reza (T09 shape)",
            [(t(0, 0), *order("Ali")), (t(16, 0), *order("Reza"))],
            transfers=[TransferV2("ali-late", "Ali", t(17, 0), t(17, 5), amount_of="Ali")],
            policy="one",
            expect={"ali-late": "AUTO_POLICY:Reza", "pay-Reza": "REVIEW"},
        ),
        tpay("Reza", t(17, 10), sms=t(17, 15), receipt=t(17, 40)),
    )
    add(
        ScenarioV2(
            "W09",
            "attribution",
            "reused amount: Ali files a late claim, then pays into Reza's window (T11 shape)",
            [
                (t(0, 0), *order("Ali")),
                (t(16, 0), "late_claim", {"order": "Ali"}),
                (t(16, 30), *order("Reza")),
                (t(17, 30), "receipt", {"order": "Reza", "file": "fake-Reza"}),
            ],
            transfers=[TransferV2("ali-late", "Ali", t(17, 0), t(17, 5), amount_of="Ali")],
            policy="one",
            expect={"ali-late": "AUTO_POLICY:Reza"},
        )
    )
    add(
        ScenarioV2(
            "W10",
            "attribution",
            "transfer in the creation minute stays manual (bank minute starts before the order)",
            [(t(0, 30), *order("X"))],
            expect={"pay-X": "REVIEW"},
        ),
        tpay("X", t(0, 40), sms=t(0, 50), receipt=t(1, 30)),
    )
    add(
        ScenarioV2(
            "W11",
            "attribution",
            "equal amount on another card: no link to this card's invoice",
            [(t(0, 20), *order("X"))],
            transfers=[
                TransferV2(
                    "card2", None, t(1, 40), t(1, 45), amount_of="X", account=ACCOUNTS[2], sim=2
                )
            ],
            card_specs=[{"priority": 1, "mapped": True}],
            expect={"pay-X": "AUTO:X", "card2": "UNMATCHED"},
        ),
        tpay("X", t(3, 0), sms=t(3, 5), receipt=t(1, 30)),
    )

    # ---------------- R: unmatched credit reconciled into a CASH wallet (#41) ----------------
    def unmatched(sid: str, title: str, steps: list[Any], checks: list[Any], **kw: Any) -> None:
        s.append(
            ScenarioV2(
                sid,
                "reconcile",
                title,
                [(t(0, 0), "customer", {"name": "U"}), *steps],
                transfers=[TransferV2("u4010", None, t(1, 0), t(1, 5), absolute_toman=4_010)],
                expect={"u4010": "UNMATCHED"},
                checks=checks,
                **kw,
            )
        )

    unmatched(
        "R01",
        "verified unmatched credit into the customer's CASH wallet",
        [(t(5, 0), "reconcile", {"id": "rec", "transfer": "u4010", "customer": "U"})],
        [("reconcile", "rec", "ok"), ("wallet_cash", "U", 40_100), ("reconciled", "u4010", 1)],
    )
    unmatched(
        "R02",
        "two admins reconcile the same credit at once",
        [(t(5, 0), "reconcile_race", {"id": "race", "transfer": "u4010", "customer": "U"})],
        [("race_single_winner", "race"), ("wallet_cash", "U", 40_100), ("reconciled", "u4010", 1)],
    )
    unmatched(
        "R03",
        "entered amount differs from the bank credit",
        [
            (
                t(5, 0),
                "reconcile",
                {"id": "rec", "transfer": "u4010", "customer": "U", "toman": 4_000},
            )
        ],
        [("reconcile", "rec", "conflict"), ("wallet_cash", "U", 0), ("reconciled", "u4010", 0)],
    )
    unmatched(
        "R04",
        "same request retried with its idempotency key",
        [
            (
                t(5, 0),
                "reconcile",
                {"id": "rec1", "transfer": "u4010", "customer": "U", "key": "k"},
            ),
            (
                t(5, 5),
                "reconcile",
                {"id": "rec2", "transfer": "u4010", "customer": "U", "key": "k"},
            ),
        ],
        [
            ("reconcile", "rec1", "ok"),
            ("reconcile", "rec2", "ok"),
            ("wallet_cash", "U", 40_100),
            ("reconciled", "u4010", 1),
        ],
    )
    s.append(
        ScenarioV2(
            "R05",
            "reconcile",
            "credit already settled an order cannot be reconciled",
            [
                (t(0, 0), "customer", {"name": "U"}),
                (t(0, 20), *order("X")),
                (t(1, 30), "receipt", {"order": "X", "file": "r-X"}),
                (t(5, 0), "reconcile", {"id": "rec", "transfer": "pay-X", "customer": "U"}),
            ],
            transfers=[TransferV2("pay-X", "X", t(2, 0), t(2, 5))],
            expect={"pay-X": "AUTO:X"},
            checks=[("reconcile", "rec", "conflict"), ("wallet_cash", "U", 0)],
        )
    )
    s.append(
        ScenarioV2(
            "R06",
            "reconcile",
            "test-sender credit cannot be reconciled",
            [
                (t(0, 0), "customer", {"name": "U"}),
                (t(5, 0), "reconcile", {"id": "rec", "transfer": "test", "customer": "U"}),
            ],
            transfers=[
                TransferV2("test", None, t(1, 0), t(1, 5), absolute_toman=4_010, sender=TEST_SENDER)
            ],
            expect={"test": "REJECT"},
            checks=[("reconcile", "rec", "conflict"), ("wallet_cash", "U", 0)],
        )
    )
    s.append(
        ScenarioV2(
            "R07",
            "reconcile",
            "reconciled credit can never fund an order afterwards",
            [
                (t(0, 0), "customer", {"name": "U"}),
                (t(0, 10), *order("Y")),
                (t(1, 0), "receipt", {"order": "Y", "file": "r-Y"}),
                (t(5, 0), "reconcile", {"id": "rec", "transfer": "u4010", "customer": "U"}),
                (
                    t(40, 0),
                    "decide",
                    {"id": "accept-Y", "order": "Y", "action": "ACCEPT", "sms": "u4010"},
                ),
            ],
            transfers=[TransferV2("u4010", None, t(2, 0), t(2, 5), absolute_toman=4_010)],
            expect={"u4010": "UNMATCHED"},
            checks=[
                ("reconcile", "rec", "ok"),
                ("decision", "accept-Y", "conflict"),
                ("reconciled", "u4010", 1),
                ("settlements", "Y", 0),
            ],
        )
    )

    # ---------------- C: SMS-ready destination selection (#42) ----------------
    add(
        ScenarioV2(
            "C01",
            "card",
            "higher-priority card has no SMS route; the ready card is quoted",
            [(t(0, 20), *order("X"))],
            default_card={"priority": 0, "mapped": False},
            card_specs=[{"priority": 1, "mapped": True}],
            expect={"pay-X": "AUTO:X"},
            checks=[("quote_card", "X", 1), ("manual_flag", "X", False)],
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(2, 30)),
    )
    add(
        ScenarioV2(
            "C02",
            "card",
            "two ready cards: administrator priority decides",
            [(t(0, 20), *order("X"))],
            default_card={"priority": 0, "mapped": True},
            card_specs=[{"priority": 1, "mapped": True}],
            expect={"pay-X": "AUTO:X"},
            checks=[("quote_card", "X", 0)],
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(2, 30)),
    )
    s.append(
        ScenarioV2(
            "C03",
            "card",
            "no ready card: last-resort manual card, announced and reviewed at once",
            [(t(0, 20), *order("X")), (t(1, 0), "receipt", {"order": "X", "file": "r-X"})],
            default_card={"priority": 0, "mapped": False},
            checks=[("quote_card", "X", 0), ("manual_flag", "X", True), ("review_notice", "X", 1)],
        )
    )
    add(
        ScenarioV2(
            "C04",
            "card",
            "ready card exhausted: next ready card",
            [(t(0, 10), *order("X")), (t(0, 20), *order("Y"))],
            policy="one",
            default_card={"priority": 0, "mapped": True},
            card_specs=[{"priority": 1, "mapped": True}],
            expect={"pay-X": "AUTO:X", "pay-Y": "AUTO:Y"},
            checks=[("quote_card", "X", 0), ("quote_card", "Y", 1)],
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(2, 30)),
        tpay("Y", t(3, 0), sms=t(3, 5), receipt=t(3, 30)),
    )
    add(
        ScenarioV2(
            "C05",
            "card",
            "Ping warn does not disqualify the ready card",
            [(t(0, 20), *order("X"))],
            telemetry="warn",
            default_card={"priority": 1, "mapped": True},
            card_specs=[{"priority": 0, "mapped": False}],
            expect={"pay-X": "AUTO:X"},
            checks=[("quote_card", "X", 0)],
        ),
        tpay("X", t(2, 0), sms=t(2, 5), receipt=t(2, 30)),
    )
    s.append(
        ScenarioV2(
            "C06",
            "card",
            "archived card with an enabled mapping is never quoted",
            [(t(0, 20), *order("X"))],
            default_card={"priority": 1, "mapped": True},
            card_specs=[{"priority": 0, "mapped": True, "active": False}],
            checks=[("quote_card", "X", 0)],
        )
    )
    s.append(
        ScenarioV2(
            "C07",
            "card",
            "only ready card exhausted: the next order gets the announced manual card",
            [(t(0, 10), *order("X")), (t(0, 20), *order("Y"))],
            policy="one",
            default_card={"priority": 0, "mapped": True},
            card_specs=[{"priority": 1, "mapped": False}],
            checks=[
                ("quote_card", "X", 0),
                ("manual_flag", "X", False),
                ("quote_card", "Y", 1),
                ("manual_flag", "Y", True),
            ],
        )
    )
    return s


SCENARIOS = _scenarios()
BY_ID = {sc.id: sc for sc in SCENARIOS}
GROUPS = ["telemetry", "attribution", "reconcile", "card"]


class RunnerV2(Runner):
    sc: ScenarioV2

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.obs["fixture_version"] = FIXTURE_VERSION
        self.obs.update(cards=[], reconciliations={}, customers={})

    # -------------------------- environment --------------------------
    def prepare(self) -> None:
        from pydantic import SecretStr

        from flexvpn.models import SmsDestinationMapping
        from flexvpn.payment_config import (
            TransferDetails,
            create_destination,
            set_destination_state,
            store_transfer_details,
        )
        from flexvpn.sms_config import map_destination

        super().prepare()
        owner = self.owner.principal
        default = self.setup.destination
        self.obs["cards"].append(str(default))
        with Session(self.engine) as session, session.begin():
            spec = self.sc.default_card
            if "priority" in spec:
                set_destination_state(
                    session,
                    owner,
                    default,
                    is_active=True,
                    payment_eligible=True,
                    priority=spec["priority"],
                )
            if spec.get("mapped") is False:
                # Recorded but disabled, as an admin would leave it; never deleted.
                session.execute(
                    SmsDestinationMapping.__table__.update()
                    .where(SmsDestinationMapping.destination_id == default)
                    .values(enabled=False)
                )
        for index, spec in enumerate(self.sc.card_specs, start=2):
            details = store_transfer_details(
                self.setup.files,
                TransferDetails(
                    recipient_name=f"Card {index}",
                    number=SecretStr(luhn_card(f"60379900000000{index}")),
                ),
            )
            with Session(self.engine) as session, session.begin():
                card = create_destination(
                    session,
                    owner,
                    bank_id=self.setup.bank,
                    kind="card",
                    details_file_id=details,
                    files=self.setup.files,
                    priority=spec.get("priority", index),
                )
                if spec.get("mapped"):
                    map_destination(
                        session,
                        owner,
                        destination_id=card,
                        device_id=self.device,
                        sim_number=index,
                        account=SecretStr(EXTRA_ACCOUNTS[index]),
                    )
                if spec.get("active") is False:
                    set_destination_state(
                        session,
                        owner,
                        card,
                        is_active=False,
                        payment_eligible=False,
                        priority=spec.get("priority", index),
                    )
            self.cards[card] = (index, EXTRA_ACCOUNTS[index])
            self.obs["cards"].append(str(card))
        if self.sc.topup_min_rial is not None:
            from flexvpn.customer_controls import WalletConfiguration, save_configuration

            with Session(self.engine) as session, session.begin():
                save_configuration(
                    session,
                    owner,
                    key=str(uuid4()),
                    data=WalletConfiguration(
                        topup_enabled=True,
                        topup_min_rial=self.sc.topup_min_rial,
                        topup_max_rial=50_000_000,
                    ),
                )

    def healthy(self, session: Session, when: datetime) -> None:
        beat, status, contact = {
            "pass": (when - timedelta(seconds=5), "pass", when - timedelta(seconds=5)),
            "warn": (when - timedelta(seconds=135), "warn", when - timedelta(seconds=135)),
            "fail": (when - timedelta(seconds=20), "fail", when - timedelta(seconds=20)),
            "old": (when - timedelta(minutes=20), "pass", when - timedelta(minutes=20)),
            "none": (None, None, None),
            "offline": (when - timedelta(hours=2), "pass", when - timedelta(hours=2)),
        }[self.sc.telemetry]
        session.execute(
            text(
                "UPDATE sms_devices SET last_heartbeat_at = :beat, ping_status = :status, "
                "last_authenticated_at = :contact"
            ),
            {"beat": beat, "status": status, "contact": contact},
        )

    # ----------------------------- actions -----------------------------
    def do_order(self, offset: float, p: dict[str, Any]) -> None:
        super().do_order(offset, p)
        live = self.lives.get(p["name"])
        record = self.obs["quotes"].get(p["name"], {})
        if live is None or not record.get("ok"):
            return
        from flexvpn.models import PaymentAttempt

        record["manual"] = None
        try:
            # What the checkout shows as «نیازمند بررسی دستی» (absent before #42).
            from flexvpn.sms_readiness import needs_manual_review
        except ImportError:
            return
        with Session(self.engine) as session:
            attempt = session.get(PaymentAttempt, live.attempt_id)
            record["manual"] = needs_manual_review(session, attempt.destination_id)

    def do_customer(self, p: dict[str, Any]) -> None:
        with Session(self.engine) as session, session.begin():
            self.obs["customers"][p["name"]] = str(self.customer(session).user_id)

    def predicted_amount(self, tr: TransferV2) -> int:
        """The exact amount a later order will be quoted under the fixed ``one`` policy."""
        with Session(self.engine) as session:
            price = session.execute(
                text("SELECT selling_price_rials FROM product_versions WHERE id = :v"),
                {"v": self.data.version_id},
            ).scalar_one()
        return int(price) + POLICIES["one"]["initial_uplift_toman"] * TOMAN

    def sign(self, raw: bytes, offset: float, *, bad: bool = False) -> tuple[str, str]:
        stamp = str(int(self.at(offset).timestamp()))
        key = b"x" * len(KEY) if bad else KEY
        return stamp, hmac.new(key, raw + stamp.encode(), hashlib.sha256).hexdigest()

    def do_sms(self, offset: float, tr: Transfer) -> None:
        if not isinstance(tr, TransferV2) or not (
            tr.absolute_toman
            or tr.bad_signature
            or tr.disable_device_before_processing
            or tr.predicted_of
        ):
            super().do_sms(offset, tr)
            return
        from flexvpn.sms_gateway import ingest

        record: dict[str, Any] = {"owner": tr.owner, "tau": tr.tau, "sms": tr.sms}
        self.obs["transfers"][tr.id] = record
        if tr.absolute_toman:
            amount = tr.absolute_toman * TOMAN
        elif tr.predicted_of:
            amount = self.predicted_amount(tr)
        else:
            quote = self.obs["quotes"].get(tr.amount_of or tr.owner or "", {})
            if not quote.get("ok"):
                record["outcome"] = "NO_ORDER"
                return
            amount = quote["amount"] + tr.delta
        when = self.at(offset)
        raw = self.raw_event(tr, self.body(tr, amount), when)
        self.raw[tr.id] = raw
        stamp, signature = self.sign(raw, offset, bad=tr.bad_signature)
        try:
            identity = ingest(
                self.engine,
                self.setup.files,
                self.device,
                raw,
                timestamp=stamp,
                signature=signature,
                https=True,
            )
        except Exception as exc:  # noqa: BLE001 - gateway rejection is an observed outcome
            record["outcome"] = f"INGEST_REJECTED:{type(exc).__name__}"
            return
        self.events[tr.id] = identity
        record["event"] = str(identity)
        if tr.disable_device_before_processing:
            self.set_device(enabled=False)
        ok, seconds, statements = self.worker(offset + 1, "sms.process", identity)
        record.update(processed=ok, ms=round(seconds * 1000, 2), statements=statements)

    def set_device(self, *, enabled: bool) -> None:
        from flexvpn.models import SmsDevice
        from flexvpn.sms_config import save_device

        with Session(self.engine) as session, session.begin():
            device = session.get(SmsDevice, self.device)
            assert device is not None
            save_device(
                session,
                self.owner.principal,
                external_id=device.external_id,
                label=device.label,
                signing_key_file_id=device.signing_key_file_id,
                enabled=enabled,
                device_id=device.id,
            )

    def do_mapping_off(self) -> None:
        from flexvpn.models import SmsDestinationMapping
        from flexvpn.sms_config import set_mapping_state

        with Session(self.engine) as session, session.begin():
            for mapping_id in session.scalars(
                select(SmsDestinationMapping.id).where(SmsDestinationMapping.enabled)
            ):
                set_mapping_state(
                    session, self.owner.principal, mapping_id, enabled=False, expected_enabled=True
                )

    def do_suspend_parser(self) -> None:
        with Session(self.engine) as session, session.begin():
            session.execute(
                text("UPDATE bank_parsers SET suspended = true, incident_id = :i"),
                {"i": uuid4()},
            )

    def reconcile(self, offset: float, p: dict[str, Any]) -> str:
        self.at(offset)
        try:
            from flexvpn.sms_reconciliation import (  # type: ignore[import-not-found]
                ReconciliationInput,
                reconcile_credit,
            )
        except ImportError:
            return "feature_missing"
        event_id = self.events.get(p["transfer"])
        if event_id is None:
            return "no_event"
        record = self.obs["transfers"].get(p["transfer"], {})
        # The admin types the amount in rial, as on the bank statement.
        toman = p.get("toman")
        if toman is not None:
            rial = toman * TOMAN
        else:
            rial = next(
                (
                    tr.absolute_toman * TOMAN
                    for tr in self.sc.transfers
                    if tr.id == p["transfer"] and getattr(tr, "absolute_toman", None)
                ),
                self.obs["quotes"].get(record.get("owner") or "", {}).get("amount", 0),
            )
        values = {
            "user_id": UUID(self.obs["customers"][p["customer"]]),
            "amount_rial": rial,
            "bank_verified": True,
            "reason": "Bench: deposit found in the bank statement",
        }
        try:
            with Session(self.engine) as session, session.begin():
                reconcile_credit(
                    session,
                    self.owner.principal,
                    event_id,
                    ReconciliationInput(**values),
                    key=p.get("key") or str(uuid4()),
                )
            return "ok"
        except ValueError as exc:
            return f"conflict:{getattr(exc, 'code', None) or str(exc)[:80]}"
        except Exception as exc:  # noqa: BLE001 - an unhandled failure is an HTTP 500
            return f"error500:{type(exc).__name__}"

    def do_reconcile_race(self, offset: float, p: dict[str, Any]) -> None:
        barrier = threading.Barrier(2)
        results: list[str] = []

        def one() -> None:
            barrier.wait()
            results.append(self.reconcile(offset, p))

        threads = [threading.Thread(target=one) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.obs["decisions"][p["id"]] = sorted(results)

    # ------------------------------ loop ------------------------------
    _order = {
        **Runner._order,
        "customer": 2,
        "device_off": 3,
        "mapping_off": 3,
        "suspend_parser": 3,
        "reconcile": 6,
        "reconcile_race": 6,
    }

    def run(self) -> dict[str, Any]:
        self._queue = []
        self._seq = 0
        self.prepare()
        for offset, kind, payload in self.sc.steps:
            self.push(offset, kind, payload)
        for tr in self.sc.transfers:
            self.push(tr.sms, "sms", tr)
        while self._queue:
            offset, _, _, kind, payload = heapq.heappop(self._queue)
            if kind == "order":
                self.do_order(offset, payload)
            elif kind == "receipt":
                self.do_receipt(offset, payload)
            elif kind == "sms":
                self.do_sms(offset, payload)
            elif kind == "tick":
                self.do_tick(offset)
            elif kind == "decide":
                self.obs["decisions"][payload["id"]] = self.decide(offset, payload)
            elif kind == "late_claim":
                self.do_late_claim(offset, payload)
            elif kind == "customer":
                self.at(offset)
                self.do_customer(payload)
            elif kind == "device_off":
                self.at(offset)
                self.set_device(enabled=False)
            elif kind == "mapping_off":
                self.at(offset)
                self.do_mapping_off()
            elif kind == "suspend_parser":
                self.at(offset)
                self.do_suspend_parser()
            elif kind == "reconcile":
                self.obs["decisions"][payload["id"]] = self.reconcile(offset, payload)
            elif kind == "reconcile_race":
                self.do_reconcile_race(offset, payload)
            else:
                raise ValueError(f"unknown step {kind}")
        stuck = 0
        last = max([0.0, *[e["at"] for e in self.obs["errors"]]])
        for tr_id, record in self.obs["transfers"].items():
            if record.get("processed") is False:
                ok, _, _ = self.worker(last + 120, "sms.process", self.events[tr_id])
                stuck += not ok
        self.obs["stuck_jobs"] = stuck
        self.collect()
        from sqlalchemy import event

        event.remove(self.engine, "before_cursor_execute", self._count)
        self.clock.set(None)
        return self.obs

    def collect(self) -> None:  # noqa: PLR0912, PLR0915 - one flat observation pass
        from flexvpn.models import (
            AcceptedPayment,
            OutboxEvent,
            PaymentAllocation,
            PaymentReview,
            ReviewSmsEvidence,
            SmsEvidenceConsumption,
            SmsProcessing,
            WalletTopup,
        )
        from flexvpn.wallet import balance, ensure_wallets

        names = {live.attempt_id: name for name, live in self.lives.items()}
        customers = {v: k for k, v in self.obs["customers"].items()}
        with Session(self.engine) as session:
            for tr_id, identity in self.events.items():
                record = self.obs["transfers"][tr_id]
                if record.get("outcome") == "DEDUPLICATED":
                    continue
                claim = session.get(SmsEvidenceConsumption, identity)
                processing = session.get(SmsProcessing, identity)
                record["reasons"] = list(processing.reasons) if processing else []
                record["processing"] = processing.outcome if processing else "UNPROCESSED"
                record["links"] = int(
                    session.scalar(
                        select(func.count())
                        .select_from(ReviewSmsEvidence)
                        .where(ReviewSmsEvidence.event_id == identity)
                    )
                    or 0
                )
                if claim and getattr(claim, "payment_id", None):
                    payment = session.get(AcceptedPayment, claim.payment_id)
                    review = session.get(PaymentReview, payment.review_id)
                    name = names.get(review.attempt_id, "?")
                    record["outcome"] = f"{payment.provenance}:{name}"
                elif claim:
                    user = session.execute(
                        text("SELECT user_id FROM sms_credit_reconciliations WHERE event_id = :e"),
                        {"e": identity},
                    ).scalar()
                    record["outcome"] = f"RECONCILED:{customers.get(str(user), '?')}"
                else:
                    record["outcome"] = record["processing"]
            settlements = {}
            for name, live in self.lives.items():
                if live.order_id is not None:
                    settlements[name] = (
                        session.scalar(
                            select(func.count())
                            .select_from(PaymentAllocation)
                            .where(PaymentAllocation.order_id == live.order_id)
                        )
                        or 0
                    )
                elif live.topup_id is not None:
                    topup = session.get(WalletTopup, live.topup_id)
                    settlements[name] = int(topup is not None and topup.status == "credited")
                review = session.scalar(
                    select(PaymentReview).where(PaymentReview.attempt_id == live.attempt_id)
                )
                if review is not None:
                    self.obs.setdefault("reviews", {})[name] = {
                        "decision": review.decision,
                        "reasons": list(review.reasons),
                    }
                    deadline = self.base + timedelta(
                        seconds=self.obs["quotes"][name].get("deadline", 0)
                    )
                    self.obs.setdefault("review_notices", {})[name] = int(
                        session.scalar(
                            select(func.count())
                            .select_from(OutboxEvent)
                            .where(
                                OutboxEvent.deduplication_key == f"review.required.{review.id}",
                                OutboxEvent.created_at < deadline,
                            )
                        )
                        or 0
                    )
            self.obs["settlements"] = settlements
            wallets = {}
            for name, user in self.obs["customers"].items():
                cash = next(w for w in ensure_wallets(session, UUID(user)) if w.source == "cash")
                wallets[name] = balance(session, cash).posted_balance_rial
            self.obs["wallet_cash"] = wallets
            end = self.clock.value

            def scalar(sql: str, **params: Any) -> int:
                return int(session.execute(text(sql), params).scalar() or 0)

            reconciled = scalar(
                "SELECT to_regclass('public.sms_credit_reconciliations') IS NOT NULL"
            )
            self.obs["reconciled_counts"] = {
                tr_id: scalar(
                    "SELECT count(*) FROM sms_credit_reconciliations WHERE event_id = :e", e=ev
                )
                if reconciled
                else 0
                for tr_id, ev in self.events.items()
            }
            self.obs["integrity"] = {
                "unbalanced_entries": scalar(
                    "SELECT count(*) FROM (SELECT l.entry_id FROM journal_lines l JOIN "
                    "journal_entries e ON e.id = l.entry_id WHERE e.status = 'posted' GROUP BY "
                    "l.entry_id HAVING sum(CASE l.side WHEN 'debit' THEN l.amount_rials ELSE "
                    "-l.amount_rials END) <> 0) x"
                ),
                "orders_settled_twice": scalar(
                    "SELECT count(*) FROM (SELECT order_id FROM payment_allocations GROUP BY "
                    "order_id HAVING count(*) > 1) x"
                ),
                "receipt_reused_in_payments": scalar(
                    "SELECT count(*) - count(DISTINCT checksum_sha256) FROM "
                    "payment_receipt_consumptions"
                ),
                "sms_used_twice": scalar(
                    "SELECT count(*) - count(DISTINCT event_id) FROM sms_evidence_consumptions"
                ),
                "held_duplicates": scalar(
                    "SELECT count(*) FROM (SELECT destination_id, exact_amount_rial FROM "
                    "amount_reservations WHERE status = 'held' GROUP BY 1, 2 HAVING count(*) > 1) x"
                ),
                "uplift_over_cap": scalar(
                    "SELECT count(*) FROM payment_attempts WHERE uplift_rial > 15000"
                ),
                "held_rows_past_deadline": scalar(
                    "SELECT count(*) FROM amount_reservations r JOIN payment_attempts a ON "
                    "a.id = r.attempt_id WHERE r.status = 'held' AND a.deadline <= :end",
                    end=end,
                ),
                "inventory_oversold": scalar(
                    "SELECT count(*) FROM product_inventory WHERE available < 0 OR reserved < 0"
                ),
                # Selectable-looking links between a credit and an invoice of another amount.
                "cross_amount_links": scalar(
                    "SELECT count(*) FROM review_sms_evidence l JOIN sms_processing p ON "
                    "p.event_id = l.event_id JOIN payment_reviews r ON r.id = l.review_id JOIN "
                    "payment_attempts a ON a.id = r.attempt_id WHERE p.amount_rial IS DISTINCT "
                    "FROM a.expected_amount_rial"
                ),
            }


def run_scenario(
    engine: Any, setup: Any, data: Any, owner: Any, monkeypatch: Any, scenario_id: str
) -> dict[str, Any]:
    import traceback

    runner = RunnerV2(engine, setup, data, owner, monkeypatch, BY_ID[scenario_id])
    try:
        return runner.run()
    except Exception:  # noqa: BLE001 - a harness crash is reported, never hidden
        runner.obs["harness_error"] = traceback.format_exc()[-1500:]
        runner.clock.set(None)
        return runner.obs
