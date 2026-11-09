"""Fidelity API v2 - Modern async library for Fidelity trading automation.

This library provides an asynchronous interface for:
- Authentication with 2FA support
- Account management and holdings
- Trading operations (buy/sell orders)
"""

from pyfidelity.async_client import FidelityAsyncClient
from pyfidelity.exceptions import (
    AccountError,
    AppNotificationRequired,
    AuthenticationError,
    BrowserError,
    ConfigurationError,
    FidelityAPIError,
    NetworkError,
    SMSCodeRequired,
    TOTPCodeRequired,
    TradingError,
    TwoFactorRequired,
    ValidationError,
)
from pyfidelity.models.account import Account, AccountType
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

# Aliases for convenience
AsyncFidelityClient = FidelityAsyncClient  # Alternative name

__version__ = "3.1.0"
__author__ = "Fidelity API Contributors"

__all__ = [
    # Clients
    "FidelityAsyncClient",
    "AsyncFidelityClient",  # Alternative async name
    # Exceptions
    "FidelityAPIError",
    "AuthenticationError",
    "TwoFactorRequired",
    "AppNotificationRequired",
    "SMSCodeRequired",
    "TOTPCodeRequired",
    "TradingError",
    "AccountError",
    "NetworkError",
    "ValidationError",
    "ConfigurationError",
    "BrowserError",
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
