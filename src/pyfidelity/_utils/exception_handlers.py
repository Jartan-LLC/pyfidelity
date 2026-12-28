"""Exception handling utilities for Pyfidelity.

Provides decorators and utilities for consistent exception wrapping at module boundaries.

A log record holds the exception's context under one "context" key. Passed as ``extra``
itself, each of its keys would become a record attribute, and logging raises KeyError for
one that already is ("module", "name", "msg", ...). A decorated method's parameter names
become context keys, so any of them can clash.

Every decorator cleans the exceptions from outside pyfidelity before it logs or chains them:
Playwright writes its errors from the page, and Python's decode errors keep their input. They
are cleaned in place, because Python keeps the original in ``__context__`` even after
``raise ... from None``, so a clean copy would leave the other one reachable.
"""

import contextlib
import functools
import inspect
import re
import sys
from collections.abc import Awaitable, Callable, Container, Generator
from contextvars import ContextVar
from dataclasses import dataclass
from json import JSONDecodeError
from types import GetSetDescriptorType, MemberDescriptorType
from typing import Any, Concatenate, cast

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from pyfidelity._utils.logging import get_logger
from pyfidelity.exceptions import (
    AccountError,
    AuthenticationError,
    BrowserError,
    BrowserTimeoutError,
    FidelityAPIError,
    TradingError,
)


def _mark_logged(error: FidelityAPIError) -> None:
    error._decorator_wrapped = True  # pyright: ignore[reportPrivateUsage] -- the decorators' own marker


def _was_logged(error: FidelityAPIError) -> bool:
    return error._decorator_wrapped  # pyright: ignore[reportPrivateUsage] -- the decorators' own marker


# A list of what may stay, so a text Playwright rewords is lost rather than leaked. A network
# code with a digit in it could be an account number.
_KEPT_PLAYWRIGHT_TEXT = re.compile(
    r"(?:[A-Z][A-Za-z]*\.[a-z_]+: )?"
    r"(?:Timeout \d+(?:\.\d+)?ms exceeded(?=[.\s]|$)\.?"
    r"|NS_[A-Z_]+(?![A-Za-z0-9_])"
    r"|Target page, context or browser has been closed)"
)

_KEEPS_TEXT = "_pyfidelity_keeps_text"
"""Marks an exception that a later boundary must not clean either."""


@dataclass(frozen=True)
class _LibraryCall:
    """A call into the library, with every decorated call made inside it.

    Attributes:
        callers_error: What the caller was handling when it made the call. Python links it as
            a context to what fails in the call, but it isn't the library's to clean.
        keeps_text: Whether the exceptions keep their text.
    """

    callers_error: BaseException | None
    keeps_text: bool

    def clean(self, error: BaseException) -> None:
        """Clean every exception from outside pyfidelity that `error` leads to, itself included.

        They keep their class, traceback and links, and only the text that can't hold page
        or file content. It never raises.
        """
        callers = _linked(self.callers_error)
        for linked in _linked(error, leaving_out=callers).values():
            # Not an Exception: a cancellation, which passes through as it is.
            if isinstance(linked, FidelityAPIError) or not isinstance(linked, Exception):
                continue
            with contextlib.suppress(Exception):
                attributes = vars(linked)
                if self.keeps_text:
                    attributes[_KEEPS_TEXT] = True
                elif _KEEPS_TEXT not in attributes:
                    _clean(linked)


_current_call: ContextVar[_LibraryCall | None] = ContextVar("pyfidelity_library_call", default=None)


@contextlib.contextmanager
def _library_call(*, keeps_text: bool = False) -> Generator[_LibraryCall]:
    outer = _current_call.get()
    if outer is None:
        call = _LibraryCall(sys.exception(), keeps_text)
    else:
        # What is being handled now is the library's own, and may be uncleaned.
        call = _LibraryCall(outer.callers_error, outer.keeps_text or keeps_text)
    token = _current_call.set(call)
    try:
        yield call
    finally:
        _current_call.reset(token)


def _linked(
    error: BaseException | None, *, leaving_out: Container[int] = ()
) -> dict[int, BaseException]:
    """Return `error` and every exception it chains or groups, by id."""
    found: dict[int, BaseException] = {}
    left = [error]
    while left:
        linked = left.pop()
        if linked is None or id(linked) in found or id(linked) in leaving_out:
            continue
        found[id(linked)] = linked
        left += [linked.__cause__, linked.__context__]
        if isinstance(linked, BaseExceptionGroup):
            left += cast("BaseExceptionGroup[BaseException]", linked).exceptions
    return found


def _clean(error: Exception) -> None:
    args, kept = _kept(error)
    # An OSError prints a filename of None, which it can't tell from having none.
    if not isinstance(error, OSError):
        for name, descriptor in _attributes_outside_the_dictionary(type(error)):
            with contextlib.suppress(Exception):  # some are read-only
                descriptor.__set__(error, kept.get(name))
    # Not `error.args = args`, which a class can override.
    vars(BaseException)["args"].__set__(error, args)
    attributes = vars(error)
    attributes.pop("__notes__", None)
    for name in attributes:
        attributes[name] = kept.get(name)


def _kept(error: Exception) -> tuple[tuple[object, ...], dict[str, object]]:
    """Return the `args` and the attributes that `error` may keep."""
    if isinstance(error, PlaywrightError):
        match = _KEPT_PLAYWRIGHT_TEXT.match(str(error))
        text = match[0] if match else ""
        return (text,), {"_message": text}
    if isinstance(error, JSONDecodeError):
        position = {name: getattr(error, name) for name in ("msg", "pos", "lineno", "colno")}
        return error.args, {**position, "doc": ""}
    if isinstance(error, UnicodeDecodeError | UnicodeEncodeError | UnicodeTranslateError):
        names = ["object", "start", "end", "reason"]
        if not isinstance(error, UnicodeTranslateError):
            names.insert(0, "encoding")
        kept: dict[str, object] = {name: getattr(error, name) for name in names}
        kept["object"] = b"" if isinstance(error, UnicodeDecodeError) else ""
        return tuple(kept.values()), kept
    if isinstance(error, OSError):
        return error.args, {}
    return (), {}


def _attributes_outside_the_dictionary(
    error_class: type[Exception],
) -> Generator[tuple[str, MemberDescriptorType | GetSetDescriptorType]]:
    """Yield the slots and built-in attributes of a class, such as AttributeError's `obj`."""
    for owner in error_class.__mro__:
        for name, value in vars(owner).items():
            if isinstance(
                value, MemberDescriptorType | GetSetDescriptorType
            ) and not name.startswith("__"):
                yield name, value


def wrap_exceptions(exception_class: type[FidelityAPIError], operation: str):
    """Decorator for PUBLIC API methods to wrap exceptions at module boundaries.

    Includes full logging with complete tracebacks for debugging integrity.

    IMPORTANT: Only apply to public methods, not internal helpers.

    Why this exists: Every public method needs to guarantee it only raises
    Pyfidelity exceptions. This decorator enforces that boundary.

    Example usage::

        @wrap_exceptions(BrowserError, "goto")
        async def goto(self, url: str):  # PUBLIC API method
            await self.page.goto(url)
            await self._wait_for_loading()

    Args:
        exception_class: The FidelityAPIError subclass to wrap exceptions with
        operation: Name of the operation being performed

    Returns:
        Decorated function that wraps external exceptions
    """

    def decorator[**P](func: Callable[P, Any]) -> Callable[P, Awaitable[Any]]:
        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> Any:
            logger = get_logger(func.__module__)

            with _library_call() as call:
                try:
                    if inspect.iscoroutinefunction(func):
                        return await func(*args, **kwargs)
                    return func(*args, **kwargs)
                except (FidelityAPIError, exception_class) as exc:
                    call.clean(exc)
                    # Check if this was wrapped by a decorator
                    if _was_logged(exc):
                        # Already wrapped and logged - just re-raise
                        raise
                    # Not yet logged: log it
                    logger.exception(
                        "Exception in %s: %s",
                        operation,
                        type(exc).__name__,
                        extra={"context": exc.context},
                    )
                    raise
                except Exception as e:
                    call.clean(e)
                    # Build context with sanitized data
                    context = _build_safe_context(func, args, kwargs)

                    # Create wrapped exception with consistent message format
                    wrapped = exception_class(
                        f"{operation} failed",  # Consistent format
                        operation=operation,
                        context=context,
                    )
                    # Mark as decorator-wrapped to prevent re-logging
                    _mark_logged(wrapped)
                    # Log external exception with full traceback at boundary
                    logger.exception(
                        "External exception in %s", operation, extra={"context": wrapped.context}
                    )
                    # Use 'raise from' for proper exception chaining
                    raise wrapped from e

        return wrapper

    return decorator


def browser_operation(operation: str, *, keeps_text: bool = False):
    """Specialized decorator for browser operations that wraps Playwright exceptions.

    Why this exists: Browser automation needs rich context for debugging.
    NO automatic retry - applications should control their own retry strategy.

    A Playwright timeout becomes a BrowserTimeoutError, any other exception from outside
    pyfidelity a BrowserError. The error's context holds the
    value passed for the decorated method's first parameter after self,
    positionally or by keyword, if it is a string: under "target_url" when that
    parameter is named url, otherwise under "selector".
    The error keeps a "target_url" value without its query and a "selector" value
    whole, so a method whose first parameter takes a URL names it url.

    Args:
        operation: Name of the browser operation being performed
        keeps_text: Whether what fails in the method, or in a decorated call it makes, keeps
            its whole text. Only for starting the browser: the user needs that text to fix
            an installation, and no page is loaded that it could quote.

    Returns:
        Decorated function that wraps Playwright exceptions with BrowserError or
        BrowserTimeoutError
    """

    def decorator[S, **P, R](
        func: Callable[Concatenate[S, P], Awaitable[R]],
    ) -> Callable[Concatenate[S, P], Awaitable[R]]:
        parameters = list(inspect.signature(func).parameters)
        first_parameter = parameters[1] if len(parameters) > 1 else ""
        # Not "url": that key holds the page's URL.
        first_argument_key = "target_url" if first_parameter == "url" else "selector"

        @functools.wraps(func)
        async def wrapper(self: S, *args: P.args, **kwargs: P.kwargs) -> R:
            logger = get_logger("pyfidelity.browser")

            with _library_call(keeps_text=keeps_text) as call:
                try:
                    return await func(self, *args, **kwargs)
                except (FidelityAPIError, BrowserError) as exc:
                    call.clean(exc)
                    # Check if this was wrapped by a decorator
                    if _was_logged(exc):
                        # Already wrapped and logged - just re-raise
                        raise
                    # Not yet logged: log it
                    logger.exception(
                        "Exception in %s: %s",
                        operation,
                        type(exc).__name__,
                        extra={"context": exc.context},
                    )
                    raise
                except Exception as e:
                    call.clean(e)
                    # Create rich context for browser errors
                    context: dict[str, Any] = {
                        "operation": operation,
                    }

                    # Add URL if page is available
                    page = getattr(self, "page", None)
                    if page:
                        # The page might be closed or invalid.
                        with contextlib.suppress(Exception):
                            context["url"] = page.url

                    first_argument = args[0] if args else kwargs.get(first_parameter)
                    if isinstance(first_argument, str):
                        context[first_argument_key] = first_argument

                    # Add Playwright error type if it's a Playwright exception
                    if isinstance(e, PlaywrightError):
                        context["playwright_error"] = type(e).__name__

                    message = f"Browser operation '{operation}' failed"
                    if isinstance(e, PlaywrightTimeoutError):
                        browser_error = BrowserTimeoutError(
                            message, operation=operation, context=context
                        )
                    else:
                        browser_error = BrowserError(message, operation=operation, context=context)
                    # Mark as decorator-wrapped to prevent re-logging
                    _mark_logged(browser_error)
                    # Log with full traceback
                    logger.exception(
                        "Playwright error in %s",
                        operation,
                        extra={"context": browser_error.context},
                    )
                    # Proper chaining with 'from'
                    raise browser_error from e

        return wrapper

    return decorator


_PLAIN_CONTEXT_TYPES = (str, int, float, bool)


def _build_safe_context(
    func: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]
) -> dict[str, Any]:
    """Build context using explicit sanitization methods when available.

    Args:
        func: The function being wrapped
        args: Positional arguments passed to the function, with ``self`` for a method
        kwargs: Keyword arguments passed to the function

    Returns:
        Dictionary of sanitized context data
    """
    context: dict[str, Any] = {}

    # If context building fails, return what was built rather than failing.
    with contextlib.suppress(Exception):
        sig = inspect.signature(func)
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()

        # Skip 'self' and check all arguments for to_safe_dict
        for param_name, param_value in bound.arguments.items():
            if param_name == "self":
                continue

            # If value has to_safe_dict method, use it
            if hasattr(param_value, "to_safe_dict"):
                # If sanitization fails, skip this parameter
                with contextlib.suppress(Exception):
                    context[param_name] = param_value.to_safe_dict()
            # For simple types, include them directly, skipping potentially sensitive names
            elif isinstance(param_value, _PLAIN_CONTEXT_TYPES) and param_name.lower() not in [
                "password",
                "token",
                "secret",
                "key",
                "credential",
                # A username and a one-time code are credentials too.
                "username",
                "code",
            ]:
                context[param_name] = param_value

    return context


def auth_operation(operation: str):
    """Specialized decorator for authentication operations.

    Wraps exceptions with AuthenticationError and adds auth-specific context.

    Args:
        operation: Name of the authentication operation being performed

    Returns:
        Decorated function that wraps exceptions with AuthenticationError
    """

    def decorator[S, **P, R](
        func: Callable[Concatenate[S, P], Awaitable[R]],
    ) -> Callable[Concatenate[S, P], Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(self: S, *args: P.args, **kwargs: P.kwargs) -> R:
            logger = get_logger("pyfidelity.auth")

            with _library_call() as call:
                try:
                    return await func(self, *args, **kwargs)
                except (FidelityAPIError, AuthenticationError) as exc:
                    call.clean(exc)
                    # Check if this was wrapped by a decorator
                    if _was_logged(exc):
                        # Already wrapped and logged - just re-raise
                        raise
                    # Not yet logged: log it
                    logger.exception(
                        "Exception in %s: %s",
                        operation,
                        type(exc).__name__,
                        extra={"context": exc.context},
                    )
                    raise
                except Exception as e:
                    call.clean(e)
                    # Build context
                    context = _build_safe_context(func, (self, *args), kwargs)
                    context["operation"] = operation

                    # Create wrapped exception
                    auth_error = AuthenticationError(
                        f"Authentication operation '{operation}' failed",
                        operation=operation,
                        context=context,
                    )
                    # Mark as decorator-wrapped to prevent re-logging
                    _mark_logged(auth_error)
                    # Log with full traceback
                    logger.exception(
                        "Authentication error in %s",
                        operation,
                        extra={"context": auth_error.context},
                    )
                    raise auth_error from e

        return wrapper

    return decorator


def trading_operation(operation: str):
    """Specialized decorator for trading operations.

    Wraps exceptions with TradingError and adds trading-specific context.

    Args:
        operation: Name of the trading operation being performed

    Returns:
        Decorated function that wraps exceptions with TradingError
    """

    def decorator[S, **P, R](
        func: Callable[Concatenate[S, P], Awaitable[R]],
    ) -> Callable[Concatenate[S, P], Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(self: S, *args: P.args, **kwargs: P.kwargs) -> R:
            logger = get_logger("pyfidelity.trading")

            with _library_call() as call:
                try:
                    return await func(self, *args, **kwargs)
                except (FidelityAPIError, TradingError) as exc:
                    call.clean(exc)
                    # Check if this was wrapped by a decorator
                    if _was_logged(exc):
                        # Already wrapped and logged - just re-raise
                        raise
                    # Not yet logged: log it
                    logger.exception(
                        "Exception in %s: %s",
                        operation,
                        type(exc).__name__,
                        extra={"context": exc.context},
                    )
                    raise
                except Exception as e:
                    call.clean(e)
                    # Build context with sanitized order data
                    context = _build_safe_context(func, (self, *args), kwargs)
                    context["operation"] = operation

                    # Create wrapped exception
                    trading_error = TradingError(
                        f"Trading operation '{operation}' failed",
                        operation=operation,
                        context=context,
                    )
                    # Mark as decorator-wrapped to prevent re-logging
                    _mark_logged(trading_error)
                    # Log with full traceback
                    logger.exception(
                        "Trading error in %s", operation, extra={"context": trading_error.context}
                    )
                    raise trading_error from e

        return wrapper

    return decorator


def account_operation(operation: str):
    """Specialized decorator for account operations.

    Wraps exceptions with AccountError and adds account-specific context.

    Args:
        operation: Name of the account operation being performed

    Returns:
        Decorated function that wraps exceptions with AccountError
    """

    def decorator[S, **P, R](
        func: Callable[Concatenate[S, P], Awaitable[R]],
    ) -> Callable[Concatenate[S, P], Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(self: S, *args: P.args, **kwargs: P.kwargs) -> R:
            logger = get_logger("pyfidelity.accounts")

            with _library_call() as call:
                try:
                    return await func(self, *args, **kwargs)
                except (FidelityAPIError, AccountError) as exc:
                    call.clean(exc)
                    # Check if this was wrapped by a decorator
                    if _was_logged(exc):
                        # Already wrapped and logged - just re-raise
                        raise
                    # Not yet logged: log it
                    logger.exception(
                        "Exception in %s: %s",
                        operation,
                        type(exc).__name__,
                        extra={"context": exc.context},
                    )
                    raise
                except Exception as e:
                    call.clean(e)
                    # Build context
                    context = _build_safe_context(func, (self, *args), kwargs)
                    context["operation"] = operation

                    # Create wrapped exception
                    account_error = AccountError(
                        f"Account operation '{operation}' failed",
                        operation=operation,
                        context=context,
                    )
                    # Mark as decorator-wrapped to prevent re-logging
                    _mark_logged(account_error)
                    # Log with full traceback
                    logger.exception(
                        "Account error in %s", operation, extra={"context": account_error.context}
                    )
                    raise account_error from e

        return wrapper

    return decorator
