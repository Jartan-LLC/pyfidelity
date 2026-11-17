# Exception Handling Development Guide

This guide explains the internal exception handling architecture for Pyfidelity developers.

## Architecture Overview

The exception handling system follows these principles:

1. **Module Boundary Enforcement**: External exceptions are wrapped at public method boundaries
2. **Context Preservation**: All relevant debugging information is preserved in the exception context
3. **Exception Chaining**: Original exceptions are properly chained using `raise ... from`
4. **No Information Loss**: Full tracebacks and context are maintained for debugging

## Exception Hierarchy

```text
FidelityAPIError (base)
├── AuthenticationError
│   └── TwoFactorRequiredError
│       ├── SMSCodeRequiredError
│       ├── TOTPCodeRequiredError
│       └── AppNotificationRequiredError
├── TradingError
├── AccountError
├── BrowserError
├── NetworkError
├── ValidationError
└── ConfigurationError
```

## Exception Decorators

### Overview

Exception decorators automatically wrap external exceptions at module boundaries:

```python
from pyfidelity.utils.exception_handlers import browser_operation


class AsyncBrowserManager:
    @browser_operation("navigate")
    async def goto(self, url: str) -> None:
        # If Playwright raises TimeoutError, it's automatically
        # wrapped as BrowserError with context
        await self.page.goto(url)
```

### Available Decorators

#### `@wrap_exceptions(exception_class, operation)`

Generic decorator for any module:

```python
from pyfidelity.utils.exception_handlers import wrap_exceptions
from pyfidelity.exceptions import NetworkError


@wrap_exceptions(NetworkError, "fetch_data")
async def fetch_data(url: str):
    # External exceptions wrapped as NetworkError
    response = await session.get(url)
    return response.json()
```

#### Module-Specific Decorators

- `@browser_operation(operation)` - Wraps as BrowserError
- `@auth_operation(operation)` - Wraps as AuthenticationError
- `@trading_operation(operation)` - Wraps as TradingError
- `@account_operation(operation)` - Wraps as AccountError

### Decorator Rules

1. **Only apply to PUBLIC methods** - Don't decorate internal helpers
2. **Already-wrapped exceptions pass through** - Prevents double-wrapping
3. **Full logging at boundaries** - Includes traceback via `exc_info=True`
4. **Automatic context building** - Extracts safe parameter data
5. **Business logic exceptions are logged** - Uses `decorator_wrapped` marker to distinguish

### How Decorators Handle Exceptions

The decorators use a `decorator_wrapped` marker to distinguish between:

- **Business logic exceptions**: Raised intentionally in our code (logged)
- **Decorator-wrapped exceptions**: Already wrapped by a decorator (not re-logged)

The snippet below is simplified from the decorators in `pyfidelity.utils.exception_handlers`:
`operation` is the decorator's argument, and `_log_extra()` is a private helper in that module
that puts a cleaned copy of the context under the record's `context` key.

```python
# When a decorator wraps an external exception:
wrapped = BrowserError("Browser operation failed")
wrapped.decorator_wrapped = True  # Marked as decorator-created

# When checking if we should log:
except BrowserError as exc:
    if exc.decorator_wrapped:
        # Already wrapped and logged - just re-raise
        raise
    else:
        # Business logic exception - log its class and a cleaned copy of its context
        logger.exception(
            "Exception in %s: %s",
            operation,
            type(exc).__name__,
            extra=_log_extra(exc.context),
        )
        raise
```

This ensures that:

- External exceptions are logged once when wrapped
- Business logic exceptions are logged when they occur
- Already-wrapped exceptions aren't logged multiple times

## Exception Design Patterns

### 1. Context Over Subclasses

Instead of creating many specific exception classes, use context:

```python
# DON'T do this:
class InsufficientFundsError(TradingError):
    pass


class RestrictedAccountError(TradingError):
    pass


# DO this:
raise TradingError(
    "Order failed: insufficient funds",
    operation="place_order",
    context={"insufficient_funds": True, "account_number": account, "required_amount": amount},
)
```

### 2. Proper Exception Chaining

Always use `raise ... from` for exception chaining:

```python
# DON'T do this:
try:
    result = await external_api_call()
except ExternalError as e:
    raise OurError(f"Failed: {e}")  # Loses chain!

# DO this:
try:
    result = await external_api_call()
except ExternalError as e:
    raise OurError("Operation failed", operation="api_call") from e  # Preserves chain!
```

### 3. Data Sanitization

Sensitive data must be sanitized in exceptions:

```python
# Implement to_safe_dict() for models
class Order:
    def to_safe_dict(self) -> dict:
        return {
            "account_suffix": self.account_number[-4:],  # Only last 4
            "symbol": self.symbol,
            "quantity": str(self.quantity),
            # Don't include: passwords, full account numbers, etc.
        }
```

`_build_safe_context()` in `pyfidelity.utils.exception_handlers` builds a wrapped exception's
context from the method's arguments. It stores `to_safe_dict()` for an argument that has one,
stores a str, int, float or bool argument unless its parameter name is in that function's list of
sensitive names, and leaves out every other argument. A new parameter that holds a secret needs its
name added to that list.

`test_decorated_methods_put_only_reviewed_parameters_in_error_context` in `tests/test_redaction.py`
covers the methods decorated with `@auth_operation`, `@trading_operation`, `@account_operation` or
`@wrap_exceptions`, and fails when one gains a parameter whose annotation allows a str, int, float
or bool and whose name is neither a sensitive name nor on the test's `CONTEXT_SAFE_PARAMETERS`. To
make it pass, add the name to the sensitive names, or, if the parameter holds no credential, to
`CONTEXT_SAFE_PARAMETERS`. The test also fails on a `CONTEXT_SAFE_PARAMETERS` entry that is also a
sensitive name, or that is not the name of a parameter allowing a str, int, float or bool on any
decorated method; remove that entry.

### 4. Module Boundary Example

Here's a complete example showing proper boundary enforcement:

```python
# browser.py - Low level module
from pyfidelity.utils.exception_handlers import browser_operation


class AsyncBrowserManager:
    @browser_operation("navigate")
    async def goto(self, url: str) -> None:
        """Navigate to URL.

        Raises:
            BrowserError: If navigation fails or times out.
        """
        # Playwright exceptions automatically wrapped
        await self.page.goto(url)
        await self.wait_for_loading()


# auth.py - Higher level module using browser
from pyfidelity.utils.exception_handlers import auth_operation


class AsyncAuthModule:
    @auth_operation("login")
    async def login(self, username: str, password: str) -> bool:
        """Login to Fidelity.

        Raises:
            AuthenticationError: If login fails.
            BrowserError: If browser operations fail.
        """
        # Decorator handles ALL exception wrapping
        # - BrowserError passes through unchanged
        # - AuthenticationError passes through unchanged
        # - Any other exceptions get wrapped as AuthenticationError

        await self.browser.goto(LOGIN_URL)  # May raise BrowserError

        # Our logic that might fail
        if invalid_credentials:
            # Raise our own exception type
            raise AuthenticationError(
                "Invalid credentials", operation="login", context={"invalid_credentials": True}
            )

        # No try/except needed! The decorator handles it all
```

## Testing Exception Handling

### 1. Test Exception Wrapping

```python
@pytest.mark.asyncio
async def test_playwright_timeout_wrapped():
    browser = AsyncBrowserManager()

    with patch.object(browser, "page") as mock_page:
        mock_page.goto = AsyncMock(side_effect=PlaywrightTimeoutError("Timeout"))

        with pytest.raises(BrowserError) as exc_info:
            await browser.goto("https://example.com")

        # Verify wrapping
        assert exc_info.value.operation == "navigate"
        assert isinstance(exc_info.value.__cause__, PlaywrightTimeoutError)
```

### 2. Test Exception Context

```python
def test_trading_error_context():
    exc = TradingError(
        "Order failed",
        operation="place_order",
        context={"insufficient_funds": True, "account_number": "123456789", "symbol": "AAPL"},
    )

    assert exc.context["insufficient_funds"] is True
    assert exc.operation == "place_order"
    assert "Insufficient funds" in str(exc)
```

### 3. Test Exception Chaining

```python
def test_exception_chaining():
    original = ValueError("Original error")

    try:
        raise original
    except ValueError as e:
        try:
            raise BrowserError("Browser failed") from e
        except BrowserError as browser_err:
            chain = browser_err.get_exception_chain()
            assert len(chain) == 2
            assert chain[0] == browser_err
            assert chain[1] == original
```

### 4. Test Data Sanitization

```python
def test_order_sanitization():
    order = Order(account_number="123456789012", symbol="AAPL", quantity=10, action=OrderAction.BUY)

    safe_dict = order.to_safe_dict()

    # Only last 4 digits shown
    assert safe_dict["account_suffix"] == "9012"
    assert "account_number" not in safe_dict
```

## Adding New Exceptions

When adding a new exception type:

1. **Determine if it's really needed** - Can context distinguish the error instead?

2. **Choose the right parent class**:

   ```python
   class NewError(FidelityAPIError):  # For new categories
   class NewAuthError(AuthenticationError):  # For auth-specific
   ```

3. **Add context helpers if needed**:

   ```python
   class NewError(FidelityAPIError):
       def __str__(self) -> str:
           msg = self.message
           if self.context.get("special_field"):
               msg += f" (Special: {self.context['special_field']})"
           return msg
   ```

4. **Update documentation**:
   - Add to `src/pyfidelity/__init__.py` exports
   - Update `docs/exceptions.md` user guide
   - Add to exception reference table

5. **Create decorator if new module**:

   ```python
   def new_module_operation(operation: str):
       from ..exceptions import NewModuleError

       return functools.wraps(wrap_exceptions(NewModuleError, operation))
   ```

## Common Pitfalls

### 1. Double Wrapping

```python
# WRONG - Manual wrapping when decorator already does it
@auth_operation("login")
async def login(self, username: str, password: str):
    try:
        await self.browser.goto(LOGIN_URL)
    except Exception as e:
        # DON'T DO THIS! Decorator already wraps exceptions!
        raise AuthenticationError("Login failed") from e


# RIGHT - Let the decorator handle wrapping
@auth_operation("login")
async def login(self, username: str, password: str):
    # Decorator handles all wrapping automatically
    await self.browser.goto(LOGIN_URL)

    # Only manually raise for business logic errors
    if invalid_credentials:
        raise AuthenticationError(
            "Invalid credentials", operation="login", context={"invalid_credentials": True}
        )
```

### 2. Losing Context

```python
# WRONG - Loses original exception
except Exception as e:
    raise OurError(f"Failed: {e}")

# RIGHT - Preserves chain
except Exception as e:
    raise OurError("Failed", operation="op") from e
```

### 3. Exposing Sensitive Data

```python
from pyfidelity.exceptions import TradingError, mask_account

# WRONG - The message, and every traceback that shows it, holds the full account
raise TradingError(
    f"Account {account_number} is restricted",
    context={"account_number": account_number},
)

# RIGHT - Mask it in the message; context keeps the full value for the caller
raise TradingError(
    f"Account {mask_account(account_number)} is restricted",
    context={"account_number": account_number},
)
```

A URL in a message goes through `url_without_query()`. The decorators log a copy of `context`
cleaned by `_loggable()`, so the raised exception's `context` can keep full values.

### 4. Over-Specific Exceptions

```python
# WRONG - Too many exception classes
class InvalidSymbolError(TradingError):
    pass


class InvalidQuantityError(TradingError):
    pass


class InvalidPriceError(TradingError):
    pass


# RIGHT - Use ValidationError with context
raise ValidationError("Invalid input", context={"field": "symbol", "value": symbol})
```

## Logging Best Practices

### 1. Log at Boundaries

```python
@browser_operation("navigate")
async def goto(self, url: str):
    # Decorator logs with full traceback
    await self.page.goto(url)
```

### 2. Include Context in Logs

`_loggable()` is private to pyfidelity, so this example is for pyfidelity's own code. App code
passes the values it logs through `mask_account()` and `url_without_query()`, as
[Exception Context](../exceptions.md#exception-context) shows.

```python
from pyfidelity.utils.exception_handlers import _loggable

logger.error(
    f"Trading failed: {exc}",
    extra={
        "operation": exc.operation,
        "context": _loggable(exc.context),  # context holds full account numbers and URLs
        "timestamp": exc.timestamp.isoformat(),
    },
    exc_info=True,  # Full traceback
)
```

### 3. Don't Log Already-Wrapped

```python
except BrowserError:
    # Already logged at boundary, just re-raise
    raise
```

## Checklist for Exception Handling

When implementing exception handling:

- [ ] Apply decorator to PUBLIC methods only
- [ ] Use proper exception type for the module
- [ ] Include operation name in decorator
- [ ] Use `raise ... from` for chaining
- [ ] Mask account numbers and drop URL queries in messages (`mask_account()`, `url_without_query()`)
- [ ] Update method docstring with Raises section
- [ ] Don't catch and re-wrap already wrapped exceptions
- [ ] Test exception wrapping and context
- [ ] Document any new exception types

## Example: Complete Module Implementation

```python
"""
Example module showing proper exception handling.
"""

from ..exceptions import ExampleError
from ..utils.exception_handlers import wrap_exceptions
from ..utils.logging import get_logger

logger = get_logger(__name__)


# Create module-specific decorator
def example_operation(operation: str):
    return wrap_exceptions(ExampleError, operation)


class AsyncExampleModule:
    """Example module with proper exception handling."""

    def __init__(self, browser_manager):
        self.browser = browser_manager

    @example_operation("public_method")
    async def public_method(self, param: str) -> str:
        """
        Public API method with exception wrapping.

        Args:
            param: Example parameter.

        Returns:
            Processed result.

        Raises:
            ExampleError: If operation fails.
            ValidationError: If param is invalid.
            BrowserError: If browser operations fail.
        """
        # Validation can raise ValidationError
        self._validate_param(param)

        # Browser operations can raise BrowserError
        await self.browser.goto(f"https://example.com/{param}")

        # Internal processing
        result = await self._internal_helper(param)

        # Business logic errors
        if not result:
            raise ExampleError(
                "Operation failed: no result",
                operation="public_method",
                context={"param": param, "no_result": True},
            )

        return result

    async def _internal_helper(self, param: str) -> str:
        """
        Internal helper - NO decorator.

        Internal methods don't need decorators since they're
        not part of the public API boundary.
        """
        # Do internal processing
        return param.upper()

    def _validate_param(self, param: str) -> None:
        """Validate parameter - can raise ValidationError."""
        if not param:
            raise ValidationError(
                "Parameter cannot be empty", context={"field": "param", "requirement": "non-empty"}
            )
```

This architecture ensures consistent, debuggable exception handling throughout the library while maintaining clean module boundaries and preserving all error context.
