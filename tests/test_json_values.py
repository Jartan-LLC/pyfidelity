"""Unit tests for reading values out of Fidelity's parsed JSON."""

from decimal import Decimal

import pytest

from pyfidelity._utils._json_values import at_least_two_places

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("amount", "padded"),
    [
        ("1234.5", "1234.50"),
        ("7", "7.00"),
        ("0", "0.00"),
        ("0.0123", "0.0123"),
        ("12.345678901234567890", "12.345678901234567890"),
        ("-500.2", "-500.20"),
        ("-7", "-7.00"),
        ("1E+2", "100.00"),
        ("1E+30", "1000000000000000000000000000000.00"),
        ("NaN", "NaN"),
        ("Infinity", "Infinity"),
        ("-Infinity", "-Infinity"),
    ],
)
def test_amounts_get_at_least_two_decimal_places_and_are_never_rounded(amount: str, padded: str):
    """Padding adds trailing zeros up to cents and leaves an amount with more places as
    it is, past the decimal context's 28-digit precision too."""
    assert str(at_least_two_places(Decimal(amount))) == padded
