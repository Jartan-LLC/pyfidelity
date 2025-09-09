"""
Fidelity API v2 - Modern async library for Fidelity trading automation.

This library provides an asynchronous interface for:
- Authentication with 2FA support
- Account management and holdings
- Trading operations (buy/sell orders)
"""

from .async_client import FidelityAsyncClient
from .exceptions import (
    FidelityAPIError,
    AuthenticationError,
    TwoFactorAuthError,
    AppNotificationRequiredError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    SessionValidationError,
    LoginRateLimitError,
    InvalidCredentialsError,
    SessionStateError,
    TradingError,
    InsufficientFundsError,
    InvalidOrderError,
    AccountRestrictedError,
    PositionNotOwnedError,
    ConflictingOrderError,
    OrderExecutionError,
    AccountError,
    AccountNotFoundError,
    AccountAccessError,
    NetworkError,
    FidelityConnectionError,
    ValidationError,
    ConfigurationError,
    BrowserError,
    PageLoadError,
    ElementNotFoundError,
    ElementNotClickableError,
    ElementNotFillableError,
    ElementNotSelectableError,
    BrowserNotOpenError,
    BrowserAlreadyOpenError,
)
from .models.account import Account, AccountType
from .models.order import Order, OrderType, OrderAction
from .models.position import Position, PositionType
from .models.session import SessionData
from .utils.logging import get_logger
from .utils.validators import (
    validate_symbol,
    validate_account_number,
    validate_quantity,
    validate_order_action,
    validate_order_type,
    validate_price,
    validate_percentage,
    validate_email,
    validate_phone_number,
    validate_date_string,
    validate_non_empty_string,
    validate_positive_number,
    validate_range,
)

# Aliases for convenience
AsyncFidelityClient = FidelityAsyncClient  # Alternative name

__version__ = "2.0.0"
__author__ = "Fidelity API Contributors"

__all__ = [
    # Clients
    "FidelityAsyncClient",
    "AsyncFidelityClient",  # Alternative async name
    # Exceptions
    "FidelityAPIError",
    "AuthenticationError",
    "TwoFactorAuthError",
    "AppNotificationRequiredError",
    "SMSCodeRequiredError",
    "TOTPCodeRequiredError",
    "SessionValidationError",
    "LoginRateLimitError",
    "InvalidCredentialsError",
    "SessionStateError",
    "TradingError",
    "InsufficientFundsError",
    "InvalidOrderError",
    "AccountRestrictedError",
    "NotEnoughFundsError",
    "PositionNotOwnedError",
    "ConflictingOrderError",
    "OrderExecutionError",
    "AccountError",
    "AccountNotFoundError",
    "AccountAccessError",
    "NetworkError",
    "FidelityConnectionError",
    "ValidationError",
    "ConfigurationError",
    "BrowserError",
    "PageLoadError",
    "ElementNotFoundError",
    "ElementNotClickableError",
    "ElementNotFillableError",
    "ElementNotSelectableError",
    "BrowserNotOpenError",
    "BrowserAlreadyOpenError",
    # Models
    "Account",
    "AccountType",
    "Order",
    "OrderType",
    "OrderAction",
    "Position",
    "PositionType",
    "SessionData",
    # Utilities
    "get_logger",
    "sanitize_for_logging",
    "validate_symbol",
    "validate_account_number",
    "validate_quantity",
    "validate_order_action",
    "validate_order_type",
    "validate_price",
    "validate_percentage",
    "validate_email",
    "validate_phone_number",
    "validate_date_string",
    "validate_non_empty_string",
    "validate_positive_number",
    "validate_range",
]
