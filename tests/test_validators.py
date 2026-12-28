"""Unit tests for the quantity and price validators: which strings are numbers, that
decimals are neither limited nor rounded, and non-finite numbers.

NaN fails every ordering comparison with decimal.InvalidOperation, so a validator
must reject it before comparing; Infinity must not pass as a valid number.
"""

from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

import pytest

from pyfidelity._utils.validators import (
    read_number,
    validate_price,
    validate_quantity,
    validate_symbol,
)
from pyfidelity.exceptions import ValidationError

pytestmark = pytest.mark.unit


VALIDATORS: list[Callable[[Any], Decimal]] = [
    validate_quantity,
    validate_price,
]


@pytest.mark.parametrize("validator", VALIDATORS)
@pytest.mark.parametrize("nan", ["nan", "NaN", "sNaN", Decimal("NaN"), float("nan")])
def test_nan_raises_validation_error(
    validator: Callable[[Any], Decimal], nan: str | float | Decimal
) -> None:
    with pytest.raises(ValidationError):
        validator(nan)


@pytest.mark.parametrize("validator", VALIDATORS)
@pytest.mark.parametrize("infinity", ["Infinity", "inf", Decimal("Infinity"), float("inf")])
def test_infinity_raises_validation_error(
    validator: Callable[[Any], Decimal], infinity: str | float | Decimal
) -> None:
    with pytest.raises(ValidationError):
        validator(infinity)


@pytest.mark.parametrize("validator", VALIDATORS)
@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("10", "10"),
        ("10.5", "10.5"),
        (".5", "0.5"),
        (" 1,000 ", "1000"),
        ("1,000.5", "1000.5"),
        ("1,500", "1500"),
        ("+1,000", "1000"),
        ("1,000.", "1000"),
        ("1e3", "1000"),
    ],
)
def test_a_string_is_read_as_the_number_it_denotes(
    validator: Callable[[Any], Decimal], text: str, number: str
) -> None:
    assert validator(text) == Decimal(number)


@pytest.mark.parametrize("validator", VALIDATORS)
@pytest.mark.parametrize(
    "text",
    [
        "1,5",
        "0,5",
        "12,34",
        "1,0,0",
        "1.000,5",
        "1,0000",
        ",100",
        "1,000,",
        "0,500",
        "01,000",
        "1$5",
        "$$5",
        "1_5",
        "1 000",
        "1,000e1",
        "1,000.5,0",
        "5$",
        "-$5",
        "",
    ],
)
def test_a_string_that_is_not_one_number_is_refused(
    validator: Callable[[Any], Decimal], text: str
) -> None:
    with pytest.raises(ValidationError, match=r"Invalid (quantity|price) format"):
        validator(text)


@pytest.mark.parametrize(
    ("text", "number"), [("$1,000.50", "1000.50"), ("$ 5", "5"), ("$ 1,000", "1000")]
)
def test_a_dollar_sign_may_stand_before_a_price_only(text: str, number: str) -> None:
    assert validate_price(text) == Decimal(number)
    with pytest.raises(ValidationError, match="Invalid quantity format"):
        validate_quantity(text)


def test_a_million_is_a_quantity_and_above_the_highest_price() -> None:
    assert validate_quantity("1,000,000") == Decimal(1000000)
    with pytest.raises(ValidationError, match="at most 100,000"):
        validate_price("1,000,000")


@pytest.mark.parametrize(
    ("validator", "highest", "message"),
    [
        (validate_quantity, "1000000", "Quantity must be at most 1,000,000"),
        (validate_price, "100000", "Price must be at most 100,000"),
    ],
)
def test_the_highest_quantity_and_price_pass_and_anything_above_is_refused(
    validator: Callable[[Any], Decimal], highest: str, message: str
) -> None:
    assert validator(highest) == Decimal(highest)
    with pytest.raises(ValidationError, match=f"^{message}$"):
        validator(f"{highest}.01")


def test_a_symbol_of_ten_characters_passes_and_a_longer_one_is_refused() -> None:
    assert validate_symbol("ABCDEFGHIJ") == "ABCDEFGHIJ"
    with pytest.raises(
        ValidationError, match=r"^Symbol length must be between 1 and 10 characters: ABCDEFGHIJK$"
    ):
        validate_symbol("ABCDEFGHIJK")


def test_read_number_has_no_bounds_and_takes_a_dollar_sign_only_when_told() -> None:
    assert read_number("1,000,000") == Decimal(1000000)
    assert read_number("$1,000,000", dollar_sign=True) == Decimal(1000000)
    with pytest.raises(InvalidOperation):
        read_number("$5")


@pytest.mark.parametrize("validator", VALIDATORS)
@pytest.mark.parametrize(
    "number",
    [Decimal("1.5000000"), "1.5000000", Decimal("1.5" + "0" * 40)],
    ids=["decimal", "string", "forty-zeros"],
)
def test_trailing_zeros_are_kept(
    validator: Callable[[Any], Decimal], number: str | Decimal
) -> None:
    # As text, since Decimal("1.5") equals Decimal("1.5000000").
    assert str(validator(number)) == str(number)


def test_a_whole_price_with_trailing_zeros_is_valid() -> None:
    assert validate_price(Decimal("1.00000")) == Decimal(1)


@pytest.mark.parametrize("validator", VALIDATORS)
@pytest.mark.parametrize(
    "number",
    # The last has more digits than the decimal context keeps.
    ["0.1234", "0.12345", "0.123456", "0.1234567", "1." + "0" * 34 + "1"],
)
def test_any_number_of_decimals_is_accepted_unrounded(
    validator: Callable[[Any], Decimal], number: str
) -> None:
    assert str(validator(Decimal(number))) == number
