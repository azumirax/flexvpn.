from datetime import UTC, datetime

import pytest

from flexvpn.bank_parsers import StructuredProfile, normalize, parse, sender_identity

MELLAT = "حساب0000123456789\nواریز10,000,000\nمانده14,524,547\n05/07/08-19:23"
TEJARAT = (
    "*بانک تجارت*\nحساب: 0000123456789\nواریز: 20,000,000 ریال\nاز طريق: همراه بانک\nماند"
    "ه: 161,952,094 ریال\n1405/07/08\n22:59"
)


@pytest.mark.parametrize("sender", ["+9815560001", "Bank Mellat"])
@pytest.mark.parametrize("amount", ["10,000,000", "1,000,000,000"])
def test_verified_mellat(sender, amount):
    result = parse("mellat", 1, MELLAT.replace("10,000,000", amount), sender)
    assert result.category == "CREDIT"
    assert result.amount_rial == int(amount.replace(",", ""))
    assert result.amount_rial != 14524547
    assert result.account == "0000123456789"
    assert result.bank_at == datetime(2026, 9, 30, 15, 53, tzinfo=UTC)
    assert result.unit_provenance == "mellat.v1.verified_implicit_rial"
    assert result.bank_reference is None


@pytest.mark.parametrize("channel", ["همراه بانک", "شتاب"])
def test_verified_tejarat(channel):
    result = parse("tejarat", 1, TEJARAT.replace("همراه بانک", channel), "TejaratBank")
    assert result.category == "CREDIT" and result.amount_rial == 20000000
    assert result.amount_rial != 161952094
    assert result.channel == channel and result.account == "0000123456789"
    assert result.bank_at == datetime(2026, 9, 30, 19, 29, tzinfo=UTC)
    assert result.unit_provenance == "tejarat.v1.explicit_rial"


@pytest.mark.parametrize("key,body", [("mellat", MELLAT), ("tejarat", TEJARAT)])
@pytest.mark.parametrize("digits", ["۰۱۲۳۴۵۶۷۸۹", "٠١٢٣٤٥٦٧٨٩", "0123456789"])
@pytest.mark.parametrize("comma", [",", "٬", "،"])
def test_unicode_normalization(key, body, digits, comma):
    normal = parse(key, 1, body, "sender")
    localized = body.translate(str.maketrans("0123456789", digits)).replace(",", comma)
    localized = "\u200f" + localized.replace("\n", "\r\n") + "\n"
    assert parse(key, 1, localized, "sender") == normal


@pytest.mark.parametrize("key,body", [("mellat", MELLAT), ("tejarat", TEJARAT)])
@pytest.mark.parametrize(
    "change",
    [
        lambda s: "\n".join(s.splitlines()[1:]),
        lambda s: s + "\nextra",
        lambda s: s.replace("/07/08", "/13/08"),
        lambda s: s.replace("/07/08", "/07/31"),
        lambda s: s.replace("000,000", "00,000"),
        lambda s: (
            s.replace("ریال", "تومان")
            if "ریال" in s
            else s.replace("10,000,000", "10,000,000 تومان")
        ),
    ],
)
def test_unknown_never_infers_money(key, body, change):
    result = parse(key, 1, change(body), "sender")
    assert result.category == "UNKNOWN" and result.amount_rial is None


def test_version_and_structured_parser_are_bounded():
    assert parse("new_bank", 1, MELLAT, "x").category == "UNKNOWN"
    assert parse("mellat", 2, MELLAT, "x").category == "UNKNOWN"
    profile = StructuredProfile(
        template="حساب{account}\nواریز{amount} تومان\n{date}\n{time}", unit="TOMAN"
    )
    result = parse(
        "structured", 1, "حساب0000123456\nواریز1,234 تومان\n1405/07/08\n22:59", "x", profile=profile
    )
    assert result.amount_rial == 12340
    with pytest.raises(ValueError):
        StructuredProfile(template="(?P<amount>.*)", unit="RIAL")
    assert sender_identity(" Bank   Mellat ") == "bank mellat"
    assert normalize("واريز") == "واریز"


@pytest.mark.parametrize("value", ["0", "-100", "1.5", "9223372036854775808"])
def test_money_invalid(value):
    assert parse("mellat", 1, MELLAT.replace("10,000,000", value), "x").category == "UNKNOWN"


@pytest.mark.parametrize(
    "body,category",
    [
        ("برداشت 1,200,000\nحساب 0000123456789\nمانده 9,000,000", "DEBIT"),
        ("خرید 450,000 ریال از پایانه\nمانده 9,000,000", "PURCHASE"),
        ("رمز پویا خرید: 123456\nمعتبر تا 2 دقیقه", "OTP"),
        ("موجودی حساب 0000123456789: 9,000,000 ریال", "BALANCE"),
        ("حساب0000123456789\nواریز 10,000,000 تغییر قالب\nمانده 1", "UNKNOWN"),
    ],
)
def test_non_deposit_sms_is_named_not_counted_as_format_change(body, category):
    """A debit, purchase, one-time password or balance message is not a changed deposit format
    (no parser drift); a deposit wording the template no longer reads stays UNKNOWN."""
    result = parse("mellat", 1, body, "Bank Mellat")
    assert result.category == category and result.amount_rial is None


@pytest.mark.parametrize("key,body", [("mellat", MELLAT), ("tejarat", TEJARAT)])
@pytest.mark.parametrize(
    "word,category", [("برداشت", "DEBIT"), ("خرید", "PURCHASE"), ("رمز", "OTP")]
)
def test_debit_purchase_and_password_never_infer_money(key, body, word, category):
    result = parse(key, 1, body.replace("واریز", word), "sender")
    assert result.category == category and result.amount_rial is None
    assert result.reason == "NOT_A_CREDIT"
