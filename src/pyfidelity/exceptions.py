"""Custom exception hierarchy for Fidelity API.

Provides structured error handling with specific exception types for different
categories of errors that can occur during API operations.
"""

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

# How many trailing characters of an account number a message may show.
ACCOUNT_SUFFIX_LENGTH = 4


def mask_account(account_number: str) -> str:
    """Return an account number as messages and logs may show it: its last four characters.

    >>> mask_account("Z12345678")
    '***5678'
    >>> mask_account("5678")
    '5678'
    """
    if len(account_number) > ACCOUNT_SUFFIX_LENGTH:
        return f"***{account_number[-ACCOUNT_SUFFIX_LENGTH:]}"
    return account_number


def url_without_query(url: str) -> str:
    """Return a URL as messages and logs may show it: without its query or fragment.

    >>> url_without_query("https://digital.fidelity.com/ftgw/portfolio?account=Z12345678#top")
    'https://digital.fidelity.com/ftgw/portfolio'
    """
    try:
        scheme, netloc, path, _query, _fragment = urlsplit(url)
    except ValueError:
        # An unparsable netloc ("http://[abc"). This runs inside __str__ and except
        # blocks, where raising would replace the error being reported.
        return url.split("?", 1)[0].split("#", 1)[0]
    return urlunsplit((scheme, netloc, path, "", ""))


class FidelityAPIError(Exception):
    """Enhanced base exception that automatically captures context.

    IMPORTANT: Never manually set __cause__ - always use 'raise ... from' syntax
    to properly chain exceptions. Python handles __cause__ and __context__ automatically.
    """

    # Set by the boundary decorators in pyfidelity.utils.exception_handlers on an
    # exception they created and logged, so an outer decorator doesn't log it again.
    decorator_wrapped: bool = False

    def __init__(
        self,
        message: str,
        *,  # Force keyword args for clarity
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception.

        Args:
            message: What went wrong.
            operation: The operation that failed.
            context: Details for the caller to act on; never a secret.
        """
        # Don't include wrapped exception in message - Python displays it automatically
        super().__init__(message)
        self.message = message
        self.operation = operation
        self.context = context or {}
        self.timestamp = datetime.now(UTC)

    def add_context(self, key: str, value: Any) -> None:
        """Add context after exception creation."""
        self.context[key] = value

    @property
    def original_exception(self) -> BaseException | None:
        """Get the original wrapped exception if any.

        Returns __cause__ (explicit chaining via 'from') or __context__ (implicit chaining).
        """
        return self.__cause__ or self.__context__

    def get_exception_chain(self) -> list[BaseException]:
        """Get all exceptions in the chain."""
        chain: list[BaseException] = []
        current: BaseException | None = self
        while current is not None:
            chain.append(current)
            current = getattr(current, "__cause__", None) or getattr(current, "__context__", None)
        return chain

    def __str__(self) -> str:
        """Format exception with context."""
        return self.message


class AuthenticationError(FidelityAPIError):
    """All authentication failures."""

    @property
    def requires_2fa(self) -> bool:
        """Check if 2FA is needed."""
        return self.context.get("2fa_required", False)

    @property
    def twofa_type(self) -> str | None:
        """Get 2FA type if required."""
        return self.context.get("2fa_type")

    def __str__(self) -> str:
        """Format authentication errors with helpful context."""
        msg = self.message
        if self.context.get("rate_limited"):
            msg += " (Rate limited - please wait before retrying)"
        if self.context.get("invalid_credentials"):
            msg += " (Invalid username or password)"
        return msg


class TwoFactorRequiredError(AuthenticationError):
    """Base for all 2FA exceptions."""

    def __init__(
        self,
        message: str,
        *,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception, marked as requiring 2FA."""
        super().__init__(message, operation=operation, context=context)
        # Ensure 2FA flag is set
        self.context["2fa_required"] = True

    @property
    def requires_2fa(self) -> bool:
        """Always returns True for 2FA exceptions."""
        return True


class SMSCodeRequiredError(TwoFactorRequiredError):
    """SMS 2FA required."""

    def __init__(
        self,
        message: str = "SMS verification code required",
        *,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception, with SMS as the 2FA type."""
        super().__init__(message, operation=operation, context=context)
        self.context["2fa_type"] = "sms"


class TOTPCodeRequiredError(TwoFactorRequiredError):
    """TOTP 2FA required."""

    def __init__(
        self,
        message: str = "TOTP verification code required",
        *,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception, with TOTP as the 2FA type."""
        super().__init__(message, operation=operation, context=context)
        self.context["2fa_type"] = "totp"


class AppNotificationRequiredError(TwoFactorRequiredError):
    """App notification 2FA required."""

    def __init__(
        self,
        message: str = "App notification approval required",
        *,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception, with app notification as the 2FA type."""
        super().__init__(message, operation=operation, context=context)
        self.context["2fa_type"] = "app_notification"


class TradingError(FidelityAPIError):
    """All trading failures."""

    def __str__(self) -> str:
        """Format trading errors with helpful context."""
        msg = self.message
        if self.context.get("symbol"):
            msg += f" (Symbol: {self.context['symbol']})"
        if self.context.get("insufficient_funds"):
            msg += " (Insufficient funds)"
        if self.context.get("position_not_owned"):
            msg += " (Position not owned)"
        if self.context.get("conflicting_order"):
            msg += " (Conflicting order exists)"
        if self.context.get("account_restricted"):
            msg += " (Account restricted)"
        return msg


class AccountError(FidelityAPIError):
    """All account operations failures."""

    def __str__(self) -> str:
        """Format account errors with helpful context."""
        msg = self.message
        if self.context.get("account_number"):
            msg += f" (Account: {mask_account(self.context['account_number'])})"
        if self.context.get("not_found"):
            msg += " (Account not found)"
        if self.context.get("access_denied"):
            msg += " (Access denied)"
        return msg


class BrowserError(FidelityAPIError):
    """All browser automation failures."""

    def __str__(self) -> str:
        """Format browser errors with helpful context."""
        msg = self.message
        if self.context.get("url"):
            msg += f" (URL: {url_without_query(self.context['url'])})"
        if self.context.get("target_url"):
            msg += f" (Target URL: {url_without_query(self.context['target_url'])})"
        if self.context.get("selector"):
            msg += f" (Selector: {self.context['selector']})"
        if self.context.get("playwright_error"):
            msg += f" (Playwright: {self.context['playwright_error']})"
        return msg


class NetworkError(FidelityAPIError):
    """All network/connection failures."""

    def __str__(self) -> str:
        """Format network errors with helpful context."""
        msg = self.message
        if self.context.get("status_code"):
            msg += f" (Status: {self.context['status_code']})"
        if self.context.get("url"):
            msg += f" (URL: {url_without_query(self.context['url'])})"
        return msg


class ValidationError(FidelityAPIError):
    """All input validation failures."""

    def __str__(self) -> str:
        """Format validation errors with helpful context."""
        msg = self.message
        if self.context.get("field"):
            msg += f" (Field: {self.context['field']})"
        if self.context.get("value"):
            msg += f" (Value: {self.context['value']})"
        if self.context.get("requirement"):
            msg += f" (Requirement: {self.context['requirement']})"
        return msg


class ConfigurationError(FidelityAPIError):
    """Raised when configuration is invalid or missing."""
