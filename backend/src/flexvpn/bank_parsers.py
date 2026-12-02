"""Versioned, anchored bank formats. Original evidence always remains private and unchanged."""

import re
import unicodedata
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo

import jdatetime
from pydantic import BaseModel, ConfigDict, Field, model_validator

_EASTERN = "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩"
ASCII_DIGITS = str.maketrans(_EASTERN, "0123456789" * 2)
DIGITS = str.maketrans(_EASTERN + "يك٬،", "0123456789" * 2 + "یک,,")


def ascii_digits(text: str) -> str:
    """The one conversion of Persian and Arabic digits to ASCII for every numeric input."""
    return text.translate(ASCII_DIGITS)


NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)"
TOKENS = {
    "account": r"[0-9]{6,34}",
    "amount": NUMBER,
    "balance": NUMBER,
    "date": r"[0-9]{4}/[0-9]{2}/[0-9]{2}",
    "time": r"[0-9]{2}:[0-9]{2}",
    "channel": r"[^\n]{1,80}",
}


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFC", value).translate(DIGITS)
    value = re.sub("[\u200b-\u200f\ufeff]", "", value)
    return "\n".join(" ".join(line.split()) for line in value.strip().splitlines())


def sender_identity(value: str) -> str:
    return " ".join(normalize(value).split()).casefold()


class StructuredProfile(BaseModel):
    """An explicit credit template, never administrator-supplied executable regex."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    template: str = Field(min_length=1, max_length=1000)
    unit: Literal["RIAL", "TOMAN"]

    @model_validator(mode="after")
    def validate_template(self) -> "StructuredProfile":
        names = re.findall(r"\{([^{}]+)\}", self.template)
        if (
            len(names) != len(set(names))
            or not {"account", "amount", "date", "time"} <= set(names)
            or not set(names) <= TOKENS.keys()
            or "واریز" not in normalize(self.template)
            or any(word in normalize(self.template) for word in ("برداشت", "خرید", "رمز"))
        ):
            raise ValueError("Explicit credit template with unique required fields needed")
        return self


class Interpretation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    parser_key: str
    parser_version: int
    bank_identity: str
    sender: str
    category: Literal["CREDIT", "DEBIT", "PURCHASE", "OTP", "BALANCE", "UNKNOWN"] = "UNKNOWN"
    reason: str = "UNSUPPORTED_SMS_FORMAT"
    amount_rial: int | None = None
    unit_provenance: str | None = None
    account: str | None = None
    bank_at: datetime | None = None
    bank_local: str | None = None
    bank_reference: str | None = None
    channel: str | None = None


# A message that is plainly not a deposit (checked in this order: a one-time password often names
# a purchase). It never settles anything and is not counted as a changed bank format.
NON_CREDIT = (
    ("OTP", ("رمز", "کد تایید", "کد تأیید")),
    ("PURCHASE", ("خرید",)),
    ("DEBIT", ("برداشت",)),
)


def _non_credit(body: str) -> str | None:
    text = normalize(body)
    for category, words in NON_CREDIT:
        if any(word in text for word in words):
            return category
    # A deposit wording that no longer matches the template stays UNKNOWN (a format change).
    if "واریز" not in text and any(word in text for word in ("مانده", "موجودی")):
        return "BALANCE"
    return None


def _not_credit(result: Interpretation, body: str) -> Interpretation:
    category = _non_credit(body)
    if category is None:
        return result
    return result.model_copy(update={"category": category, "reason": "NOT_A_CREDIT"})


def _timestamp(date: str, time: str) -> datetime:
    year, month, day = map(int, date.split("/"))
    if year < 100:
        year += 1400
    if not 1400 <= year <= 1499:
        raise ValueError("Unsupported bank year")
    hour, minute = map(int, time.split(":"))
    gregorian = jdatetime.date(year, month, day).togregorian()
    return datetime(
        gregorian.year, gregorian.month, gregorian.day, hour, minute, tzinfo=ZoneInfo("Asia/Tehran")
    ).astimezone(UTC)


def parse(
    key: str, version: int, body: str, sender: str, *, profile: StructuredProfile | None = None
) -> Interpretation:
    result = Interpretation(
        parser_key=key, parser_version=version, bank_identity=key, sender=sender_identity(sender)
    )
    if version != 1 or len(body) > 8192:
        return result
    unit = "RIAL"
    if key == "mellat":
        pattern = (
            rf"حساب *(?P<account>[0-9]{{6,34}})\nواریز *(?P<amount>{NUMBER})\n"
            rf"مانده *(?P<balance>{NUMBER})\n(?P<date>[0-9]{{2}}/[0-9]{{2}}/[0-9]{{2}})"
            r"-(?P<time>[0-9]{2}:[0-9]{2})"
        )
        provenance = "mellat.v1.verified_implicit_rial"
    elif key == "tejarat":
        pattern = (
            rf"\*بانک تجارت\*\nحساب: *(?P<account>[0-9]{{6,34}})\n"
            rf"واریز: *(?P<amount>{NUMBER}) ریال\nاز طریق: *(?P<channel>همراه بانک|شتاب)\n"
            rf"مانده: *(?P<balance>{NUMBER}) ریال\n"
            r"(?P<date>[0-9]{4}/[0-9]{2}/[0-9]{2})\n(?P<time>[0-9]{2}:[0-9]{2})"
        )
        provenance = "tejarat.v1.explicit_rial"
    elif key == "structured" and profile is not None:
        profile = StructuredProfile.model_validate(profile)
        pattern = re.escape(normalize(profile.template))
        for name, token in TOKENS.items():
            pattern = pattern.replace(re.escape("{" + name + "}"), f"(?P<{name}>{token})")
        unit, provenance = profile.unit, "structured.v1.configured_" + profile.unit.lower()
    else:
        return result
    match = re.fullmatch(pattern, normalize(body))
    if match is None:
        return _not_credit(result, body)
    fields = match.groupdict()
    try:
        amount = int(fields["amount"].replace(",", "")) * (10 if unit == "TOMAN" else 1)
        bank_at = _timestamp(fields["date"], fields["time"])
        if not 0 < amount <= 2**63 - 1:
            return result
    except (ValueError, OverflowError):
        return result
    return result.model_copy(
        update={
            "category": "CREDIT",
            "reason": "VERIFIED_CREDIT",
            "amount_rial": amount,
            "account": fields["account"],
            "bank_at": bank_at,
            "bank_local": fields["date"] + " " + fields["time"],
            "unit_provenance": provenance,
            "channel": fields.get("channel"),
        }
    )
