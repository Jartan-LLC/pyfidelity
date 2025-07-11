"""
Retry utilities for Fidelity API.

Provides decorators and functions for implementing retry logic with exponential
backoff for handling transient failures.
"""

import asyncio
import functools
import random
import time
from typing import Any, Callable, Optional, Type, Union, Tuple
import logging

from ..exceptions import NetworkError, TimeoutError, BrowserError
from ..config import config

logger = logging.getLogger(__name__)


class RetryableError(Exception):
    """Base class for errors that should trigger a retry."""
    pass


# Default retryable exceptions
DEFAULT_RETRYABLE_EXCEPTIONS = (
    NetworkError,
    TimeoutError,
    BrowserError,
    RetryableError,
    ConnectionError,
    OSError,  # Network-related OS errors
)


def calculate_delay(
    attempt: int,
    base_delay: float = None,
    max_delay: float = None,
    exponential_base: float = None,
    jitter: bool = None
) -> float:
    """
    Calculate delay for retry attempt with exponential backoff.
    
    Args:
        attempt: Current attempt number (1-based)
        base_delay: Base delay in seconds
        max_delay: Maximum delay in seconds
        exponential_base: Base for exponential backoff
        jitter: Whether to add random jitter
    
    Returns:
        Delay in seconds
    """
    if base_delay is None:
        base_delay = config.retry.base_delay
    if max_delay is None:
        max_delay = config.retry.max_delay
    if exponential_base is None:
        exponential_base = config.retry.exponential_base
    if jitter is None:
        jitter = config.retry.jitter
    
    # Calculate exponential backoff
    delay = base_delay * (exponential_base ** (attempt - 1))
    
    # Cap at max delay
    delay = min(delay, max_delay)
    
    # Add jitter to avoid thundering herd
    if jitter:
        delay = delay * (0.5 + random.random() * 0.5)
    
    return delay


def retry_with_backoff(
    max_attempts: Optional[int] = None,
    base_delay: Optional[float] = None,
    max_delay: Optional[float] = None,
    exponential_base: Optional[float] = None,
    jitter: Optional[bool] = None,
    retryable_exceptions: Optional[Tuple[Type[Exception], ...]] = None,
    on_retry: Optional[Callable[[int, Exception], None]] = None,
):
    """
    Decorator for adding retry logic with exponential backoff.
    
    Args:
        max_attempts: Maximum number of attempts
        base_delay: Base delay in seconds
        max_delay: Maximum delay in seconds
        exponential_base: Base for exponential backoff
        jitter: Whether to add random jitter
        retryable_exceptions: Tuple of exception types that should trigger retry
        on_retry: Callback function called on each retry attempt
    
    Returns:
        Decorated function
    """
    if max_attempts is None:
        max_attempts = config.retry.max_attempts
    if retryable_exceptions is None:
        retryable_exceptions = DEFAULT_RETRYABLE_EXCEPTIONS
    
    def decorator(func: Callable) -> Callable:
        if asyncio.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args, **kwargs):
                last_exception = None
                
                for attempt in range(1, max_attempts + 1):
                    try:
                        return await func(*args, **kwargs)
                    except retryable_exceptions as e:
                        last_exception = e
                        
                        if attempt == max_attempts:
                            logger.error(
                                f"Function {func.__name__} failed after {max_attempts} attempts. "
                                f"Last error: {e}"
                            )
                            raise
                        
                        delay = calculate_delay(
                            attempt, base_delay, max_delay, exponential_base, jitter
                        )
                        
                        logger.warning(
                            f"Function {func.__name__} failed on attempt {attempt}/{max_attempts}. "
                            f"Retrying in {delay:.2f}s. Error: {e}"
                        )
                        
                        if on_retry:
                            on_retry(attempt, e)
                        
                        await asyncio.sleep(delay)
                    except Exception as e:
                        # Non-retryable exception, re-raise immediately
                        logger.error(f"Function {func.__name__} failed with non-retryable error: {e}")
                        raise
                
                # This should never be reached, but just in case
                if last_exception:
                    raise last_exception
                
            return async_wrapper
        else:
            @functools.wraps(func)
            def sync_wrapper(*args, **kwargs):
                last_exception = None
                
                for attempt in range(1, max_attempts + 1):
                    try:
                        return func(*args, **kwargs)
                    except retryable_exceptions as e:
                        last_exception = e
                        
                        if attempt == max_attempts:
                            logger.error(
                                f"Function {func.__name__} failed after {max_attempts} attempts. "
                                f"Last error: {e}"
                            )
                            raise
                        
                        delay = calculate_delay(
                            attempt, base_delay, max_delay, exponential_base, jitter
                        )
                        
                        logger.warning(
                            f"Function {func.__name__} failed on attempt {attempt}/{max_attempts}. "
                            f"Retrying in {delay:.2f}s. Error: {e}"
                        )
                        
                        if on_retry:
                            on_retry(attempt, e)
                        
                        time.sleep(delay)
                    except Exception as e:
                        # Non-retryable exception, re-raise immediately
                        logger.error(f"Function {func.__name__} failed with non-retryable error: {e}")
                        raise
                
                # This should never be reached, but just in case
                if last_exception:
                    raise last_exception
                
            return sync_wrapper
    
    return decorator


async def retry_async(
    func: Callable,
    *args,
    max_attempts: Optional[int] = None,
    base_delay: Optional[float] = None,
    max_delay: Optional[float] = None,
    exponential_base: Optional[float] = None,
    jitter: Optional[bool] = None,
    retryable_exceptions: Optional[Tuple[Type[Exception], ...]] = None,
    on_retry: Optional[Callable[[int, Exception], None]] = None,
    **kwargs
) -> Any:
    """
    Async function to retry a function call with exponential backoff.
    
    Args:
        func: Function to retry
        *args: Positional arguments for the function
        max_attempts: Maximum number of attempts
        base_delay: Base delay in seconds
        max_delay: Maximum delay in seconds
        exponential_base: Base for exponential backoff
        jitter: Whether to add random jitter
        retryable_exceptions: Tuple of exception types that should trigger retry
        on_retry: Callback function called on each retry attempt
        **kwargs: Keyword arguments for the function
    
    Returns:
        Result of the function call
    """
    if max_attempts is None:
        max_attempts = config.retry.max_attempts
    if retryable_exceptions is None:
        retryable_exceptions = DEFAULT_RETRYABLE_EXCEPTIONS
    
    last_exception = None
    
    for attempt in range(1, max_attempts + 1):
        try:
            if asyncio.iscoroutinefunction(func):
                return await func(*args, **kwargs)
            else:
                return func(*args, **kwargs)
        except retryable_exceptions as e:
            last_exception = e
            
            if attempt == max_attempts:
                logger.error(
                    f"Function {func.__name__} failed after {max_attempts} attempts. "
                    f"Last error: {e}"
                )
                raise
            
            delay = calculate_delay(
                attempt, base_delay, max_delay, exponential_base, jitter
            )
            
            logger.warning(
                f"Function {func.__name__} failed on attempt {attempt}/{max_attempts}. "
                f"Retrying in {delay:.2f}s. Error: {e}"
            )
            
            if on_retry:
                on_retry(attempt, e)
            
            await asyncio.sleep(delay)
        except Exception as e:
            # Non-retryable exception, re-raise immediately
            logger.error(f"Function {func.__name__} failed with non-retryable error: {e}")
            raise
    
    # This should never be reached, but just in case
    if last_exception:
        raise last_exception


def retry_sync(
    func: Callable,
    *args,
    max_attempts: Optional[int] = None,
    base_delay: Optional[float] = None,
    max_delay: Optional[float] = None,
    exponential_base: Optional[float] = None,
    jitter: Optional[bool] = None,
    retryable_exceptions: Optional[Tuple[Type[Exception], ...]] = None,
    on_retry: Optional[Callable[[int, Exception], None]] = None,
    **kwargs
) -> Any:
    """
    Sync function to retry a function call with exponential backoff.
    
    Args:
        func: Function to retry
        *args: Positional arguments for the function
        max_attempts: Maximum number of attempts
        base_delay: Base delay in seconds
        max_delay: Maximum delay in seconds
        exponential_base: Base for exponential backoff
        jitter: Whether to add random jitter
        retryable_exceptions: Tuple of exception types that should trigger retry
        on_retry: Callback function called on each retry attempt
        **kwargs: Keyword arguments for the function
    
    Returns:
        Result of the function call
    """
    if max_attempts is None:
        max_attempts = config.retry.max_attempts
    if retryable_exceptions is None:
        retryable_exceptions = DEFAULT_RETRYABLE_EXCEPTIONS
    
    last_exception = None
    
    for attempt in range(1, max_attempts + 1):
        try:
            return func(*args, **kwargs)
        except retryable_exceptions as e:
            last_exception = e
            
            if attempt == max_attempts:
                logger.error(
                    f"Function {func.__name__} failed after {max_attempts} attempts. "
                    f"Last error: {e}"
                )
                raise
            
            delay = calculate_delay(
                attempt, base_delay, max_delay, exponential_base, jitter
            )
            
            logger.warning(
                f"Function {func.__name__} failed on attempt {attempt}/{max_attempts}. "
                f"Retrying in {delay:.2f}s. Error: {e}"
            )
            
            if on_retry:
                on_retry(attempt, e)
            
            time.sleep(delay)
        except Exception as e:
            # Non-retryable exception, re-raise immediately
            logger.error(f"Function {func.__name__} failed with non-retryable error: {e}")
            raise
    
    # This should never be reached, but just in case
    if last_exception:
        raise last_exception
