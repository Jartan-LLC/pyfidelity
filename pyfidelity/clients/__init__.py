"""
Client interfaces for Fidelity API.

Provides both asynchronous and synchronous client implementations that
combine all the core modules into easy-to-use interfaces.
"""

from .async_client import FidelityAsyncClient
from .sync_client import FidelitySyncClient

__all__ = [
    "FidelityAsyncClient",
    "FidelitySyncClient",
]
