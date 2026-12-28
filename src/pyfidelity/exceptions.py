"""The exceptions pyfidelity raises, one class per condition a caller acts on.

`docs/exceptions.md` lists which class to catch for what.
"""

from datetime import UTC, datetime
from enum import Enum
from typing import Any

# The module, not its names: callers would import them from here.
from pyfidelity import _redaction

__all__ = [
    "AccountError",
    "AccountPageChangedError",
    "AppNotificationFailedError",
    "AppNotificationRequiredError",
    "AuthenticationError",
    "BrowserError",
    "BrowserTimeoutError",
    "FidelityAPIError",
    "InvalidCredentialsError",
    "LoginPageChangedError",
    "OrderMayBePlacedError",
    "OrderRejectedError",
    "OrderRejection",
    "PageChangedError",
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
]


class FidelityAPIError(Exception):
    """Base of every exception pyfidelity raises.

    An exception from outside pyfidelity that caused this one is its `__cause__`.

    Args:
        message: What went wrong.
        operation: The operation that failed.
        context: Details for logs and bug reports; never a secret. The exception keeps a copy
            that masks account numbers and drops URL queries.

    Attributes:
        message: What went wrong, without what `str()` adds. The wording can change in
            any release.
        operation: The operation that failed, or None. Information for logs and bug
            reports; its values can change in any release.
        context: Details for logs and bug reports; its keys and values can change in any
            release. Account numbers are masked and URLs hold no query.
        timestamp: When the exception was created, in UTC.
    """

    # Whether a decorator in pyfidelity._utils.exception_handlers created this exception
    # and logged it, so an outer decorator doesn't log it again.
    _decorator_wrapped: bool = False

    def __init__(
        self,
        message: str,
        *,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception; the class docstring describes the arguments."""
        super().__init__(message)
        self.message = message
        self.operation = operation
        self.context: dict[str, Any] = _redaction.cleaned_context(context or {})
        self.timestamp: datetime = datetime.now(UTC)

    def __str__(self) -> str:
        """Return the message, with the details a subclass adds."""
        return self.message


class AuthenticationError(FidelityAPIError):
    """A login or session failure. The subclasses say what to do about it."""


class SessionExpiredError(AuthenticationError):
    """Fidelity ended the session: log in again."""


class SessionStateError(AuthenticationError):
    """There is no session to use or save, or its file can't be used.

    Log in, or set `session_file_path`. If the session file can't be read, written or
    deleted, `__cause__` says why.
    """


class InvalidCredentialsError(AuthenticationError):
    """Fidelity refused the username or password: correct them before trying again."""


class RateLimitedError(AuthenticationError):
    """Fidelity is refusing logins: stop, and don't retry in a loop."""


class TwoFactorRequiredError(AuthenticationError):
    """The login needs a second factor. The subclasses say which kind."""


class SMSCodeRequiredError(TwoFactorRequiredError):
    """A code by SMS is the way in: call `request_sms_code()`, then `submit_2fa()`.

    `request_sms_code()` is always next. It asks for the text, unless one was sent already.
    """

    def __init__(
        self,
        message: str = "SMS verification code required",
        *,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception; see FidelityAPIError."""
        super().__init__(message, operation=operation, context=context)


class TOTPCodeRequiredError(TwoFactorRequiredError):
    """Fidelity wants an authenticator app's code: pass it to `submit_2fa()`."""

    def __init__(
        self,
        message: str = "TOTP verification code required",
        *,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception; see FidelityAPIError."""
        super().__init__(message, operation=operation, context=context)


class AppNotificationRequiredError(TwoFactorRequiredError):
    """Fidelity's app notification waits for approval: `confirm_2fa()` waits for it.

    Call `request_sms_code()` for a code by SMS instead.
    """

    def __init__(
        self,
        message: str = "App notification approval required",
        *,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception; see FidelityAPIError."""
        super().__init__(message, operation=operation, context=context)


class AppNotificationFailedError(TwoFactorRequiredError):
    """The app notification ended without an approval, as when it timed out.

    It can't be approved any more: call `request_sms_code()` for a code by SMS, or log in
    again.
    """

    def __init__(
        self,
        message: str = "App notification ended without an approval",
        *,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception; see FidelityAPIError."""
        super().__init__(message, operation=operation, context=context)


class TwoFactorCodeRejectedError(TwoFactorRequiredError):
    """Fidelity rejected the 2FA code: call `submit_2fa()` with another one.

    The page is still there, so no new login is needed.
    """


class AccountError(FidelityAPIError):
    """A failure to read accounts, balances or positions."""

    def __str__(self) -> str:
        """Return the message, with the masked account when the error names one."""
        msg = self.message
        if self.context.get("account_number"):
            msg += f" (Account: {_redaction.mask_account(self.context['account_number'])})"
        return msg


class TradingError(FidelityAPIError):
    """A failure to quote a symbol or to place an order."""

    def __str__(self) -> str:
        """Return the message, with the symbol when the error names one."""
        msg = self.message
        if self.context.get("symbol"):
            msg += f" (Symbol: {self.context['symbol']})"
        return msg


class OrderRejection(Enum):
    """Why Fidelity's order preview refused an order. A later release may add a value."""

    INSUFFICIENT_FUNDS = "insufficient_funds"
    POSITION_NOT_OWNED = "position_not_owned"
    CONFLICTING_ORDER = "conflicting_order"
    ACCOUNT_RESTRICTED = "account_restricted"
    FOREIGN_SETTLEMENT_FEE = "foreign_settlement_fee"
    OTHER = "other"


class OrderRejectedError(TradingError):
    """Fidelity's preview refused the order, or showed a warning pyfidelity stops on.

    Nothing was placed.

    Args:
        message: What went wrong.
        reason: Why Fidelity refused the order.
        fidelity_message: The dialog's text. The exception keeps it without its numbers.
        operation: As FidelityAPIError takes it.
        context: As FidelityAPIError takes it.

    Attributes:
        reason: Why, as far as pyfidelity recognises it.
        fidelity_message: What Fidelity's dialog said, with each word that holds a digit
            replaced by "#", except the message code at its start. Always set when
            `reason` is `OrderRejection.OTHER`; None when the text wasn't read.
    """

    def __init__(
        self,
        message: str,
        *,
        reason: OrderRejection = OrderRejection.OTHER,
        fidelity_message: str | None = None,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception; the class docstring describes the arguments."""
        super().__init__(message, operation=operation, context=context)
        self.reason = reason
        self.fidelity_message: str | None = (
            None
            if fidelity_message is None
            else _redaction.dialog_text_without_numbers(fidelity_message)
        )


class TicketMismatchError(TradingError):
    """The trade ticket or its preview doesn't match the order, or can't be read to check.

    Nothing was placed.
    """


class SymbolNotFoundError(TradingError):
    """Fidelity doesn't know the symbol: don't retry. Nothing was placed.

    Args:
        message: What went wrong.
        symbol: The symbol that was looked up.
        operation: As FidelityAPIError takes it.
        context: As FidelityAPIError takes it.

    Attributes:
        symbol: The symbol that was looked up, or None.
    """

    def __init__(
        self,
        message: str,
        *,
        symbol: str | None = None,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception; the class docstring describes the arguments."""
        super().__init__(message, operation=operation, context=context)
        self.symbol = symbol


class OrderMayBePlacedError(FidelityAPIError):
    """The order may have been placed: check the account's orders before placing it again.

    Don't retry automatically. Anything that fails in `place_order()` from the click on
    Place Order on raises this, with the failure as its `__cause__`. It isn't a
    `TradingError` or a `BrowserError`, so a handler that retries on those doesn't catch it.

    Args:
        message: What went wrong.
        order_details: The order's `to_safe_dict()`. The exception keeps a copy, cleaned as
            `context` is.
        confirmation_number: Fidelity's confirmation number.
        operation: As FidelityAPIError takes it.
        context: As FidelityAPIError takes it.

    Attributes:
        order_details: The order as `Order.to_safe_dict()` gives it, or empty.
        confirmation_number: Fidelity's confirmation number, or None if it wasn't read.
    """

    def __init__(
        self,
        message: str,
        *,
        order_details: dict[str, object] | None = None,
        confirmation_number: str | None = None,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception; the class docstring describes the arguments."""
        super().__init__(message, operation=operation, context=context)
        self.order_details: dict[str, object] = _redaction.cleaned_context(order_details or {})
        self.confirmation_number = confirmation_number


class PageChangedError(FidelityAPIError):
    """Fidelity's page or response doesn't have the shape pyfidelity reads.

    Retrying doesn't help: report it. The subclasses say which area changed.
    """


class LoginPageChangedError(PageChangedError, AuthenticationError):
    """Fidelity showed a login page pyfidelity doesn't know.

    Don't retry. Log in with a normal browser to see what the page wants, such as a locked
    account or details to verify; if it wants nothing special, report it.
    """


class AccountPageChangedError(PageChangedError, AccountError):
    """An account page or response doesn't have the shape pyfidelity reads: report it."""


class TradingPageChangedError(PageChangedError, TradingError):
    """A quote or trading page doesn't have the shape pyfidelity reads: report it."""


class ValidationError(FidelityAPIError):
    """pyfidelity refused the input: change it. For an order, nothing was placed."""


class BrowserError(FidelityAPIError):
    """A browser failure: it didn't start, or a page or a request in it failed."""

    def __str__(self) -> str:
        """Return the message, with the page, target, selector and Playwright error if known."""
        msg = self.message
        if self.context.get("url"):
            msg += f" (URL: {_redaction.url_without_query(self.context['url'])})"
        if self.context.get("target_url"):
            msg += f" (Target URL: {_redaction.url_without_query(self.context['target_url'])})"
        if self.context.get("selector"):
            msg += f" (Selector: {self.context['selector']})"
        if self.context.get("playwright_error"):
            msg += f" (Playwright: {self.context['playwright_error']})"
        return msg


class BrowserTimeoutError(BrowserError):
    """A page, a request or an element took too long.

    An element missing because Fidelity changed its page raises this too.
    """
