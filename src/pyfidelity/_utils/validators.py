"""Validation utilities for Fidelity API.

Provides input validation functions for common data types used throughout
the API.
"""

# The validators check their input's type at runtime for callers without a type
# checker, so checks their annotations already promise are deliberate here.
# pyright: reportUnnecessaryIsInstance=false, reportUnnecessaryComparison=false

import re
from decimal import Decimal, InvalidOperation
from itertools import takewhile
from typing import cast

from pyfidelity._redaction import mask_account
from pyfidelity.exceptions import ValidationError

MAX_SYMBOL_LENGTH = 10
MAX_QUANTITY_DECIMALS = 6  # fractional shares
MAX_PRICE_DECIMALS = 4

# No group follows a leading zero: "0,500" is more likely a half than 500.
_GROUPED_THOUSANDS = re.compile(r"[+-]?[1-9][0-9]{0,2}(,[0-9]{3})+(\.[0-9]*)?")


def _require_finite(value: Decimal, name: str) -> None:
    """Raise ValidationError for NaN or Infinity.

    NaN fails every ordering comparison with decimal.InvalidOperation, so this
    runs before a validator compares the value.
    """
    if not value.is_finite():
        raise ValidationError(f"{name} must be a finite number")


def read_number(text: str, *, dollar_sign: bool = False) -> Decimal:
    """Read a string that is, as a whole, one number.

    >>> read_number(" 1,000.5 ")
    Decimal('1000.5')

    Args:
        text: The number. A comma may only separate thousands, and surrounding spaces are
            ignored.
        dollar_sign: Whether one "$" may stand in front.

    Returns:
        The number, with every digit given.

    Raises:
        InvalidOperation: If the string isn't one number.
    """
    number = text.strip()
    if dollar_sign:
        number = number.removeprefix("$").lstrip()
    if _GROUPED_THOUSANDS.fullmatch(number):
        number = number.replace(",", "")
    # Decimal() refuses any other comma, but ignores underscores.
    if "_" in number:
        raise InvalidOperation(f"not a number: {text!r}")
    return Decimal(number)


def _decimal_places(value: Decimal) -> int:
    """Count a finite, non-zero number's decimals without its trailing zeros.

    Counted on the digits, as Decimal.normalize() rounds to the context's precision.
    """
    _, digits, exponent = value.as_tuple()
    trailing_zeros = sum(1 for _ in takewhile(lambda digit: digit == 0, reversed(digits)))
    # The exponent is a letter only for NaN and Infinity.
    return max(0, -cast("int", exponent) - trailing_zeros)


def validate_symbol(symbol: str) -> str:
    """Validate and normalize a stock symbol.

    Args:
        symbol: Stock symbol to validate

    Returns:
        Normalized symbol (uppercase, stripped)

    Raises:
        ValidationError: If symbol is invalid
    """
    if not symbol or not isinstance(symbol, str):
        raise ValidationError("Symbol must be a non-empty string")

    # Clean and normalize
    symbol = symbol.strip().upper()

    # Basic validation - alphanumeric characters, dots, and hyphens
    if not re.match(r"^[A-Z0-9.-]+$", symbol):
        raise ValidationError(f"Invalid symbol format: {symbol}")

    # Length check (most symbols are 1-5 characters, but some can be longer)
    if len(symbol) < 1 or len(symbol) > MAX_SYMBOL_LENGTH:
        raise ValidationError(f"Symbol length must be between 1 and 10 characters: {symbol}")

    return symbol


def validate_account_number(account_number: str) -> str:
    """Validate and normalize a Fidelity account number.

    Args:
        account_number: Account number to validate

    Returns:
        Normalized account number (uppercase, stripped)

    Raises:
        ValidationError: If account number is invalid
    """
    if not account_number or not isinstance(account_number, str):
        raise ValidationError("Account number must be a non-empty string")

    # Clean and normalize
    account_number = account_number.strip().upper()

    # Remove common formatting characters
    account_number = account_number.replace("-", "").replace(" ", "")

    # Fidelity account numbers typically start with a letter (often Z) followed by digits
    # or are all digits, and are usually 6-10 characters long
    if not re.match(r"^[A-Z]?\d{6,9}$", account_number):
        raise ValidationError(f"Invalid account number format: {mask_account(account_number)}")

    return account_number


def validate_quantity(quantity: int | float | str | Decimal) -> Decimal:
    """Validate and normalize a quantity value.

    Args:
        quantity: Quantity to validate. In a string, a comma may only separate
            thousands: "1,000.5" is accepted, "1,5" and "0,500" are not.

    Returns:
        The quantity as a Decimal, never rounded

    Raises:
        ValidationError: If quantity isn't a number, isn't positive, is above
            1,000,000 or has more than 6 decimals, trailing zeros not counted
    """
    if quantity is None:
        raise ValidationError("Quantity cannot be None")

    try:
        # Convert to Decimal for precise arithmetic
        if isinstance(quantity, str):
            decimal_quantity = read_number(quantity)
        else:
            decimal_quantity = Decimal(str(quantity))
    except (InvalidOperation, ValueError) as e:
        raise ValidationError(f"Invalid quantity format: {quantity}") from e
    _require_finite(decimal_quantity, "Quantity")

    # Validate range
    if decimal_quantity <= 0:
        raise ValidationError("Quantity must be positive")

    # Check for reasonable upper bound (prevent obvious errors)
    if decimal_quantity > Decimal(1000000):
        raise ValidationError("Quantity exceeds maximum allowed value")

    # Check decimal places (most brokers allow up to 6 decimal places for fractional shares)
    if _decimal_places(decimal_quantity) > MAX_QUANTITY_DECIMALS:
        raise ValidationError("Quantity has too many decimal places (max 6)")

    return decimal_quantity


def validate_price(price: int | float | str | Decimal) -> Decimal:
    """Validate and normalize a price value.

    Args:
        price: Price to validate. A string may have one "$" in front, and a comma may
            only separate thousands: "$1,000.50" is accepted, "1,5" and "0,500" are not.

    Returns:
        The price as a Decimal, never rounded

    Raises:
        ValidationError: If price isn't a number, isn't positive, is above 100,000 or
            has more than 4 decimals, trailing zeros not counted
    """
    if price is None:
        raise ValidationError("Price cannot be None")

    try:
        # Convert to Decimal for precise arithmetic
        if isinstance(price, str):
            decimal_price = read_number(price, dollar_sign=True)
        else:
            decimal_price = Decimal(str(price))
    except (InvalidOperation, ValueError) as e:
        raise ValidationError(f"Invalid price format: {price}") from e
    _require_finite(decimal_price, "Price")

    # Validate range
    if decimal_price <= 0:
        raise ValidationError("Price cannot be negative or 0")

    # Check for reasonable upper bound
    if decimal_price > Decimal(100000):
        raise ValidationError("Price exceeds maximum allowed value")

    # Check decimal places (prices typically have 2-4 decimal places)
    if _decimal_places(decimal_price) > MAX_PRICE_DECIMALS:
        raise ValidationError("Price has too many decimal places (max 4)")

    return decimal_price


def validate_non_empty_string(value: str, field_name: str = "Field") -> str:
    """Validate that a string is non-empty.

    Args:
        value: String to validate
        field_name: Name of the field for error messages

    Returns:
        Stripped string

    Raises:
        ValidationError: If string is empty or None
    """
    if not value or not isinstance(value, str):
        raise ValidationError(f"{field_name} must be a non-empty string")

    stripped = value.strip()
    if not stripped:
        raise ValidationError(f"{field_name} cannot be empty or whitespace only")

    return stripped
