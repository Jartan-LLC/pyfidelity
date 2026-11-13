"""Validation utilities for Fidelity API.

Provides input validation functions for common data types used throughout
the API.
"""

# The validators check their input's type at runtime for callers without a type
# checker, so checks their annotations already promise are deliberate here.
# pyright: reportUnnecessaryIsInstance=false, reportUnnecessaryComparison=false

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from pyfidelity.exceptions import ValidationError, mask_account
from pyfidelity.models import OrderAction, OrderType

MAX_SYMBOL_LENGTH = 10
MAX_QUANTITY_DECIMALS = 6  # fractional shares
MAX_PRICE_DECIMALS = 4
MAX_PERCENTAGE = 100
US_PHONE_DIGITS = 10
US_PHONE_DIGITS_WITH_COUNTRY_CODE = 11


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


def validate_order_action(action: OrderAction | str) -> OrderAction:
    """Validate order action."""
    if isinstance(action, OrderAction):
        return action

    if isinstance(action, str):
        if action.strip().upper() == "BUY":
            return OrderAction.BUY
        if action.strip().upper() == "SELL":
            return OrderAction.SELL

    raise ValidationError(f"Invalid order action: {action}")


def validate_order_type(order_type: OrderType | str) -> OrderType:
    """Validate order type."""
    if isinstance(order_type, OrderType):
        return order_type

    if isinstance(order_type, str):
        if order_type.strip().upper() == "MARKET":
            return OrderType.MARKET
        if order_type.strip().upper() == "LIMIT":
            return OrderType.LIMIT

    raise ValidationError(f"Invalid order type: {order_type}")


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


def validate_percentage(percentage: int | float | str | Decimal) -> Decimal:
    """Validate and normalize a percentage value.

    Args:
        percentage: Percentage to validate (can be 0-100 or 0-1 format)

    Returns:
        Normalized percentage as Decimal (0-100 format)

    Raises:
        ValidationError: If percentage is invalid
    """
    if percentage is None:
        raise ValidationError("Percentage cannot be None")

    try:
        # Convert to Decimal
        if isinstance(percentage, str):
            # Remove common formatting
            clean_percentage = percentage.replace("%", "").replace(",", "").strip()
            decimal_percentage = Decimal(clean_percentage)
        else:
            decimal_percentage = Decimal(str(percentage))
    except (InvalidOperation, ValueError) as e:
        raise ValidationError(f"Invalid percentage format: {percentage}") from e
    _require_finite(decimal_percentage, "Percentage")

    # Auto-detect format and normalize to 0-100
    if 0 <= decimal_percentage <= 1:
        # Assume 0-1 format, convert to 0-100
        decimal_percentage = decimal_percentage * 100
    elif 0 <= decimal_percentage <= MAX_PERCENTAGE:
        # Already in 0-100 format
        pass
    else:
        raise ValidationError("Percentage must be between 0-100 or 0-1")

    return decimal_percentage


def validate_email(email: str) -> str:
    """Validate an email address.

    Args:
        email: Email address to validate

    Returns:
        Normalized email (lowercase, stripped)

    Raises:
        ValidationError: If email is invalid
    """
    if not email or not isinstance(email, str):
        raise ValidationError("Email must be a non-empty string")

    # Clean and normalize
    email = email.strip().lower()

    # Basic email validation
    email_pattern = r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
    if not re.match(email_pattern, email):
        raise ValidationError(f"Invalid email format: {email}")

    return email


def validate_phone_number(phone: str) -> str:
    """Validate and normalize a phone number.

    Args:
        phone: Phone number to validate

    Returns:
        Normalized phone number (digits only)

    Raises:
        ValidationError: If phone number is invalid
    """
    if not phone or not isinstance(phone, str):
        raise ValidationError("Phone number must be a non-empty string")

    # Extract digits only
    digits = re.sub(r"\D", "", phone)

    # US phone numbers should have 10 digits (with optional country code)
    if len(digits) == US_PHONE_DIGITS:
        # Standard US number
        pass
    elif len(digits) == US_PHONE_DIGITS_WITH_COUNTRY_CODE and digits.startswith("1"):
        # US number with country code
        digits = digits[1:]
    else:
        raise ValidationError(f"Invalid phone number format: {phone}")

    return digits


def validate_date_string(date_str: str, format_str: str = "%Y-%m-%d") -> str:
    """Validate a date string format.

    Args:
        date_str: Date string to validate
        format_str: Expected date format

    Returns:
        Original date string if valid

    Raises:
        ValidationError: If date format is invalid
    """
    if not date_str or not isinstance(date_str, str):
        raise ValidationError("Date must be a non-empty string")

    try:
        # Only checks the format; the parsed value is discarded.
        datetime.strptime(date_str, format_str)  # noqa: DTZ007
        return date_str
    except ValueError as e:
        raise ValidationError(
            f"Invalid date format: {date_str}. Expected format: {format_str}"
        ) from e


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


def validate_positive_number(
    value: int | float | str | Decimal, field_name: str = "Value"
) -> Decimal:
    """Validate that a number is positive.

    Args:
        value: Number to validate
        field_name: Name of the field for error messages

    Returns:
        Decimal representation of the number

    Raises:
        ValidationError: If number is not positive
    """
    if value is None:
        raise ValidationError(f"{field_name} cannot be None")

    try:
        if isinstance(value, str):
            clean_value = value.replace(",", "").strip()
            decimal_value = Decimal(clean_value)
        else:
            decimal_value = Decimal(str(value))
    except (InvalidOperation, ValueError) as e:
        raise ValidationError(f"Invalid {field_name.lower()} format: {value}") from e
    _require_finite(decimal_value, field_name)

    if decimal_value <= 0:
        raise ValidationError(f"{field_name} must be positive")

    return decimal_value


def validate_range(
    value: int | float | str | Decimal,
    min_value: int | float | Decimal | None = None,
    max_value: int | float | Decimal | None = None,
    field_name: str = "Value",
) -> Decimal:
    """Validate that a number is within a specified range.

    Args:
        value: Number to validate
        min_value: Minimum allowed value (inclusive)
        max_value: Maximum allowed value (inclusive)
        field_name: Name of the field for error messages

    Returns:
        Decimal representation of the number

    Raises:
        ValidationError: If number is outside the range
    """
    if value is None:
        raise ValidationError(f"{field_name} cannot be None")

    try:
        if isinstance(value, str):
            clean_value = value.replace(",", "").strip()
            decimal_value = Decimal(clean_value)
        else:
            decimal_value = Decimal(str(value))
    except (InvalidOperation, ValueError) as e:
        raise ValidationError(f"Invalid {field_name.lower()} format: {value}") from e
    _require_finite(decimal_value, field_name)

    if min_value is not None:
        min_decimal = Decimal(str(min_value))
        if decimal_value < min_decimal:
            raise ValidationError(f"{field_name} must be at least {min_decimal}")

    if max_value is not None:
        max_decimal = Decimal(str(max_value))
        if decimal_value > max_decimal:
            raise ValidationError(f"{field_name} must be at most {max_decimal}")

    return decimal_value
