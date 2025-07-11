"""
Fidelity API v2 - Modern async/sync library for Fidelity trading automation.

This library provides both asynchronous and synchronous interfaces for:
- Authentication with 2FA support
- Account management and holdings
- Trading operations (buy/sell orders)
"""

from .clients.async_client import FidelityAsyncClient
from .clients.sync_client import FidelitySyncClient
from .exceptions import (
    FidelityAPIError,
    AuthenticationError,
    TradingError,
    AccountError,
    NetworkError,
    FidelityTimeoutError,
    FidelityConnectionError,
    ValidationError,
)
from .models.account import Account, AccountType
from .models.order import Order, OrderType, OrderStatus, OrderAction
from .models.position import Position

# Aliases for backward compatibility and convenience
FidelityClient = FidelitySyncClient  # Default to sync client
AsyncFidelityClient = FidelityAsyncClient  # Alternative name

__version__ = "2.0.0"
__author__ = "Fidelity API Contributors"

__all__ = [
    # Clients
    "FidelityClient",  # Default sync client
    "FidelityAsyncClient",
    "FidelitySyncClient",
    "AsyncFidelityClient",  # Alternative async name
    # Exceptions
    "FidelityAPIError",
    "AuthenticationError",
    "TradingError",
    "AccountError",
    "NetworkError",
    "FidelityTimeoutError",
    "FidelityConnectionError",
    "ValidationError",
    # Models
    "Account",
    "AccountType",
    "Order",
    "OrderType",
    "OrderStatus",
    "OrderAction",
    "Position",
]
