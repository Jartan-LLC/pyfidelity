"""Values read from Fidelity's parsed JSON: objects that may be another type, and amounts."""

from decimal import Decimal
from typing import cast

_CENTS_EXPONENT = -2


def at_least_two_places(amount: Decimal) -> Decimal:
    """Return `amount` with at least two decimal places, never rounding one that has more.

    Fidelity's JSON drops the trailing zeros its pages show (1234.5 for $1,234.50);
    padding makes an amount read from JSON print as the page shows it. NaN and Infinity
    come back unchanged.

    >>> at_least_two_places(Decimal("1234.5"))
    Decimal('1234.50')
    >>> at_least_two_places(Decimal(7))
    Decimal('7.00')
    >>> at_least_two_places(Decimal("0.0123"))
    Decimal('0.0123')
    >>> at_least_two_places(Decimal("-500.2"))
    Decimal('-500.20')
    """
    sign, digits, exponent = amount.as_tuple()
    if not isinstance(exponent, int) or exponent <= _CENTS_EXPONENT:  # non-finite, or has cents
        return amount
    # Built from its digits, not quantize(), which raises past the context's precision.
    padding = (0,) * (exponent - _CENTS_EXPONENT)
    return Decimal((sign, digits + padding, _CENTS_EXPONENT))


def object_or_empty(value: object) -> dict[str, object]:
    """Return `value` as a JSON object, or an empty one if it is not an object.

    >>> object_or_empty({"a": 1})
    {'a': 1}
    >>> object_or_empty(None)
    {}
    """
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}
