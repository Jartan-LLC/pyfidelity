"""
Custom exception hierarchy for Fidelity API.

Provides structured error handling with specific exception types for different
categories of errors that can occur during API operations.
"""

from typing import Optional, Dict, Any


class FidelityAPIError(Exception):
    """Base exception for all Fidelity API errors."""

    def __init__(
        self,
        message: str,
        error_code: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.details = details or {}

    def __str__(self) -> str:
        if self.error_code:
            return f"[{self.error_code}] {self.message}"
        return self.message


class AuthenticationError(FidelityAPIError):
    """Raised when authentication fails or session expires."""

    pass


class TwoFactorAuthError(AuthenticationError):
    """Raised when 2FA is required or 2FA verification fails."""

    pass


class SessionExpiredError(AuthenticationError):
    """Raised when the session has expired and needs re-authentication."""

    pass


class TradingError(FidelityAPIError):
    """Raised when trading operations fail."""

    pass


class InsufficientFundsError(TradingError):
    """Raised when there are insufficient funds for a trade."""

    pass


class InvalidOrderError(TradingError):
    """Raised when order parameters are invalid."""

    pass


class OrderExecutionError(TradingError):
    """Raised when order execution fails."""

    pass


class AccountError(FidelityAPIError):
    """Raised when account operations fail."""

    pass


class AccountNotFoundError(AccountError):
    """Raised when a specified account cannot be found."""

    pass


class AccountAccessError(AccountError):
    """Raised when access to an account is denied."""

    pass


class NetworkError(FidelityAPIError):
    """Raised when network operations fail."""

    pass


class FidelityTimeoutError(NetworkError):
    """Raised when operations timeout."""

    pass


class FidelityConnectionError(NetworkError):
    """Raised when connection to Fidelity fails."""

    pass


class ValidationError(FidelityAPIError):
    """Raised when input validation fails."""

    pass


class ConfigurationError(FidelityAPIError):
    """Raised when configuration is invalid or missing."""

    pass


class BrowserError(FidelityAPIError):
    """Raised when browser automation fails."""

    pass


class PageLoadError(BrowserError):
    """Raised when page loading fails."""

    pass


class ElementNotFoundError(BrowserError):
    """Raised when required page elements cannot be found."""

    pass
