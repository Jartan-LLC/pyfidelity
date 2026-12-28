"""The exceptions pyfidelity raises, one class per condition a caller acts on.

`docs/exceptions.md` lists which class to catch for what.
"""

import re
from datetime import UTC, datetime
from enum import Enum
from typing import Any, cast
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


# Fidelity's message code is six digits in the one example captured. A longer number in its
# place could be an account number.
_LEADING_MESSAGE_CODE = re.compile(r"\s*\(\d{1,6}\)")
_WORD_WITH_DIGIT = re.compile(r"\S*\d\S*")


def dialog_text_without_numbers(text: str) -> str:
    """Return a Fidelity dialog's text as errors may show it: without its numbers.

    The text can name an account or a balance, so every word that holds a digit becomes
    "#". The message code in parentheses at the start stays.

    >>> dialog_text_without_numbers("(011999) Account Z12345678 has $1,234.56 available")
    '(011999) Account # has # available'
    """
    code = _LEADING_MESSAGE_CODE.match(text)
    code_end = code.end() if code else 0
    return text[:code_end] + _WORD_WITH_DIGIT.sub("#", text[code_end:])


def _cleaned(context: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of an error context without full account numbers or URL queries.

    A "url" or "*_url" value loses its query and an "*account_number" value shows only
    its last four characters, in nested dicts too (an argument's to_safe_dict()) but
    not in lists.
    """
    cleaned: dict[str, Any] = {}
    for key, value in context.items():
        name = key.lower()
        if isinstance(value, dict):
            cleaned[key] = _cleaned(cast(dict[str, Any], value))
        elif isinstance(value, str) and (name == "url" or name.endswith("_url")):
            cleaned[key] = url_without_query(value)
        elif isinstance(value, str) and name.endswith("account_number"):
            cleaned[key] = mask_account(value)
        else:
            cleaned[key] = value
    return cleaned


class FidelityAPIError(Exception):
    """Base of every exception pyfidelity raises.

    An exception from outside pyfidelity that caused this one is its `__cause__`.

    Attributes:
        message: What went wrong, without what `str()` adds. The wording can change in
            any release.
        operation: The operation that failed, or None. Information for logs and bug
            reports; its values can change in any release.
        context: Details for logs and bug reports; its keys and values can change in any
            release. Account numbers are masked and URLs hold no query.
        timestamp: When the exception was created, in UTC.
    """

    # Whether a decorator in pyfidelity.utils.exception_handlers created this exception
    # and logged it, so an outer decorator doesn't log it again.
    _decorator_wrapped: bool = False

    def __init__(
        self,
        message: str,
        *,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception.

        Args:
            message: What went wrong.
            operation: The operation that failed.
            context: Details for logs and bug reports; never a secret. The exception
                keeps a copy that masks account numbers and drops URL queries.
        """
        super().__init__(message)
        self.message = message
        self.operation = operation
        self.context = _cleaned(context or {})
        self.timestamp = datetime.now(UTC)

    def __str__(self) -> str:
        """Return the message, with the details a subclass adds."""
        return self.message


class AuthenticationError(FidelityAPIError):
    """A login or session failure. The subclasses say what to do about it."""


class SessionExpiredError(AuthenticationError):
    """Fidelity ended the session: log in again."""


class SessionStateError(AuthenticationError):
    """There is no session to use or save: log in, or set `session_file_path`."""


class InvalidCredentialsError(AuthenticationError):
    """Fidelity refused the username or password: correct them before trying again."""


class RateLimitedError(AuthenticationError):
    """Fidelity is refusing logins: stop, and don't retry in a loop."""


class TwoFactorRequiredError(AuthenticationError):
    """The login needs a second factor. The subclasses say which kind."""


class SMSCodeRequiredError(TwoFactorRequiredError):
    """Fidelity sent a code by SMS: pass it to `submit_2fa()`."""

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
    """Fidelity sent a notification to its app: approve it, then call `confirm_2fa()`."""

    def __init__(
        self,
        message: str = "App notification approval required",
        *,
        operation: str | None = None,
        context: dict[str, Any] | None = None,
    ):
        """Create the exception; see FidelityAPIError."""
        super().__init__(message, operation=operation, context=context)


class TwoFactorCodeRejectedError(TwoFactorRequiredError):
    """Fidelity refused the 2FA code: enter another one on the same page.

    Nothing raises this yet.
    """


class AccountError(FidelityAPIError):
    """A failure to read accounts, balances or positions."""

    def __str__(self) -> str:
        """Return the message, with the masked account when the error names one."""
        msg = self.message
        if self.context.get("account_number"):
            msg += f" (Account: {mask_account(self.context['account_number'])})"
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
        """Create the exception; see FidelityAPIError.

        Args:
            message: What went wrong.
            reason: Why Fidelity refused the order.
            fidelity_message: The dialog's text. The exception keeps it without its numbers.
            operation: The operation that failed.
            context: Details for logs and bug reports.
        """
        super().__init__(message, operation=operation, context=context)
        self.reason = reason
        self.fidelity_message = (
            None if fidelity_message is None else dialog_text_without_numbers(fidelity_message)
        )


class TicketMismatchError(TradingError):
    """The trade ticket or its preview doesn't match the order, or can't be read to check.

    Nothing was placed.
    """


class SymbolNotFoundError(TradingError):
    """Fidelity doesn't know the symbol: don't retry.

    Nothing raises this yet.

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
        """Create the exception; see FidelityAPIError.

        Args:
            message: What went wrong.
            symbol: The symbol that was looked up.
            operation: The operation that failed.
            context: Details for logs and bug reports.
        """
        super().__init__(message, operation=operation, context=context)
        self.symbol = symbol


class OrderMayBePlacedError(FidelityAPIError):
    """The order may have been placed: check with Fidelity before any retry.

    It isn't a `TradingError` or a `BrowserError`, so a handler that retries on those
    doesn't catch it.

    Nothing raises this yet: until something does, a `BrowserError` from `place_order()`
    with `dry=False` may mean the order was placed.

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
        """Create the exception; see FidelityAPIError.

        Args:
            message: What went wrong.
            order_details: The order's `to_safe_dict()`. The exception keeps a copy,
                cleaned as `context` is.
            confirmation_number: Fidelity's confirmation number.
            operation: The operation that failed.
            context: Details for logs and bug reports.
        """
        super().__init__(message, operation=operation, context=context)
        self.order_details: dict[str, object] = _cleaned(order_details or {})
        self.confirmation_number = confirmation_number


class PageChangedError(FidelityAPIError):
    """Fidelity's page or response no longer has the shape pyfidelity reads.

    Retrying doesn't help: report it. The subclasses say which area changed.
    """


class LoginPageChangedError(PageChangedError, AuthenticationError):
    """A login page no longer has the shape pyfidelity reads: report it.

    Nothing raises this yet.
    """


class AccountPageChangedError(PageChangedError, AccountError):
    """An account page or response no longer has the shape pyfidelity reads: report it."""


class TradingPageChangedError(PageChangedError, TradingError):
    """A quote or trading page no longer has the shape pyfidelity reads: report it."""


class ValidationError(FidelityAPIError):
    """pyfidelity refused the input: change it. For an order, nothing was placed."""


class BrowserError(FidelityAPIError):
    """A browser failure: it didn't start, or a page or a request in it failed."""

    def __str__(self) -> str:
        """Return the message, with the page, target, selector and Playwright error if known."""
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


class BrowserTimeoutError(BrowserError):
    """A page, a request or an element took too long.

    An element Fidelity renamed looks the same.
    """
