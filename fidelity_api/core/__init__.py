"""
Core functionality modules for Fidelity API.

Provides the main business logic modules for authentication, account management,
and trading operations.
"""

from .auth import AuthModule
from .accounts import AccountModule
from .trading import TradingModule

__all__ = [
    "AuthModule",
    "AccountModule", 
    "TradingModule",
]
