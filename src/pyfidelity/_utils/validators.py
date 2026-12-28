"""Checks of the values callers pass, which return each in the form the library uses."""

# The validators check their input's type at runtime for callers without a type
# checker, so checks their annotations already promise are deliberate here.
# pyright: reportUnnecessaryIsInstance=false, reportUnnecessaryComparison=false

import re
from decimal import Decimal, InvalidOperation

from pyfidelity._redaction import mask_account
from pyfidelity.exceptions import ValidationError

MAX_SYMBOL_LENGTH = 10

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
        The number, with every digit given. "NaN" and "Infinity" are read as such, so check
        `is_finite()`.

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


def validate_symbol(symbol: str) -> str:
    """Check a stock symbol and put it in the form Fidelity uses.

    Args:
        symbol: The symbol, in any case. Surrounding spaces are ignored.

    Returns:
        The symbol in upper case, without surrounding spaces.

    Raises:
        ValidationError: If `symbol` isn't a string of 1 to 10 letters, digits, dots and
            hyphens.
    """
    if not symbol or not isinstance(symbol, str):
        raise ValidationError("Symbol must be a non-empty string")

    # Clean and normalize
    symbol = symbol.strip().upper()

    # Basic validation - alphanumeric characters, dots, and hyphens
    if not re.match(r"^[A-Z0-9.-]+$", symbol):
        raise ValidationError(f"Symbol may hold only letters, digits, dots and hyphens: {symbol}")

    # Length check (most symbols are 1-5 characters, but some can be longer)
    if len(symbol) < 1 or len(symbol) > MAX_SYMBOL_LENGTH:
        raise ValidationError(f"Symbol length must be between 1 and 10 characters: {symbol}")

    return symbol


def validate_account_number(account_number: str) -> str:
    """Check a Fidelity account number and put it in the form pyfidelity compares.

    Args:
        account_number: The number, in any case. Spaces and dashes are ignored.

    Returns:
        The number in upper case, without spaces and dashes.

    Raises:
        ValidationError: If `account_number` isn't a string of 6 to 9 digits, with or without
            one letter in front.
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
        raise ValidationError(
            "Account number must be 6 to 9 digits, with or without one letter in front: "
            f"{mask_account(account_number)}"
        )

    return account_number


def validate_quantity(quantity: int | float | str | Decimal) -> Decimal:
    """Check a number of shares and return it as a Decimal.

    How many decimals an order may have is for Fidelity's trade ticket to say, so any
    number of them passes.

    Args:
        quantity: The number of shares, above 0 and at most 1,000,000. In a string, a comma
            may only separate thousands: "1,000.5" is accepted, "1,5" and "0,500" are not.

    Returns:
        The quantity, never rounded.

    Raises:
        ValidationError: If `quantity` isn't a finite number, isn't positive or is
            above 1,000,000.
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
        raise ValidationError("Quantity must be at most 1,000,000")

    return decimal_quantity


def validate_price(price: int | float | str | Decimal) -> Decimal:
    """Check a price in dollars and return it as a Decimal.

    How many decimals an order may have is for Fidelity's trade ticket to say, so any
    number of them passes.

    Args:
        price: The price, above 0 and at most 100,000. A string may have one "$" in front,
            and a comma may only separate thousands: "$1,000.50" is accepted, "1,5" and
            "0,500" are not.

    Returns:
        The price, never rounded.

    Raises:
        ValidationError: If `price` isn't a finite number, isn't positive or is above
            100,000.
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
        raise ValidationError("Price must be positive")

    # Check for reasonable upper bound
    if decimal_price > Decimal(100000):
        raise ValidationError("Price must be at most 100,000")

    return decimal_price


def validate_non_empty_string(value: str, *, field_name: str = "Field") -> str:
    """Check that a string holds more than white space.

    Args:
        value: The string to check.
        field_name: What the error calls the value.

    Returns:
        The string without surrounding white space.

    Raises:
        ValidationError: If `value` isn't a string, is empty or holds only white space.
    """
    if not value or not isinstance(value, str):
        raise ValidationError(f"{field_name} must be a non-empty string")

    stripped = value.strip()
    if not stripped:
        raise ValidationError(f"{field_name} cannot be empty or whitespace only")

    return stripped
