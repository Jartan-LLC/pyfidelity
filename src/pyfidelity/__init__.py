"""Fidelity API v2 - Modern async library for Fidelity trading automation.

This library provides an asynchronous interface for:
- Authentication with 2FA support
- Account management and holdings
- Trading operations (buy/sell orders)
"""

from pyfidelity._utils.validators import (
    validate_account_number,
    validate_non_empty_string,
    validate_price,
    validate_quantity,
    validate_symbol,
)
from pyfidelity.async_client import FidelityAsyncClient
from pyfidelity.exceptions import (
    AccountError,
    AccountPageChangedError,
    AppNotificationFailedError,
    AppNotificationRequiredError,
    AuthenticationError,
    BrowserError,
    BrowserTimeoutError,
    FidelityAPIError,
    InvalidCredentialsError,
    LoginPageChangedError,
    OrderMayBePlacedError,
    OrderRejectedError,
    OrderRejection,
    PageChangedError,
    RateLimitedError,
    SessionExpiredError,
    SessionStateError,
    SMSCodeRequiredError,
    SymbolNotFoundError,
    TicketMismatchError,
    TOTPCodeRequiredError,
    TradingError,
    TradingPageChangedError,
    TwoFactorCodeRejectedError,
    TwoFactorRequiredError,
    ValidationError,
)
from pyfidelity.models.account import Account
from pyfidelity.models.order import Order, OrderAction, OrderOutcome, OrderResult, OrderType
from pyfidelity.models.position import Position, PositionType

__version__ = "4.0.0-rc.1"
__author__ = "Fidelity API Contributors"

__all__ = [
    "Account",
    "AccountError",
    "AccountPageChangedError",
    "AppNotificationFailedError",
    "AppNotificationRequiredError",
    "AuthenticationError",
    "BrowserError",
    "BrowserTimeoutError",
    "FidelityAPIError",
    "FidelityAsyncClient",
    "InvalidCredentialsError",
    "LoginPageChangedError",
    "Order",
    "OrderAction",
    "OrderMayBePlacedError",
    "OrderOutcome",
    "OrderRejectedError",
    "OrderRejection",
    "OrderResult",
    "OrderType",
    "PageChangedError",
    "Position",
    "PositionType",
    "RateLimitedError",
    "SMSCodeRequiredError",
    "SessionExpiredError",
    "SessionStateError",
    "SymbolNotFoundError",
    "TOTPCodeRequiredError",
    "TicketMismatchError",
    "TradingError",
    "TradingPageChangedError",
    "TwoFactorCodeRejectedError",
    "TwoFactorRequiredError",
    "ValidationError",
    "validate_account_number",
    "validate_non_empty_string",
    "validate_price",
    "validate_quantity",
    "validate_symbol",
]
