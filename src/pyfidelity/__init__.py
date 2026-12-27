"""Fidelity API v2 - Modern async library for Fidelity trading automation.

This library provides an asynchronous interface for:
- Authentication with 2FA support
- Account management and holdings
- Trading operations (buy/sell orders)
"""

from pyfidelity.async_client import FidelityAsyncClient
from pyfidelity.exceptions import (
    AccountError,
    AccountPageChangedError,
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
from pyfidelity.models.order import Order, OrderAction, OrderType
from pyfidelity.models.position import Position, PositionType
from pyfidelity.models.session import SessionData
from pyfidelity.utils.logging import get_logger
from pyfidelity.utils.validators import (
    validate_account_number,
    validate_date_string,
    validate_email,
    validate_non_empty_string,
    validate_order_action,
    validate_order_type,
    validate_percentage,
    validate_phone_number,
    validate_positive_number,
    validate_price,
    validate_quantity,
    validate_range,
    validate_symbol,
)

__version__ = "4.0.0-rc.1"
__author__ = "Fidelity API Contributors"

__all__ = [
    "Account",
    "AccountError",
    "AccountPageChangedError",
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
    "OrderRejectedError",
    "OrderRejection",
    "OrderType",
    "PageChangedError",
    "Position",
    "PositionType",
    "RateLimitedError",
    "SMSCodeRequiredError",
    "SessionData",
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
    "get_logger",
    "validate_account_number",
    "validate_date_string",
    "validate_email",
    "validate_non_empty_string",
    "validate_order_action",
    "validate_order_type",
    "validate_percentage",
    "validate_phone_number",
    "validate_positive_number",
    "validate_price",
    "validate_quantity",
    "validate_range",
    "validate_symbol",
]
