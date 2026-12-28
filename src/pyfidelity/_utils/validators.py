"""Validation utilities for Fidelity API.

Provides input validation functions for common data types used throughout
the API.
"""

# The validators check their input's type at runtime for callers without a type
# checker, so checks their annotations already promise are deliberate here.
# pyright: reportUnnecessaryIsInstance=false, reportUnnecessaryComparison=false

import re
from decimal import Decimal, InvalidOperation

from pyfidelity._redaction import mask_account
from pyfidelity.exceptions import ValidationError

MAX_SYMBOL_LENGTH = 10
MAX_QUANTITY_DECIMALS = 6  # fractional shares
MAX_PRICE_DECIMALS = 4


def _require_finite(value: Decimal, name: str) -> None:
    """Raise ValidationError for NaN or Infinity.

    NaN fails every ordering comparison with decimal.InvalidOperation, so this
    runs before a validator compares the value.
    """
    if not value.is_finite():
        raise ValidationError(f"{name} must be a finite number")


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
        quantity: Quantity to validate

    Returns:
        Normalized quantity as Decimal

    Raises:
        ValidationError: If quantity is invalid
    """
    if quantity is None:
        raise ValidationError("Quantity cannot be None")

    try:
        # Convert to Decimal for precise arithmetic
        if isinstance(quantity, str):
            # Remove common formatting
            clean_quantity = quantity.replace(",", "").strip()
            decimal_quantity = Decimal(clean_quantity)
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
    exponent = decimal_quantity.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -MAX_QUANTITY_DECIMALS:
        raise ValidationError("Quantity has too many decimal places (max 6)")

    return decimal_quantity


def validate_price(price: int | float | str | Decimal) -> Decimal:
    """Validate and normalize a price value.

    Args:
        price: Price to validate

    Returns:
        Normalized price as Decimal

    Raises:
        ValidationError: If price is invalid
    """
    if price is None:
        raise ValidationError("Price cannot be None")

    try:
        # Convert to Decimal for precise arithmetic
        if isinstance(price, str):
            # Remove common formatting
            clean_price = price.replace("$", "").replace(",", "").strip()
            decimal_price = Decimal(clean_price)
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
    exponent = decimal_price.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -MAX_PRICE_DECIMALS:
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
