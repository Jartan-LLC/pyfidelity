"""Exception handling utilities for Pyfidelity.

Provides decorators and utilities for consistent exception wrapping at module boundaries.
"""

import contextlib
import functools
import inspect
from collections.abc import Awaitable, Callable
from typing import Any, Concatenate, cast

from playwright.async_api import Error as PlaywrightError

from pyfidelity.exceptions import (
    AccountError,
    AuthenticationError,
    BrowserError,
    FidelityAPIError,
    TradingError,
    mask_account,
    url_without_query,
)
from pyfidelity.utils.logging import get_logger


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

            try:
                if inspect.iscoroutinefunction(func):
                    return await func(*args, **kwargs)
                return func(*args, **kwargs)
            except (FidelityAPIError, exception_class) as exc:
                # Check if this was wrapped by a decorator
                if exc.decorator_wrapped:
                    # Already wrapped and logged - just re-raise
                    raise
                # Not yet logged: log it
                logger.exception(
                    "Exception in %s: %s",
                    operation,
                    type(exc).__name__,
                    extra=_log_extra(getattr(exc, "context", {})),
                )
                raise
            except Exception as e:
                # Build context with sanitized data
                context = _build_safe_context(func, args, kwargs)

                # Log external exception with full traceback at boundary
                logger.exception("External exception in %s", operation, extra=_log_extra(context))

                # Create wrapped exception with consistent message format
                wrapped = exception_class(
                    f"{operation} failed",  # Consistent format
                    operation=operation,
                    context=context,
                )
                # Mark as decorator-wrapped to prevent re-logging
                wrapped.decorator_wrapped = True
                # Use 'raise from' for proper exception chaining
                raise wrapped from e

        return wrapper

    return decorator


def browser_operation(operation: str):
    """Specialized decorator for browser operations that wraps Playwright exceptions.

    Why this exists: Browser automation needs rich context for debugging.
    NO automatic retry - applications should control their own retry strategy.

    When it wraps an exception in BrowserError, the error's context holds the
    value passed for the decorated method's first parameter after self,
    positionally or by keyword, if it is a string: under "target_url" when that
    parameter is named url, otherwise under "selector".
    Error records and BrowserError messages show a "target_url" value without its
    query and a "selector" value whole, so a method whose first parameter takes a
    URL names it url.

    Args:
        operation: Name of the browser operation being performed

    Returns:
        Decorated function that wraps Playwright exceptions with BrowserError
    """

    def decorator[S, **P, R](
        func: Callable[Concatenate[S, P], Awaitable[R]],
    ) -> Callable[Concatenate[S, P], Awaitable[R]]:
        parameters = list(inspect.signature(func).parameters)
        first_parameter = parameters[1] if len(parameters) > 1 else ""
        # Not "url": that key holds the page's URL on every BrowserError.
        first_argument_key = "target_url" if first_parameter == "url" else "selector"

        @functools.wraps(func)
        async def wrapper(self: S, *args: P.args, **kwargs: P.kwargs) -> R:
            logger = get_logger("pyfidelity.browser")

            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, BrowserError) as exc:
                # Check if this was wrapped by a decorator
                if exc.decorator_wrapped:
                    # Already wrapped and logged - just re-raise
                    raise
                # Not yet logged: log it
                logger.exception(
                    "Exception in %s: %s",
                    operation,
                    type(exc).__name__,
                    extra=_log_extra(getattr(exc, "context", {})),
                )
                raise
            except Exception as e:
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

                # Log with full traceback
                logger.exception("Playwright error in %s", operation, extra=_log_extra(context))

                # Create exception with context
                browser_error = BrowserError(
                    f"Browser operation '{operation}' failed",
                    operation=operation,
                    context=context,
                )
                # Mark as decorator-wrapped to prevent re-logging
                browser_error.decorator_wrapped = True
                # Proper chaining with 'from'
                raise browser_error from e

        return wrapper

    return decorator


def _loggable(context: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of an error context that log records may carry.

    A "url" or "*_url" value loses its query and an "*account_number" value shows only
    its last four characters, in nested dicts too (an argument's to_safe_dict()) but
    not in lists. The raised exception keeps the full context for the caller.

    Exception messages are cleaned apart from this: the __str__ methods in
    pyfidelity.exceptions pass the "account_number", "url" and "target_url" values
    they print through the same helpers, so a context key a message starts to print
    needs cleaning there.
    """
    loggable: dict[str, Any] = {}
    for key, value in context.items():
        name = key.lower()
        if isinstance(value, dict):
            loggable[key] = _loggable(cast(dict[str, Any], value))
        elif isinstance(value, str) and (name == "url" or name.endswith("_url")):
            loggable[key] = url_without_query(value)
        elif isinstance(value, str) and name.endswith("account_number"):
            loggable[key] = mask_account(value)
        else:
            loggable[key] = value
    return loggable


def _log_extra(context: dict[str, Any]) -> dict[str, Any]:
    """Return the ``extra`` for a logger call: the cleaned context under one "context" key.

    Passing the context itself as ``extra`` sets each key as a record attribute, and
    logging raises KeyError for a key that already is one ("module", "name", "msg", ...).
    A decorated method's parameter names become context keys, so any of them can clash.
    """
    return {"context": _loggable(context)}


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

            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, AuthenticationError) as exc:
                # Check if this was wrapped by a decorator
                if exc.decorator_wrapped:
                    # Already wrapped and logged - just re-raise
                    raise
                # Not yet logged: log it
                logger.exception(
                    "Exception in %s: %s",
                    operation,
                    type(exc).__name__,
                    extra=_log_extra(getattr(exc, "context", {})),
                )
                raise
            except Exception as e:
                # Build context
                context = _build_safe_context(func, (self, *args), kwargs)
                context["operation"] = operation

                # Log with full traceback
                logger.exception("Authentication error in %s", operation, extra=_log_extra(context))

                # Create wrapped exception
                auth_error = AuthenticationError(
                    f"Authentication operation '{operation}' failed",
                    operation=operation,
                    context=context,
                )
                # Mark as decorator-wrapped to prevent re-logging
                auth_error.decorator_wrapped = True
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

            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, TradingError) as exc:
                # Check if this was wrapped by a decorator
                if exc.decorator_wrapped:
                    # Already wrapped and logged - just re-raise
                    raise
                # Not yet logged: log it
                logger.exception(
                    "Exception in %s: %s",
                    operation,
                    type(exc).__name__,
                    extra=_log_extra(getattr(exc, "context", {})),
                )
                raise
            except Exception as e:
                # Build context with sanitized order data
                context = _build_safe_context(func, (self, *args), kwargs)
                context["operation"] = operation

                # Log with full traceback
                logger.exception("Trading error in %s", operation, extra=_log_extra(context))

                # Create wrapped exception
                trading_error = TradingError(
                    f"Trading operation '{operation}' failed",
                    operation=operation,
                    context=context,
                )
                # Mark as decorator-wrapped to prevent re-logging
                trading_error.decorator_wrapped = True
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

            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, AccountError) as exc:
                # Check if this was wrapped by a decorator
                if exc.decorator_wrapped:
                    # Already wrapped and logged - just re-raise
                    raise
                # Not yet logged: log it
                logger.exception(
                    "Exception in %s: %s",
                    operation,
                    type(exc).__name__,
                    extra=_log_extra(getattr(exc, "context", {})),
                )
                raise
            except Exception as e:
                # Build context
                context = _build_safe_context(func, (self, *args), kwargs)
                context["operation"] = operation

                # Log with full traceback
                logger.exception("Account error in %s", operation, extra=_log_extra(context))

                # Create wrapped exception
                account_error = AccountError(
                    f"Account operation '{operation}' failed",
                    operation=operation,
                    context=context,
                )
                # Mark as decorator-wrapped to prevent re-logging
                account_error.decorator_wrapped = True
                raise account_error from e

        return wrapper

    return decorator
