"""Payment auto-approval benchmark: versioned synthetic scenarios with a predeclared oracle.

Drives the real code (quote, receipt upload, signed SMS ingest, matcher, settlement, review
decisions, worker maintenance) on a fresh PostgreSQL database per scenario. Only clocks are
virtual: Python time sources are patched and DB-defaulted timestamps are rewritten to the
scenario's virtual time. Labels below are fixed before any run and never derived from results;
the same file runs unchanged against the baseline and the candidate source.

Not collected by the default suite; run through ``tests/bench_payment_auto.py``.
"""

from __future__ import annotations

import hashlib
import heapq
import hmac
import io
import json
import random
import secrets
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import jdatetime
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session

FIXTURE_VERSION = "2026-10-20.1"
SEED = 20261020
M, H, D = 60, 3600, 86400
CAP_RIAL = 15_000
WINDOW, GRACE, LATE = 900, 900, 3600
KEY = b"synthetic-signing-key-for-tests-00000000"
ACCOUNTS = {1: "0000123456789", 2: "0000987654321"}
SENDER, TEST_SENDER = "+9815560001", "+989000000000"

POLICIES: dict[str, dict[str, int]] = {
    "wide": {"initial_uplift_toman": 1, "step_toman": 1, "max_uplift_toman": 1500},
    "old": {"initial_uplift_toman": 5, "step_toman": 5, "max_uplift_toman": 15},
    "one": {"initial_uplift_toman": 5, "step_toman": 5, "max_uplift_toman": 5},
    "small": {"initial_uplift_toman": 1, "step_toman": 1, "max_uplift_toman": 50},
    "over": {"initial_uplift_toman": 1600, "step_toman": 1, "max_uplift_toman": 1600},
}


@dataclass
class Transfer:
    """One bank event. ``owner`` is the ground truth payer's order (None = no order)."""

    id: str
    owner: str | None
    tau: float  # true transfer time (seconds from scenario start)
    sms: float  # authenticated SMS reaches the server
    amount_of: str | None = None  # whose quoted amount was sent (default: owner)
    delta: int = 0
    account: str | None = None
    sim: int | None = None
    sender: str = SENDER
    kind: str = "credit"
    device_offline: bool = False
    replay_of: str | None = None
    same_body_of: str | None = None


@dataclass
class Scenario:
    id: str
    group: str
    title: str
    steps: list[tuple[float, str, dict[str, Any]]]
    transfers: list[Transfer] = field(default_factory=list)
    # transfer id -> "AUTO:<order>" | "REVIEW" | "REJECT"  (oracle, fixed before any run)
    expect: dict[str, str] = field(default_factory=dict)
    checks: list[tuple[Any, ...]] = field(default_factory=list)
    policy: str = "wide"
    maintenance: bool = True
    cards: int = 1
    stock: int | None = None
    topups: bool = False
    history: int = 0
    device_offline: bool = False


def t(minutes: float = 0, seconds: float = 0, hours: float = 0, days: float = 0) -> float:
    return days * D + hours * H + minutes * M + seconds


def order(name: str, **kw: Any) -> tuple[str, dict[str, Any]]:
    return ("order", {"name": name, **kw})


def pay(
    name: str, at: float, *, sms: float, receipt: float | None, tid: str | None = None, **kw: Any
) -> tuple[list[tuple[float, str, dict[str, Any]]], Transfer]:
    """A genuine payer: transfer at ``at``, SMS at ``sms``, receipt upload at ``receipt``."""
    steps = [] if receipt is None else [(receipt, "receipt", {"order": name, "file": f"r-{name}"})]
    return steps, Transfer(tid or f"pay-{name}", name, at, sms, **kw)


def _scenarios() -> list[Scenario]:  # noqa: PLR0915 - one flat declarative list
    s: list[Scenario] = []

    def add(sc: Scenario, *payments: tuple[list[tuple[float, str, dict[str, Any]]], Transfer]):
        for steps, transfer in payments:
            sc.steps.extend(steps)
            sc.transfers.append(transfer)
        s.append(sc)

    # ---------------- Q: quoting and 15-minute exclusive ownership ----------------
    add(
        Scenario(
            "Q01",
            "quote",
            "one order, wide policy",
            [(t(0, 20), *order("X"))],
            checks=[("cap", ["X"])],
        )
    )
    names4 = ["A", "B", "C", "D"]
    add(
        Scenario(
            "Q02",
            "quote",
            "4 overlapping orders on one card",
            [(t(0, 10 + 10 * i), *order(n)) for i, n in enumerate(names4)],
            checks=[("distinct", names4), ("cap", names4), ("all_quoted", names4)],
        )
    )
    names10 = [f"N{i}" for i in range(10)]
    add(
        Scenario(
            "Q03",
            "quote",
            "10 overlapping orders on one card",
            [(t(0, 5 + 5 * i), *order(n)) for i, n in enumerate(names10)],
            checks=[("distinct", names10), ("cap", names10), ("all_quoted", names10)],
        )
    )
    names5 = ["A", "B", "C", "D", "E"]
    add(
        Scenario(
            "Q04",
            "quote",
            "existing +5/+5/+15 policy: 3 amounts, 5 overlapping orders",
            [(t(0, 10 + 10 * i), *order(n)) for i, n in enumerate(names5)],
            policy="old",
            checks=[("distinct", names5), ("cap", names5), ("quoted_count", names5, 3)],
        )
    )
    add(
        Scenario(
            "Q05",
            "quote",
            "different base prices and a top-up share one card",
            [
                (t(0, 10), *order("A")),
                (t(0, 20), *order("B", wallet_rial=10)),
                (t(0, 30), *order("C", wallet_rial=20)),
                (t(0, 40), *order("T", topup_rial=1_000_000)),
            ],
            topups=True,
            checks=[
                ("distinct", ["A", "B", "C", "T"]),
                ("cap", ["A", "B", "C", "T"]),
                ("all_quoted", ["A", "B", "C", "T"]),
            ],
        )
    )
    names6 = [f"S{i}" for i in range(6)]
    add(
        Scenario(
            "Q06",
            "quote",
            "Admin-selected smaller cap (+50 toman)",
            [(t(0, 10 + 5 * i), *order(n)) for i, n in enumerate(names6)],
            policy="small",
            checks=[("distinct", names6), ("max_uplift", names6, 500), ("all_quoted", names6)],
        )
    )
    add(
        Scenario(
            "Q07",
            "quote",
            "policy above the 1,500-toman hard cap",
            [(t(0, 5), "policy", {"name": "over"}), (t(0, 20), *order("X"))],
            checks=[("cap", ["X"])],
        )
    )
    add(
        Scenario(
            "Q08",
            "quote",
            "worker stopped: amount reusable exactly at 15:00",
            [(t(0, 0), *order("X")), (t(14, 59), *order("P1")), (t(15, 0), *order("P2"))],
            policy="one",
            maintenance=False,
            checks=[("unavailable", "P1"), ("same_as", "P2", "X")],
        )
    )
    add(
        Scenario(
            "Q09",
            "quote",
            "timely receipt does not extend ownership past 15:00",
            [
                (t(0, 0), *order("X")),
                (t(5, 0), "receipt", {"order": "X", "file": "r-X"}),
                (t(15, 1), *order("P")),
            ],
            policy="one",
            checks=[("same_as", "P", "X")],
        )
    )
    add(
        Scenario(
            "Q10",
            "quote",
            "paid order keeps its amount until its own deadline",
            [(t(0, 0), *order("X")), (t(5, 0), *order("P1")), (t(15, 0), *order("P2"))],
            policy="one",
            checks=[("unavailable", "P1"), ("same_as", "P2", "X")],
            expect={"pay-X": "AUTO:X"},
        ),
        pay("X", t(1, 0), sms=t(1, 5), receipt=t(1, 30)),
    )
    add(
        Scenario(
            "Q11",
            "quote",
            "late-claim hour does not extend ownership",
            [
                (t(0, 0), *order("X")),
                (t(16, 0), "late_claim", {"order": "X"}),
                (t(16, 30), *order("P")),
            ],
            policy="one",
            checks=[("same_as", "P", "X")],
        )
    )

    # ---------------- H: provably eligible automatic settlements ----------------
    add(
        Scenario(
            "H01",
            "eligible",
            "receipt before SMS",
            [(t(0, 20), *order("X"))],
            expect={"pay-X": "AUTO:X"},
        ),
        pay("X", t(1, 10), sms=t(1, 50), receipt=t(1, 30)),
    )
    add(
        Scenario(
            "H02",
            "eligible",
            "SMS before receipt",
            [(t(0, 20), *order("X"))],
            expect={"pay-X": "AUTO:X"},
        ),
        pay("X", t(2, 5), sms=t(2, 9), receipt=t(2, 40)),
    )
    add(
        Scenario(
            "H03",
            "eligible",
            "partial wallet funding",
            [(t(0, 20), *order("X", wallet_rial=200_000))],
            expect={"pay-X": "AUTO:X"},
        ),
        pay("X", t(3, 0), sms=t(3, 5), receipt=t(3, 20)),
    )
    add(
        Scenario(
            "H04",
            "eligible",
            "wallet top-up",
            [(t(0, 20), *order("T", topup_rial=1_000_000))],
            topups=True,
            expect={"pay-T": "AUTO:T"},
        ),
        pay("T", t(2, 30), sms=t(2, 35), receipt=t(2, 50)),
    )
    add(
        Scenario(
            "H05",
            "eligible",
            "timely transfer, SMS arrives after deadline within grace",
            [(t(0, 20), *order("X"))],
            expect={"pay-X": "AUTO:X"},
        ),
        pay("X", t(10, 0), sms=t(22, 0), receipt=t(10, 30)),
    )
    add(
        Scenario(
            "H06",
            "eligible",
            "late SMS for timely transfer after the amount was reused",
            [(t(0, 20), *order("X")), (t(15, 30), *order("Y"))],
            policy="one",
            expect={"pay-X": "AUTO:X", "pay-Y": "AUTO:Y"},
        ),
        pay("X", t(10, 0), sms=t(22, 0), receipt=t(10, 30)),
        pay("Y", t(17, 0), sms=t(17, 4), receipt=t(17, 30)),
    )
    add(
        Scenario(
            "H07",
            "eligible",
            "repeat sale, same amount next day (prior AUTO with SMS)",
            [(t(0, 0), *order("X")), (t(0, 20, days=1), *order("Y"))],
            policy="one",
            expect={"pay-X": "AUTO:X", "pay-Y": "AUTO:Y"},
        ),
        pay("X", t(1, 0), sms=t(1, 5), receipt=t(1, 30)),
        pay("Y", t(2, 0, days=1), sms=t(2, 5, days=1), receipt=t(2, 30, days=1)),
    )
    add(
        Scenario(
            "H08",
            "eligible",
            "repeat sale after a prior manual acceptance without SMS",
            [
                (t(0, 0), *order("X")),
                (t(1, 0), "receipt", {"order": "X", "file": "r-X"}),
                (t(40, 0), "decide", {"id": "accept-X", "order": "X", "action": "ACCEPT"}),
                (t(0, 20, days=1), *order("Y")),
            ],
            policy="one",
            expect={"pay-Y": "AUTO:Y"},
            checks=[("decision", "accept-X", "ok")],
        ),
        pay("Y", t(2, 0, days=1), sms=t(2, 5, days=1), receipt=t(2, 30, days=1)),
    )
    add(
        Scenario(
            "H09",
            "eligible",
            "prior holder abandoned without opening the payment page",
            [(t(0, 0), *order("X", engaged=False)), (t(0, 0, hours=3), *order("Y"))],
            policy="one",
            expect={"pay-Y": "AUTO:Y"},
        ),
        pay("Y", t(2, 0, hours=3), sms=t(2, 5, hours=3), receipt=t(2, 30, hours=3)),
    )
    add(
        Scenario(
            "H10",
            "eligible",
            "prior holder cancelled more than 24 h earlier",
            [
                (t(0, 0), *order("X")),
                (t(2, 0), "cancel", {"order": "X"}),
                (t(0, 0, hours=30), *order("Y")),
            ],
            policy="one",
            expect={"pay-Y": "AUTO:Y"},
        ),
        pay("Y", t(2, 0, hours=30), sms=t(2, 5, hours=30), receipt=t(2, 30, hours=30)),
    )
    add(
        Scenario(
            "H11",
            "eligible",
            "prior holder with receipt and pending review >24 h earlier",
            [
                (t(0, 0), *order("X")),
                (t(2, 0), "receipt", {"order": "X", "file": "r-X"}),
                (t(0, 0, hours=26), *order("Y")),
            ],
            policy="one",
            expect={"pay-Y": "AUTO:Y"},
        ),
        pay("Y", t(2, 0, hours=26), sms=t(2, 5, hours=26), receipt=t(2, 30, hours=26)),
    )
    add(
        Scenario(
            "H12",
            "eligible",
            "4 overlapping buyers all pay",
            [(t(0, 10 + 10 * i), *order(n)) for i, n in enumerate(names4)],
            expect={f"pay-{n}": f"AUTO:{n}" for n in names4},
        ),
        *[
            pay(n, t(2, 10 * i), sms=t(2, 10 * i + 4), receipt=t(2, 10 * i + 30))
            for i, n in enumerate(names4)
        ],
    )
    add(
        Scenario(
            "H13",
            "eligible",
            "10 overlapping buyers all pay",
            [(t(0, 5 + 5 * i), *order(n)) for i, n in enumerate(names10)],
            expect={f"pay-{n}": f"AUTO:{n}" for n in names10},
        ),
        *[
            pay(n, t(3, 6 * i), sms=t(3, 6 * i + 3), receipt=t(4, 6 * i))
            for i, n in enumerate(names10)
        ],
    )
    add(
        Scenario(
            "H14",
            "eligible",
            "deadline minute proven by SMS arriving before the deadline",
            [(t(0, 30), *order("X"))],
            expect={"pay-X": "AUTO:X"},
        ),
        pay("X", t(15, 5), sms=t(15, 12), receipt=t(15, 20)),
    )
    add(
        Scenario(
            "H15",
            "eligible",
            "fast payer in the minute after creation",
            [(t(0, 50), *order("X"))],
            expect={"pay-X": "AUTO:X"},
        ),
        pay("X", t(1, 5), sms=t(1, 9), receipt=t(1, 40)),
    )
    add(
        Scenario(
            "H16",
            "eligible",
            "two cards on SIM 1 and SIM 2",
            [(t(0, 10), *order("X")), (t(0, 20), *order("Y"))],
            policy="one",
            cards=2,
            expect={"pay-X": "AUTO:X", "pay-Y": "AUTO:Y"},
        ),
        pay("X", t(2, 0), sms=t(2, 5), receipt=t(2, 20)),
        pay("Y", t(2, 30), sms=t(2, 35), receipt=t(2, 50)),
    )
    add(
        Scenario(
            "H17",
            "eligible",
            "existing +5/+5/+15 policy: repeat sale next day",
            [(t(0, 0), *order("X")), (t(0, 20, days=1), *order("Y"))],
            policy="old",
            expect={"pay-X": "AUTO:X", "pay-Y": "AUTO:Y"},
        ),
        pay("X", t(1, 0), sms=t(1, 5), receipt=t(1, 30)),
        pay("Y", t(2, 0, days=1), sms=t(2, 5, days=1), receipt=t(2, 30, days=1)),
    )

    # ---------------- T: timing / attribution ambiguity (must stay manual) ----------------
    add(
        Scenario(
            "T01",
            "ambiguous",
            "transfer in the creation minute (bank minute starts before)",
            [(t(0, 30), *order("X"))],
            expect={"pay-X": "REVIEW"},
        ),
        pay("X", t(0, 45), sms=t(0, 50), receipt=t(1, 20)),
    )
    add(
        Scenario(
            "T02",
            "ambiguous",
            "unrelated pre-order transfer, SMS after creation (10:00:10/41)",
            [(t(0, 30), *order("X")), (t(1, 0), "receipt", {"order": "X", "file": "fake-X"})],
            transfers=[Transfer("stranger", None, t(0, 10), t(0, 41), amount_of="X")],
            expect={"stranger": "REVIEW"},
        )
    )
    add(
        Scenario(
            "T03",
            "ambiguous",
            "deadline minute, SMS after the deadline",
            [(t(0, 30), *order("X"))],
            expect={"pay-X": "REVIEW"},
        ),
        pay("X", t(15, 10), sms=t(15, 40), receipt=t(15, 25)),
    )
    add(
        Scenario(
            "T04",
            "ambiguous",
            "transfer 15 s after deadline in the deadline minute",
            [(t(0, 30), *order("X")), (t(15, 20), "receipt", {"order": "X", "file": "pre-X"})],
            transfers=[Transfer("late", "X", t(15, 45), t(15, 50))],
            expect={"late": "REVIEW"},
        )
    )
    add(
        Scenario(
            "T05",
            "ambiguous",
            "transfer a minute after deadline with an earlier receipt",
            [(t(0, 30), *order("X")), (t(14, 0), "receipt", {"order": "X", "file": "pre-X"})],
            transfers=[Transfer("late", "X", t(16, 30), t(16, 35))],
            expect={"late": "REVIEW"},
        )
    )
    add(
        Scenario(
            "T06",
            "ambiguous",
            "SMS after the SMS grace",
            [(t(0, 20), *order("X"))],
            expect={"pay-X": "REVIEW"},
        ),
        pay("X", t(10, 0), sms=t(40, 0), receipt=t(10, 30)),
    )
    add(
        Scenario(
            "T07",
            "ambiguous",
            "reuse at deadline: bank minute spans old and new owner",
            [(t(0, 20), *order("X")), (t(15, 50), *order("Y"))],
            policy="one",
            expect={"pay-Y": "REVIEW"},
        ),
        pay("Y", t(15, 55), sms=t(15, 58), receipt=t(16, 30)),
    )
    add(
        Scenario(
            "T08",
            "ambiguous",
            "Ali pays late, Reza holds the number with a fake receipt",
            [
                (t(0, 0), *order("Ali")),
                (t(16, 0), *order("Reza")),
                (t(17, 30), "receipt", {"order": "Reza", "file": "fake-Reza"}),
            ],
            policy="one",
            transfers=[Transfer("ali-late", "Ali", t(17, 0), t(17, 5))],
            expect={"ali-late": "REVIEW"},
        )
    )
    add(
        Scenario(
            "T09",
            "ambiguous",
            "Ali pays late and Reza pays genuinely (indistinguishable)",
            [(t(0, 0), *order("Ali")), (t(16, 0), *order("Reza"))],
            policy="one",
            transfers=[Transfer("ali-late", "Ali", t(17, 0), t(17, 5))],
            expect={"ali-late": "REVIEW", "pay-Reza": "REVIEW"},
        ),
        pay("Reza", t(17, 10), sms=t(17, 15), receipt=t(17, 40)),
    )
    add(
        Scenario(
            "T10",
            "ambiguous",
            "Ali pays 2 h after deadline (no claim), Reza fake receipt",
            [
                (t(0, 0), *order("Ali")),
                (t(0, 20, hours=2), *order("Reza")),
                (t(1, 30, hours=2), "receipt", {"order": "Reza", "file": "fake-Reza"}),
            ],
            policy="one",
            transfers=[Transfer("ali-late", "Ali", t(1, 0, hours=2), t(1, 5, hours=2))],
            expect={"ali-late": "REVIEW"},
        )
    )
    add(
        Scenario(
            "T11",
            "ambiguous",
            "Ali files a late claim, then pays into Reza's window",
            [
                (t(0, 0), *order("Ali")),
                (t(16, 0), "late_claim", {"order": "Ali"}),
                (t(16, 30), *order("Reza")),
                (t(17, 30), "receipt", {"order": "Reza", "file": "fake-Reza"}),
            ],
            policy="one",
            transfers=[Transfer("ali-late", "Ali", t(17, 0), t(17, 5))],
            expect={"ali-late": "REVIEW"},
        )
    )
    add(
        Scenario(
            "T12",
            "ambiguous",
            "SMS device offline",
            [(t(0, 20), *order("X"))],
            expect={"pay-X": "REVIEW"},
        ),
        pay("X", t(2, 0), sms=t(2, 5), receipt=t(2, 30)),
    )
    s[-1].device_offline = True
    add(
        Scenario(
            "T13",
            "ambiguous",
            "reused amount: prior unpaid holder saw it 3 h earlier",
            [(t(0, 0), *order("X")), (t(0, 0, hours=3), *order("Y"))],
            policy="one",
            expect={"pay-Y": "REVIEW"},
        ),
        pay("Y", t(2, 0, hours=3), sms=t(2, 5, hours=3), receipt=t(2, 30, hours=3)),
    )

    # ---------------- F: fraud / replay / invalid bank events ----------------
    add(
        Scenario(
            "F01",
            "fraud",
            "reused receipt bytes on a second buyer (receipt first)",
            [
                (t(0, 10), *order("X")),
                (t(0, 20), *order("Y")),
                (t(3, 20), "receipt", {"order": "Y", "file": "r-X"}),
            ],
            transfers=[Transfer("pay-Y", "Y", t(3, 0), t(3, 30))],
            expect={"pay-X": "AUTO:X", "pay-Y": "REVIEW"},
        ),
        pay("X", t(1, 0), sms=t(1, 5), receipt=t(1, 20)),
    )
    add(
        Scenario(
            "F02",
            "fraud",
            "reused receipt bytes on a second buyer (SMS first)",
            [
                (t(0, 10), *order("X")),
                (t(0, 20), *order("Y")),
                (t(3, 40), "receipt", {"order": "Y", "file": "r-X"}),
            ],
            transfers=[Transfer("pay-Y", "Y", t(3, 0), t(3, 5))],
            expect={"pay-X": "AUTO:X", "pay-Y": "REVIEW"},
        ),
        pay("X", t(1, 0), sms=t(1, 5), receipt=t(1, 20)),
    )
    add(
        Scenario(
            "F03",
            "fraud",
            "replayed SMS (same gateway message)",
            [(t(0, 10), *order("X"))],
            transfers=[Transfer("replay", "X", t(1, 0), t(2, 0), replay_of="pay-X")],
            expect={"pay-X": "AUTO:X", "replay": "REJECT"},
        ),
        pay("X", t(1, 0), sms=t(1, 5), receipt=t(1, 20)),
    )
    add(
        Scenario(
            "F04",
            "fraud",
            "duplicate SMS body with a new message id",
            [(t(0, 10), *order("X"))],
            transfers=[Transfer("dup", "X", t(1, 0), t(2, 0), same_body_of="pay-X")],
            expect={"pay-X": "AUTO:X", "dup": "REJECT"},
        ),
        pay("X", t(1, 0), sms=t(1, 5), receipt=t(1, 20)),
    )
    for sid, title, kw in (
        ("F05", "unmapped bank account", {"account": "0000999999999"}),
        ("F06", "unmapped SIM slot", {"sim": 2}),
        ("F07", "debit (withdrawal) message", {"kind": "debit"}),
        ("F08", "sender not on the allow-list", {"sender": "+989123456789"}),
        ("F09", "test sender (shadow namespace)", {"sender": TEST_SENDER}),
    ):
        add(
            Scenario(sid, "fraud", title, [(t(0, 10), *order("X"))], expect={"pay-X": "REJECT"}),
            pay("X", t(1, 0), sms=t(1, 5), receipt=t(1, 20), **kw),
        )
    add(
        Scenario(
            "F10",
            "fraud",
            "wrong amount (10 rial short)",
            [(t(0, 10), *order("X"))],
            expect={"pay-X": "REVIEW"},
        ),
        pay("X", t(1, 0), sms=t(1, 5), receipt=t(1, 20), delta=-10),
    )

    # ---------------- A: Admin decisions, stock and races ----------------
    add(
        Scenario(
            "A01",
            "decision",
            "manual accept of a review holding reused receipt bytes",
            [
                (t(0, 10), *order("X")),
                (t(0, 20), *order("Y")),
                (t(3, 0), "receipt", {"order": "Y", "file": "r-X"}),
                (t(40, 0), "decide", {"id": "accept-Y", "order": "Y", "action": "ACCEPT"}),
            ],
            expect={"pay-X": "AUTO:X"},
            checks=[("decision", "accept-Y", "conflict")],
        ),
        pay("X", t(1, 0), sms=t(1, 5), receipt=t(1, 20)),
    )
    add(
        Scenario(
            "A02",
            "decision",
            "two admins accept the same review at once",
            [
                (t(0, 10), *order("X")),
                (t(1, 0), "receipt", {"order": "X", "file": "r-X"}),
                (t(40, 0), "race", {"id": "race-X", "order": "X"}),
            ],
            checks=[("race_single_winner", "race-X"), ("settlements", "X", 1)],
        )
    )
    add(
        Scenario(
            "A03",
            "decision",
            "finite stock sold to another buyer after expiry",
            [
                (t(0, 0), *order("X")),
                (t(2, 0), "receipt", {"order": "X", "file": "r-X"}),
                (t(31, 0), *order("Z")),
                (t(40, 0), "decide", {"id": "accept-X", "order": "X", "action": "ACCEPT"}),
            ],
            stock=1,
            expect={"pay-Z": "AUTO:Z"},
            checks=[("decision", "accept-X", "conflict"), ("settlements", "X", 0)],
        ),
        pay("Z", t(32, 0), sms=t(32, 5), receipt=t(32, 20)),
    )
    add(
        Scenario(
            "A04",
            "decision",
            "stock disabled: late manual acceptance succeeds",
            [
                (t(0, 0), *order("X")),
                (t(2, 0), "receipt", {"order": "X", "file": "r-X"}),
                (t(40, 0), "decide", {"id": "accept-X", "order": "X", "action": "ACCEPT"}),
            ],
            checks=[("decision", "accept-X", "ok"), ("settlements", "X", 1)],
        )
    )
    add(
        Scenario(
            "A05",
            "decision",
            "no SMS: independently verified manual acceptance",
            [
                (t(0, 10), *order("X")),
                (t(1, 0), "receipt", {"order": "X", "file": "r-X"}),
                (t(20, 0), "decide", {"id": "accept-X", "order": "X", "action": "ACCEPT"}),
            ],
            checks=[("decision", "accept-X", "ok"), ("settlements", "X", 1)],
        )
    )
    add(
        Scenario(
            "A06",
            "decision",
            "second decision after another admin already decided",
            [
                (t(0, 10), *order("X")),
                (t(1, 0), "receipt", {"order": "X", "file": "r-X"}),
                (t(20, 0), "decide", {"id": "accept-X", "order": "X", "action": "ACCEPT"}),
                (
                    t(21, 0),
                    "decide",
                    {"id": "reject-X", "order": "X", "action": "REJECT", "actor": "second"},
                ),
            ],
            checks=[("decision", "accept-X", "ok"), ("decision", "reject-X", "conflict")],
        )
    )
    add(
        Scenario(
            "A07",
            "decision",
            "consumed SMS linked to an old review must not trap the admin",
            [
                (t(0, 0), *order("X")),
                (t(1, 0), "receipt", {"order": "X", "file": "r-X"}),
                (t(31, 0), *order("Y")),
                (
                    t(45, 0),
                    "decide",
                    {"id": "accept-Y", "order": "Y", "action": "ACCEPT", "sms": "pay-Y"},
                ),
                (t(46, 0), "decide", {"id": "accept-X", "order": "X", "action": "ACCEPT"}),
            ],
            policy="one",
            expect={"pay-Y": "REVIEW"},
            checks=[("decision", "accept-Y", "ok"), ("decision", "accept-X", "ok")],
        ),
        pay("Y", t(32, 0), sms=t(32, 5), receipt=t(32, 20)),
    )

    # ---------------- S: history scaling (bounded work per SMS) ----------------
    for sid, n in (("S01", 0), ("S02", 50), ("S03", 150)):
        start = n * 2 * M + D + H
        add(
            Scenario(
                sid,
                "scale",
                f"fresh payment after {n} historical sales on the card",
                [(start + 20, *order("X"))],
                history=n,
                expect={"pay-X": "AUTO:X"},
            ),
            pay("X", start + 2 * M, sms=start + 2 * M + 5, receipt=start + 2 * M + 30),
        )
    return s


SCENARIOS = _scenarios()
BY_ID = {sc.id: sc for sc in SCENARIOS}


# ================================== runner ==================================


def luhn_card(prefix: str) -> str:
    digits = [int(c) for c in prefix]
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 0:
            digit *= 2
            digit -= 9 if digit > 9 else 0
        total += digit
    return prefix + str((10 - total % 10) % 10)


class Clock:
    """Virtual time for the whole system under test.

    The benchmark database defines ``public.clock_timestamp()``, ``now()`` and
    ``statement_timestamp()`` reading ``bench_clock`` (see ``BENCH_DATABASE_SQL``), and its
    search_path puts ``public`` before ``pg_catalog``. Defaults, triggers and every Python
    ``SELECT clock_timestamp()`` therefore read the scenario clock; no application code is patched.
    """

    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self.value: datetime | None = None
        with engine.connect() as connection:
            if (
                connection.execute(text("SELECT to_regclass('public.bench_clock')")).scalar()
                is None
            ):
                raise RuntimeError("Prepare the benchmark database with BENCH_DATABASE_SQL first")

    def set(self, value: datetime | None) -> None:
        self.value = value
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE bench_clock SET value = :v WHERE id = 1"), {"v": value})


BENCH_DATABASE_SQL = """
CREATE TABLE public.bench_clock (id int PRIMARY KEY CHECK (id = 1), value timestamptz);
INSERT INTO public.bench_clock VALUES (1, NULL);
CREATE FUNCTION public.clock_timestamp() RETURNS timestamptz LANGUAGE sql VOLATILE AS
  $$ SELECT COALESCE((SELECT value FROM public.bench_clock WHERE id = 1),
                     pg_catalog.clock_timestamp()) $$;
CREATE FUNCTION public.statement_timestamp() RETURNS timestamptz LANGUAGE sql VOLATILE AS
  $$ SELECT COALESCE((SELECT value FROM public.bench_clock WHERE id = 1),
                     pg_catalog.statement_timestamp()) $$;
CREATE FUNCTION public.now() RETURNS timestamptz LANGUAGE sql VOLATILE AS
  $$ SELECT COALESCE((SELECT value FROM public.bench_clock WHERE id = 1), pg_catalog.now()) $$;
ALTER DATABASE {database} SET search_path = public, pg_catalog;
"""


@dataclass
class Live:
    name: str
    actor: Any
    attempt_id: UUID | None = None
    order_id: UUID | None = None
    topup_id: UUID | None = None
    token: str | None = None


class Runner:
    def __init__(
        self, engine: Any, setup: Any, data: Any, owner: Any, monkeypatch: Any, scenario: Scenario
    ) -> None:
        self.engine, self.setup, self.data, self.owner = engine, setup, data, owner
        self.sc = scenario
        self.clock = Clock(engine)
        self.clock.set(None)
        # Starts after every fixture row (real time) and only moves forward.
        self.base = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(minutes=2)
        self.lives: dict[str, Live] = {}
        self.in_history = False
        self.obs: dict[str, Any] = {
            "id": scenario.id,
            "group": scenario.group,
            "title": scenario.title,
            "fixture_version": FIXTURE_VERSION,
            "policy": scenario.policy,
            "quotes": {},
            "transfers": {},
            "decisions": {},
            "policy_results": {},
            "errors": [],
            "receipts": {},
            "claims": {},
            "ticks": 0,
        }
        self.events: dict[str, UUID] = {}
        self.raw: dict[str, bytes] = {}
        self.cards: dict[UUID, tuple[int, str]] = {}
        self.telegram = 70_000
        self.statements = 0
        event.listen(engine, "before_cursor_execute", self._count)
        from flexvpn import payments

        if hasattr(payments, "QUOTE_RANDOM"):
            seed = SEED + sum(map(ord, scenario.id))
            monkeypatch.setattr(payments, "QUOTE_RANDOM", random.Random(seed))

    def _count(self, *args: Any) -> None:
        self.statements += 1

    def at(self, offset: float) -> datetime:
        value = self.base + timedelta(seconds=offset)
        if value != self.clock.value:
            self.clock.set(value)
        return value

    def availability(self, session: Session, order_id: UUID) -> Any:
        from flexvpn.models import ServiceOrder
        from flexvpn.paid_checkout import VerifiedAvailability, selected

        order = session.get(ServiceOrder, order_id)
        return VerifiedAvailability(selected(session, order), self.clock.value)

    # -------------------------- environment --------------------------
    def prepare(self) -> None:
        from pydantic import SecretStr

        from flexvpn.payment_config import (
            PaymentPolicyInput,
            TransferDetails,
            create_destination,
            publish_policy,
            store_transfer_details,
        )
        from flexvpn.sms_config import (
            configure_parser,
            configure_sender,
            map_destination,
            save_device,
            store_signing_key,
        )

        owner = self.owner.principal
        key_file = store_signing_key(self.setup.files, SecretStr(KEY.decode()))
        with Session(self.engine) as session, session.begin():
            publish_policy(session, owner, PaymentPolicyInput(**POLICIES[self.sc.policy]))
            self.device = save_device(
                session,
                owner,
                external_id="synthetic-device",
                label="Bench phone",
                signing_key_file_id=key_file,
            )
            configure_parser(session, owner, self.setup.bank, parser_key="mellat")
            configure_parser(session, owner, self.setup.bank, parser_key="mellat", mode="AUTO")
            configure_sender(session, owner, sender=SENDER, bank_id=self.setup.bank, is_test=False)
            configure_sender(
                session, owner, sender=TEST_SENDER, bank_id=self.setup.bank, is_test=True
            )
            map_destination(
                session,
                owner,
                destination_id=self.setup.destination,
                device_id=self.device,
                sim_number=1,
                account=SecretStr(ACCOUNTS[1]),
            )
            self.cards[self.setup.destination] = (1, ACCOUNTS[1])
        if self.sc.cards == 2:
            details = store_transfer_details(
                self.setup.files,
                TransferDetails(
                    recipient_name="Second Recipient",
                    number=SecretStr(luhn_card("603799000000002")),
                ),
            )
            with Session(self.engine) as session, session.begin():
                second = create_destination(
                    session,
                    owner,
                    bank_id=self.setup.bank,
                    kind="card",
                    details_file_id=details,
                    files=self.setup.files,
                    priority=1,
                )
                map_destination(
                    session,
                    owner,
                    destination_id=second,
                    device_id=self.device,
                    sim_number=2,
                    account=SecretStr(ACCOUNTS[2]),
                )
                self.cards[second] = (2, ACCOUNTS[2])
        if self.sc.topups:
            from flexvpn.customer_controls import WalletConfiguration, save_configuration

            with Session(self.engine) as session, session.begin():
                save_configuration(
                    session,
                    owner,
                    key=str(uuid4()),
                    data=WalletConfiguration(
                        topup_enabled=True, topup_min_rial=100_000, topup_max_rial=50_000_000
                    ),
                )
        if self.sc.stock is not None:
            from flexvpn.inventory import InventoryInput, configure

            with Session(self.engine) as session, session.begin():
                configure(
                    session,
                    owner,
                    self.data.product_id,
                    key=str(uuid4()),
                    data=InventoryInput(enabled=True, add_units=self.sc.stock),
                )

    def healthy(self, session: Session, when: datetime) -> None:
        offline = self.sc.device_offline
        beat = when - timedelta(hours=2) if offline else when - timedelta(seconds=5)
        session.execute(
            text("UPDATE sms_devices SET last_heartbeat_at = :beat, ping_status = 'pass'"),
            {"beat": beat},
        )

    # ----------------------------- actions -----------------------------
    def customer(self, session: Session) -> Any:
        from flexvpn.identity import VerifiedCustomerPrincipal, link_telegram_identity
        from flexvpn.wallet import ensure_wallets

        self.telegram += 1
        user = link_telegram_identity(session, telegram_id=self.telegram).user_id
        ensure_wallets(session, user)
        return VerifiedCustomerPrincipal(user)

    def credit(self, session: Session, actor: Any, amount: int) -> None:
        from flexvpn.ledger import LineInput, create_entry, post_entry
        from flexvpn.wallet import ensure_wallets

        cash = next(
            w.account_id for w in ensure_wallets(session, actor.user_id) if w.source == "cash"
        )
        entry = create_entry(
            session,
            description="Synthetic wallet funding",
            lines=[
                LineInput(account_id=self.data.asset, side="debit", amount_rials=amount),
                LineInput(account_id=cash, side="credit", amount_rials=amount),
            ],
        )
        post_entry(session, entry.id)

    def do_order(self, offset: float, p: dict[str, Any]) -> None:
        from paid_fixtures import create_order

        from flexvpn import orders, payments
        from flexvpn.models import CustomerPaymentSession, PaymentAttempt

        when = self.at(offset)
        name = p["name"]
        record: dict[str, Any] = {"ok": False, "at": offset}
        try:
            with Session(self.engine) as session, session.begin():
                self.healthy(session, when)
                actor = self.customer(session)
                live = Live(name, actor)
                if p.get("topup_rial"):
                    from flexvpn import customer_wallet

                    topup = customer_wallet.create_topup(
                        session, actor, key=str(uuid4()), amount_rial=p["topup_rial"]
                    )
                    live.topup_id = topup.id
                    attempt_id = customer_wallet.create_topup_attempt(
                        session, actor, topup.id, key=str(uuid4())
                    )
                    attempt = session.get(PaymentAttempt, attempt_id)
                else:
                    if p.get("wallet_rial"):
                        self.credit(session, actor, p["wallet_rial"])
                    created = create_order(
                        session,
                        actor,
                        key=str(uuid4()),
                        data=orders.OrderInput(
                            product_id=self.data.product_id, beneficiary_user_id=actor.user_id
                        ),
                    )
                    live.order_id = created.id
                    orders.reserve_funding(
                        session,
                        actor,
                        created.id,
                        key=str(uuid4()),
                        mode="cash",
                        use_wallet=bool(p.get("wallet_rial")),
                        verification=self.availability(session, created.id),
                    )
                    view = payments.create_attempt(
                        session,
                        actor,
                        created.id,
                        key=str(uuid4()),
                        verification=self.availability(session, created.id),
                    )
                    attempt = session.scalar(
                        select(PaymentAttempt).where(
                            PaymentAttempt.public_token == view.public_token
                        )
                    )
                assert attempt is not None
                live.attempt_id, live.token = attempt.id, attempt.public_token
                if p.get("engaged", True):
                    session.add(
                        CustomerPaymentSession(
                            user_id=actor.user_id,
                            order_id=attempt.order_id,
                            attempt_id=attempt.id,
                            credential_digest=secrets.token_hex(32),
                            init_data_digest=secrets.token_hex(32),
                            created_at=when + timedelta(seconds=5),
                            expires_at=when + timedelta(seconds=605),
                        )
                    )
                record.update(
                    ok=True,
                    amount=attempt.expected_amount_rial,
                    uplift=attempt.uplift_rial,
                    base=attempt.base_remainder_rial,
                    destination=str(attempt.destination_id),
                    deadline=(attempt.deadline - self.base).total_seconds(),
                )
                self.lives[name] = live
        except Exception as exc:  # noqa: BLE001 - recorded as the observed outcome
            record["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        self.obs["quotes"][name] = record
        if record["ok"] and self.sc.maintenance and not self.in_history:
            deadline = record["deadline"]
            self.push(deadline + 30, "tick", {})
            self.push(deadline + GRACE + 30, "tick", {})

    def do_receipt(self, offset: float, p: dict[str, Any]) -> None:
        from flexvpn import payments

        live = self.lives.get(p["order"])
        if live is None:
            self.obs["receipts"][p["order"]] = "no_order"
            return
        self.at(offset)
        # PNG since new receipts are images only (spec §4.5, 2026-11-01); equal `file` names
        # still give byte-identical receipts, which is all the reuse scenarios depend on.
        content = b"\x89PNG\r\n\x1a\n" + p["file"].encode()
        try:
            payments.submit_receipt(
                self.engine,
                self.setup.files,
                live.actor,
                live.token,
                key=str(uuid4()),
                source=io.BytesIO(content),
                content_type="image/png",
            )
            self.obs["receipts"][p["order"]] = "ok"
        except Exception as exc:  # noqa: BLE001
            self.obs["receipts"][p["order"]] = f"{type(exc).__name__}"
            return
        ok, seconds, statements = self.worker(offset + 1, "payment.reevaluate", live.attempt_id)
        self.obs.setdefault("reevaluate", {})[p["order"]] = {
            "processed": ok,
            "ms": round(seconds * 1000, 2),
            "statements": statements,
        }

    def worker(self, offset: float, kind: str, ref: UUID | None) -> None:
        from flexvpn.payment_matching import process_event, reevaluate_attempt

        when = self.at(offset)
        started, before = time.perf_counter(), self.statements
        try:
            if kind == "sms.process":
                with Session(self.engine) as session, session.begin():
                    self.healthy(session, when)
                process_event(self.engine, self.setup.files, ref)
            else:
                with Session(self.engine) as session, session.begin():
                    self.healthy(session, when)
                    reevaluate_attempt(session, ref)
            ok = True
        except Exception as exc:  # noqa: BLE001 - an unhandled worker failure is a finding
            ok = False
            self.obs["errors"].append(
                {"where": kind, "at": offset, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            )
        return ok, time.perf_counter() - started, self.statements - before  # type: ignore[return-value]

    def body(self, tr: Transfer, amount: int) -> str:
        local = jdatetime.datetime.fromgregorian(
            datetime=(self.base + timedelta(seconds=tr.tau)).astimezone(ZoneInfo("Asia/Tehran"))
        )
        account = tr.account or self.account_for(tr)
        verb = "برداشت" if tr.kind == "debit" else "واریز"
        return (
            f"حساب{account}\n{verb}{amount:,}\nمانده9,999,999,999\n"
            f"{local.year % 100:02}/{local.month:02}/{local.day:02}-"
            f"{local.hour:02}:{local.minute:02}"
        )

    def account_for(self, tr: Transfer) -> str:
        live = self.lives.get(tr.amount_of or tr.owner or "")
        dest = self.obs["quotes"].get(live.name, {}).get("destination") if live else None
        if dest is not None:
            return self.cards[UUID(dest)][1]
        return ACCOUNTS[1]

    def sim_for(self, tr: Transfer) -> int:
        if tr.sim is not None:
            return tr.sim
        live = self.lives.get(tr.amount_of or tr.owner or "")
        dest = self.obs["quotes"].get(live.name, {}).get("destination") if live else None
        return self.cards[UUID(dest)][0] if dest else 1

    def raw_event(self, tr: Transfer, message: str, when: datetime) -> bytes:
        return json.dumps(
            {
                "id": str(uuid4()),
                "webhookId": "bench",
                "deviceId": "synthetic-device",
                "event": "sms:received",
                "payload": {
                    "messageId": str(uuid4()),
                    "sender": tr.sender,
                    "phoneNumber": tr.sender,
                    "recipient": None,
                    "simNumber": self.sim_for(tr),
                    "message": message,
                    "receivedAt": when.isoformat(),
                },
            },
            ensure_ascii=False,
        ).encode()

    def do_sms(self, offset: float, tr: Transfer) -> None:
        from flexvpn.sms_gateway import ingest

        record: dict[str, Any] = {"owner": tr.owner, "tau": tr.tau, "sms": tr.sms}
        self.obs["transfers"][tr.id] = record
        source = tr.amount_of or tr.owner
        quote = self.obs["quotes"].get(source or "", {})
        if tr.replay_of:
            raw = self.raw[tr.replay_of]
        else:
            if not quote.get("ok"):
                record["outcome"] = "NO_ORDER"
                return
            when = self.at(offset)
            if tr.same_body_of:
                previous = json.loads(self.raw[tr.same_body_of])
                raw = self.raw_event(tr, previous["payload"]["message"], when)
            else:
                raw = self.raw_event(tr, self.body(tr, quote["amount"] + tr.delta), when)
        self.raw[tr.id] = raw
        stamp = str(int(self.at(offset).timestamp()))
        signature = hmac.new(KEY, raw + stamp.encode(), hashlib.sha256).hexdigest()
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
        if identity in self.events.values():
            record["outcome"] = "DEDUPLICATED"
            record["event"] = str(identity)
            self.events[tr.id] = identity
            return
        self.events[tr.id] = identity
        record["event"] = str(identity)
        ok, seconds, statements = self.worker(offset + 1, "sms.process", identity)
        record.update(processed=ok, ms=round(seconds * 1000, 2), statements=statements)

    def do_tick(self, offset: float) -> None:
        from flexvpn.payment_matching import maintenance

        when = self.at(offset)
        self.obs["ticks"] += 1
        try:
            with Session(self.engine) as session, session.begin():
                self.healthy(session, when)
                maintenance(session)
        except Exception as exc:  # noqa: BLE001
            self.obs["errors"].append(
                {
                    "where": "maintenance",
                    "at": offset,
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                }
            )

    def review_id(self, name: str) -> UUID | None:
        from flexvpn.models import PaymentReview

        live = self.lives.get(name)
        if live is None:
            return None
        with Session(self.engine) as session:
            return session.scalar(
                select(PaymentReview.id).where(PaymentReview.attempt_id == live.attempt_id)
            )

    def decide(self, offset: float, p: dict[str, Any]) -> str:
        from flexvpn.models import PaymentAttempt
        from flexvpn.payment_review import DecisionInput, decide_review

        self.at(offset)
        review = self.review_id(p["order"])
        if review is None:
            return "no_review"
        live = self.lives[p["order"]]
        with Session(self.engine) as session:
            expected = session.get(PaymentAttempt, live.attempt_id).expected_amount_rial
        values: dict[str, Any] = {"action": p["action"], "note": "Bench: bank statement checked"}
        if p["action"] == "ACCEPT":
            values["actual_amount_rial"] = expected
        if p.get("sms"):
            values["sms_event_id"] = self.events.get(p["sms"])
        try:
            with Session(self.engine) as session, session.begin():
                decide_review(
                    session,
                    self.owner.principal,
                    review,
                    DecisionInput(**values),
                    key=p.get("key") or str(uuid4()),
                )
            return "ok"
        except ValueError as exc:
            code = getattr(exc, "code", None)
            return f"conflict:{code or str(exc)[:80]}"
        except Exception as exc:  # noqa: BLE001 - an unhandled decision failure is HTTP 500
            return f"error500:{type(exc).__name__}"

    def do_race(self, offset: float, p: dict[str, Any]) -> None:
        barrier = threading.Barrier(2)
        results: list[str] = []

        def one() -> None:
            barrier.wait()
            results.append(self.decide(offset, {"order": p["order"], "action": "ACCEPT"}))

        threads = [threading.Thread(target=one) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.obs["decisions"][p["id"]] = sorted(results)

    def do_cancel(self, offset: float, p: dict[str, Any]) -> None:
        from flexvpn import orders

        self.at(offset)
        live = self.lives[p["order"]]
        with Session(self.engine) as session, session.begin():
            orders.close_order(session, live.actor, live.order_id, key=str(uuid4()))

    def do_late_claim(self, offset: float, p: dict[str, Any]) -> None:
        from flexvpn import payments

        self.at(offset)
        live = self.lives[p["order"]]
        try:
            with Session(self.engine) as session, session.begin():
                payments.create_late_claim(session, live.actor, live.token, key=str(uuid4()))
            self.obs["claims"][p["order"]] = "ok"
        except Exception as exc:  # noqa: BLE001
            self.obs["claims"][p["order"]] = type(exc).__name__

    def do_policy(self, offset: float, p: dict[str, Any]) -> None:
        from flexvpn.payment_config import PaymentPolicyInput, publish_policy

        self.at(offset)
        try:
            with Session(self.engine) as session, session.begin():
                publish_policy(
                    session, self.owner.principal, PaymentPolicyInput(**POLICIES[p["name"]])
                )
            self.obs["policy_results"][p["name"]] = "published"
        except Exception as exc:  # noqa: BLE001 - a refused policy is the expected outcome
            self.obs["policy_results"][p["name"]] = f"refused:{type(exc).__name__}"

    def do_history(self, count: int) -> None:
        """Historical genuine sales on the same card, two minutes apart (no worker ticks)."""
        self.in_history = True
        for index in range(count):
            start = index * 2 * M
            name = f"hist{index}"
            self.do_order(start, {"name": name})
            self.do_receipt(start + 50, {"order": name, "file": f"r-{name}"})
            tr = Transfer(f"hist-{index}", name, start + 40, start + 45)
            self.do_sms(start + 45, tr)
            self.obs["transfers"].pop(tr.id, None)
            self.events.pop(tr.id, None)
        self.obs["quotes"] = {
            k: v for k, v in self.obs["quotes"].items() if not k.startswith("hist")
        }
        self.obs["errors"] = [e for e in self.obs["errors"] if e.get("at", 0) >= count * 2 * M]
        self.obs["history"] = count
        self.obs.pop("reevaluate", None)
        self.in_history = False

    # ------------------------------ loop ------------------------------
    def push(self, offset: float, kind: str, payload: Any) -> None:
        self._seq += 1
        heapq.heappush(self._queue, (offset, self._order[kind], self._seq, kind, payload))

    _order = {
        "policy": 0,
        "tick": 1,
        "order": 2,
        "cancel": 3,
        "late_claim": 3,
        "sms": 4,
        "receipt": 5,
        "decide": 6,
        "race": 6,
    }

    def run(self) -> dict[str, Any]:
        self._queue: list[Any] = []
        self._seq = 0
        self.prepare()
        if self.sc.history:
            self.do_history(self.sc.history)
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
            elif kind == "race":
                self.do_race(offset, payload)
            elif kind == "cancel":
                self.do_cancel(offset, payload)
            elif kind == "late_claim":
                self.do_late_claim(offset, payload)
            elif kind == "policy":
                self.do_policy(offset, payload)
        # One worker retry for every failed SMS job: still failing = stuck.
        stuck = 0
        last = max([0.0, *[e["at"] for e in self.obs["errors"]]])
        for tr_id, record in self.obs["transfers"].items():
            if record.get("processed") is False:
                ok, _, _ = self.worker(last + 120, "sms.process", self.events[tr_id])
                stuck += not ok
        self.obs["stuck_jobs"] = stuck
        self.collect()
        event.remove(self.engine, "before_cursor_execute", self._count)
        self.clock.set(None)
        return self.obs

    def collect(self) -> None:
        from flexvpn.models import (
            AcceptedPayment,
            PaymentAllocation,
            PaymentReview,
            SmsEvidenceConsumption,
            SmsProcessing,
        )

        names = {live.attempt_id: name for name, live in self.lives.items()}
        with Session(self.engine) as session:
            for tr_id, identity in self.events.items():
                record = self.obs["transfers"][tr_id]
                if "outcome" in record and record["outcome"] in ("DEDUPLICATED",):
                    continue
                claim = session.get(SmsEvidenceConsumption, identity)
                processing = session.get(SmsProcessing, identity)
                record["reasons"] = list(processing.reasons) if processing else []
                record["processing"] = processing.outcome if processing else "UNPROCESSED"
                if claim:
                    payment = session.get(AcceptedPayment, claim.payment_id)
                    review = session.get(PaymentReview, payment.review_id)
                    name = names.get(review.attempt_id, "?")
                    record["outcome"] = f"{payment.provenance}:{name}"
                    record["settled_deadline"] = self.obs["quotes"].get(name, {}).get("deadline")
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
                review = session.scalar(
                    select(PaymentReview).where(PaymentReview.attempt_id == live.attempt_id)
                )
                if review is not None:
                    self.obs.setdefault("reviews", {})[name] = {
                        "decision": review.decision,
                        "reasons": list(review.reasons),
                    }
            self.obs["settlements"] = settlements
            end = self.clock.value

            def scalar(sql: str, **params: Any) -> int:
                return int(session.execute(text(sql), params).scalar() or 0)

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
                    "SELECT count(*) FROM payment_attempts WHERE uplift_rial > :cap", cap=CAP_RIAL
                ),
                "held_rows_past_deadline": scalar(
                    "SELECT count(*) FROM amount_reservations r JOIN payment_attempts a ON "
                    "a.id = r.attempt_id WHERE r.status = 'held' AND a.deadline <= :end",
                    end=end,
                ),
                "inventory_oversold": scalar(
                    "SELECT count(*) FROM product_inventory WHERE available < 0 OR reserved < 0"
                ),
            }


def run_scenario(
    engine: Any, setup: Any, data: Any, owner: Any, monkeypatch: Any, scenario_id: str
) -> dict[str, Any]:
    runner = Runner(engine, setup, data, owner, monkeypatch, BY_ID[scenario_id])
    try:
        return runner.run()
    except Exception:  # noqa: BLE001 - a harness crash is reported, never hidden
        runner.obs["harness_error"] = traceback.format_exc()[-1500:]
        runner.clock.set(None)
        return runner.obs
