"""
Exception handling utilities for Pyfidelity.

Provides decorators and utilities for consistent exception wrapping at module boundaries.
"""

import functools
import inspect
from typing import Any, Dict, Type

from ..exceptions import FidelityAPIError, BrowserError
from ..utils.logging import get_logger


def wrap_exceptions(
    exception_class: Type[FidelityAPIError],
    operation: str
):
    """
    Decorator for PUBLIC API methods to wrap exceptions at module boundaries.
    Includes full logging with complete tracebacks for debugging integrity.
    
    IMPORTANT: Only apply to public methods, not internal helpers.
    
    Why this exists: Every public method needs to guarantee it only raises
    Pyfidelity exceptions. This decorator enforces that boundary.
    
    Example usage:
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
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            logger = get_logger(func.__module__)
            
            try:
                if inspect.iscoroutinefunction(func):
                    return await func(*args, **kwargs)
                else:
                    return func(*args, **kwargs)
            except (FidelityAPIError, exception_class) as exc:
                # Check if this was wrapped by a decorator
                if hasattr(exc, '_decorator_wrapped') and exc._decorator_wrapped:
                    # Already wrapped and logged - just re-raise
                    raise
                else:
                    # Not yet logged: log it
                    logger.error(
                        f"Exception in {operation}: {exc}",
                        extra={"context": getattr(exc, 'context', {})},
                        exc_info=True
                    )
                    raise
            except Exception as e:
                # Build context with sanitized data
                context = _build_safe_context(func, args, kwargs)
                
                # Log external exception with full traceback at boundary
                logger.error(
                    f"External exception in {operation}",
                    extra={"context": context},
                    exc_info=True  # Full traceback for debugging
                )
                
                # Create wrapped exception with consistent message format
                wrapped = exception_class(
                    f"{operation} failed",  # Consistent format
                    operation=operation,
                    context=context
                )
                # Mark as decorator-wrapped to prevent re-logging
                wrapped._decorator_wrapped = True
                # Use 'raise from' for proper exception chaining
                raise wrapped from e
        
        return wrapper
    
    return decorator


def browser_operation(operation: str):
    """
    Specialized decorator for browser operations that wraps Playwright exceptions.
    
    Why this exists: Browser automation needs rich context for debugging.
    NO automatic retry - applications should control their own retry strategy.
    
    Args:
        operation: Name of the browser operation being performed
    
    Returns:
        Decorated function that wraps Playwright exceptions with BrowserError
    """
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(self, *args, **kwargs):
            logger = get_logger("pyfidelity.browser")
            
            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, BrowserError) as exc:
                # Check if this was wrapped by a decorator
                if hasattr(exc, '_decorator_wrapped') and exc._decorator_wrapped:
                    # Already wrapped and logged - just re-raise
                    raise
                else:
                    # Not yet logged: log it
                    logger.error(
                        f"Exception in {operation}: {exc}",
                        extra={"context": getattr(exc, 'context', {})},
                        exc_info=True
                    )
                    raise
            except Exception as e:
                # Import here to avoid circular dependency
                from playwright._impl._errors import Error as PlaywrightError
                
                # Create rich context for browser errors
                context = {
                    "operation": operation,
                }
                
                # Add URL if page is available
                if hasattr(self, 'page') and self.page:
                    try:
                        context["url"] = self.page.url
                    except:
                        pass  # Page might be closed or invalid
                
                # Add selector if it's the first argument
                if args and isinstance(args[0], str):
                    context["selector"] = args[0]
                
                # Add Playwright error type if it's a Playwright exception
                if isinstance(e, PlaywrightError):
                    context["playwright_error"] = type(e).__name__
                
                # Log with full traceback
                logger.error(
                    f"Playwright error in {operation}",
                    extra=context,
                    exc_info=True  # Full traceback
                )
                
                # Create exception with context
                browser_error = BrowserError(
                    f"Browser operation '{operation}' failed",
                    operation=operation,
                    context=context
                )
                # Mark as decorator-wrapped to prevent re-logging
                browser_error._decorator_wrapped = True
                # Proper chaining with 'from'
                raise browser_error from e
        
        return wrapper
    return decorator


def _build_safe_context(func, args, kwargs) -> Dict[str, Any]:
    """
    Build context using explicit sanitization methods when available.
    
    Args:
        func: The function being wrapped
        args: Positional arguments passed to the function
        kwargs: Keyword arguments passed to the function
    
    Returns:
        Dictionary of sanitized context data
    """
    context = {}
    
    try:
        sig = inspect.signature(func)
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()
        
        # Skip 'self' and check all arguments for to_safe_dict
        for param_name, param_value in bound.arguments.items():
            if param_name == 'self':
                continue
            
            # If value has to_safe_dict method, use it
            if hasattr(param_value, 'to_safe_dict'):
                try:
                    context[param_name] = param_value.to_safe_dict()
                except Exception:
                    # If sanitization fails, skip this parameter
                    pass
            # For simple types, include them directly (but be careful with sensitive data)
            elif isinstance(param_value, (str, int, float, bool)):
                # Skip potentially sensitive parameter names
                if param_name.lower() not in ['password', 'token', 'secret', 'key', 'credential']:
                    context[param_name] = param_value
    except Exception:
        # If context building fails, return empty context rather than failing
        pass
    
    return context


def auth_operation(operation: str):
    """
    Specialized decorator for authentication operations.
    
    Wraps exceptions with AuthenticationError and adds auth-specific context.
    
    Args:
        operation: Name of the authentication operation being performed
    
    Returns:
        Decorated function that wraps exceptions with AuthenticationError
    """
    from ..exceptions import AuthenticationError
    
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(self, *args, **kwargs):
            logger = get_logger("pyfidelity.auth")
            
            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, AuthenticationError) as exc:
                # Check if this was wrapped by a decorator
                if hasattr(exc, '_decorator_wrapped') and exc._decorator_wrapped:
                    # Already wrapped and logged - just re-raise
                    raise
                else:
                    # Not yet logged: log it
                    logger.error(
                        f"Exception in {operation}: {exc}",
                        extra={"context": getattr(exc, 'context', {})},
                        exc_info=True
                    )
                    raise
            except Exception as e:
                # Build context
                context = _build_safe_context(func, args, kwargs)
                context["operation"] = operation
                
                # Log with full traceback
                logger.error(
                    f"Authentication error in {operation}",
                    extra=context,
                    exc_info=True
                )
                
                # Create wrapped exception
                auth_error = AuthenticationError(
                    f"Authentication operation '{operation}' failed",
                    operation=operation,
                    context=context
                )
                # Mark as decorator-wrapped to prevent re-logging
                auth_error._decorator_wrapped = True
                raise auth_error from e
        
        return wrapper
    return decorator


def trading_operation(operation: str):
    """
    Specialized decorator for trading operations.
    
    Wraps exceptions with TradingError and adds trading-specific context.
    
    Args:
        operation: Name of the trading operation being performed
    
    Returns:
        Decorated function that wraps exceptions with TradingError
    """
    from ..exceptions import TradingError
    
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(self, *args, **kwargs):
            logger = get_logger("pyfidelity.trading")
            
            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, TradingError) as exc:
                # Check if this was wrapped by a decorator
                if hasattr(exc, '_decorator_wrapped') and exc._decorator_wrapped:
                    # Already wrapped and logged - just re-raise
                    raise
                else:
                    # Not yet logged: log it
                    logger.error(
                        f"Exception in {operation}: {exc}",
                        extra={"context": getattr(exc, 'context', {})},
                        exc_info=True
                    )
                    raise
            except Exception as e:
                # Build context with sanitized order data
                context = _build_safe_context(func, args, kwargs)
                context["operation"] = operation
                
                # Log with full traceback
                logger.error(
                    f"Trading error in {operation}",
                    extra=context,
                    exc_info=True
                )
                
                # Create wrapped exception
                trading_error = TradingError(
                    f"Trading operation '{operation}' failed",
                    operation=operation,
                    context=context
                )
                # Mark as decorator-wrapped to prevent re-logging
                trading_error._decorator_wrapped = True
                raise trading_error from e
        
        return wrapper
    return decorator


def account_operation(operation: str):
    """
    Specialized decorator for account operations.
    
    Wraps exceptions with AccountError and adds account-specific context.
    
    Args:
        operation: Name of the account operation being performed
    
    Returns:
        Decorated function that wraps exceptions with AccountError
    """
    from ..exceptions import AccountError
    
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(self, *args, **kwargs):
            logger = get_logger("pyfidelity.accounts")
            
            try:
                return await func(self, *args, **kwargs)
            except (FidelityAPIError, AccountError) as exc:
                # Check if this was wrapped by a decorator
                if hasattr(exc, '_decorator_wrapped') and exc._decorator_wrapped:
                    # Already wrapped and logged - just re-raise
                    raise
                else:
                    # Not yet logged: log it
                    logger.error(
                        f"Exception in {operation}: {exc}",
                        extra={"context": getattr(exc, 'context', {})},
                        exc_info=True
                    )
                    raise
            except Exception as e:
                # Build context
                context = _build_safe_context(func, args, kwargs)
                context["operation"] = operation
                
                # Log with full traceback
                logger.error(
                    f"Account error in {operation}",
                    extra=context,
                    exc_info=True
                )
                
                # Create wrapped exception
                account_error = AccountError(
                    f"Account operation '{operation}' failed",
                    operation=operation,
                    context=context
                )
                # Mark as decorator-wrapped to prevent re-logging
                account_error._decorator_wrapped = True
                raise account_error from e
        
        return wrapper
    return decorator
