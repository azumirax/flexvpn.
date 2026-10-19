"""Traffic units (P5-U01). Entitlements are always integer bytes; units only label them.

PasarGuard v5.4.1 (dashboard `utils/formatByte.ts`, `app/utils/system.py:readable_size`) shows
and enters data limits with base 1024 under the label "GB". A commercial "gig" sold from P5
Part 3 on is therefore one GiB, so a 30-gig plan is exactly 30 in the panel. Versions and
orders published before keep their decimal 10^9 unit and every byte they promised.
"""

DECIMAL_GB = 1_000_000_000
GIB = 1_073_741_824
MIB = 1_048_576
UNITS = (DECIMAL_GB, GIB)
# Unit of every newly published product version.
NEW_UNIT = GIB


def cost_rial(traffic_bytes: int, cost_per_unit_rial: int, unit_bytes: int) -> int:
    """Cost of `traffic_bytes` at a per-unit cost, rounded half up to a whole rial (exact)."""
    if unit_bytes not in UNITS:
        raise ValueError("Unknown traffic unit")
    return (traffic_bytes * cost_per_unit_rial + unit_bytes // 2) // unit_bytes


def gib_text(value: int) -> str:
    """Binary amount with up to two decimals, Latin digits: 32212254720 -> "30"."""
    hundredths = (value * 100 + GIB // 2) // GIB
    whole, fraction = divmod(hundredths, 100)
    return f"{whole}.{fraction:02d}".rstrip("0").rstrip(".") if fraction else str(whole)


def mib_text(value: int) -> str:
    return str((value + MIB // 2) // MIB)
