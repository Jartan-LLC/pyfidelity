"""Exception handling utilities for Pyfidelity.

Provides decorators and utilities for consistent exception wrapping at module boundaries.

A log record holds the exception's context under one "context" key. Passed as ``extra``
itself, each of its keys would become a record attribute, and logging raises KeyError for
one that already is ("module", "name", "msg", ...). A decorated method's parameter names
become context keys, so any of them can clash.
"""

import contextlib
import functools
import inspect
from collections.abc import Awaitable, Callable
from typing import Any, Concatenate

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


def browser_operation(operation: str):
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

            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, BrowserError) as exc:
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
                    "Playwright error in %s", operation, extra={"context": browser_error.context}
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

            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, AuthenticationError) as exc:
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
                    "Authentication error in %s", operation, extra={"context": auth_error.context}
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

            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, TradingError) as exc:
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

            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, AccountError) as exc:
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
