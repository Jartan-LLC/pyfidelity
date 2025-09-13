"""
Custom exception hierarchy for Fidelity API.

Provides structured error handling with specific exception types for different
categories of errors that can occur during API operations.
"""

from typing import Any, Dict, Optional


class FidelityAPIError(Exception):
    """Base exception for all Fidelity API errors."""

    def __init__(
        self,
        message: str,
        details: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def __str__(self) -> str:
        return self.message


class AuthenticationError(FidelityAPIError):
    """Raised when authentication fails or session expires."""

    pass


class TwoFactorAuthError(AuthenticationError):
    """Raised when 2FA is required or 2FA verification fails."""

    pass


class AppNotificationRequiredError(TwoFactorAuthError):
    """Raised when app notification acceptance is required."""

    pass


class SMSCodeRequiredError(TwoFactorAuthError):
    """Raised when SMS code is required for 2FA but not provided."""

    pass


class TOTPCodeRequiredError(TwoFactorAuthError):
    """Raised when TOTP code is required for 2FA but not provided."""

    pass


class SessionValidationError(AuthenticationError):
    """Raised when session validation fails during restoration."""

    pass


class LoginRateLimitError(AuthenticationError):
    """Raised when Fidelity is blocking logins."""

    pass


class InvalidCredentialsError(AuthenticationError):
    """Raised when attempting to login with invalid credentials."""

    pass


class SessionStateError(FidelityAPIError):
    """Raised when session state is invalid for the requested operation."""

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


class AccountRestrictedError(TradingError):
    """Raised when a restricted account attempts to perform a trade operation."""

    pass


class PositionNotOwnedError(TradingError):
    """Raised when an account attempts to sell a position it does not own in cash."""

    pass


class ConflictingOrderError(TradingError):
    """Raised when an existing, conflicting order exists."""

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


class ElementNotClickableError(BrowserError):
    """Raised when an element is not clickable."""

    pass


class ElementNotFillableError(BrowserError):
    """Raised when an element is not fillable."""

    pass


class ElementNotSelectableError(BrowserError):
    """Raised when a selector value is not selectable."""

    pass


class BrowserNotOpenError(BrowserError):
    """Raised when attempting to use a browser which is not initialized."""


class BrowserAlreadyOpenError(BrowserError):
    """Raised when attempting to open a second browser within a client when one is already open."""

    pass
