"""Money helpers: integer minor units only, so the ledger never rounds."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

# Minor-unit exponent per currency. Extend as demos need it.
CURRENCY_EXPONENT: dict[str, int] = {
    "SAR": 2,
    "AED": 2,
    "USD": 2,
    "EUR": 2,
    "EGP": 2,
    "KWD": 3,
    "BHD": 3,
}


class MoneyError(ValueError):
    """The amount or currency is not a valid money value."""


def exponent_for(currency: str) -> int:
    try:
        return CURRENCY_EXPONENT[currency.upper()]
    except KeyError as exc:
        raise MoneyError(f"Unsupported currency {currency!r}") from exc


def to_minor(amount: Any, currency: str) -> int:
    """Convert a decimal amount (int, str, Decimal, float) to minor units.

    Rejects booleans, non-finite values, zero, negatives and more decimal places
    than the currency allows. A float is read through ``str`` so 0.1 stays 0.1.
    """
    if isinstance(amount, bool) or amount is None:
        raise MoneyError("Amount must be a number")
    try:
        value = Decimal(str(amount))
    except InvalidOperation as exc:
        raise MoneyError(f"Amount {amount!r} is not a number") from exc
    if not value.is_finite():
        raise MoneyError("Amount must be finite")
    if value <= 0:
        raise MoneyError("Amount must be greater than zero")
    scale = Decimal(10) ** exponent_for(currency)
    minor = value * scale
    if minor != minor.to_integral_value():
        raise MoneyError(
            f"Amount {amount!r} has more decimals than {currency.upper()} allows"
        )
    return int(minor)


def from_minor(minor: int, currency: str) -> Decimal:
    return Decimal(minor) / (Decimal(10) ** exponent_for(currency))


def format_money(minor: int, currency: str) -> str:
    exp = exponent_for(currency)
    return f"{currency.upper()} {from_minor(minor, currency):,.{exp}f}"
