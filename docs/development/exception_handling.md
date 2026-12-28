# Exception Handling Development Guide

This guide explains the internal exception handling architecture for Pyfidelity developers.

## Architecture Overview

The exception handling system follows these principles:

1. **Module Boundary Enforcement**: External exceptions are wrapped at public method boundaries
2. **A Class per Condition**: What a caller acts on is a class or a typed attribute; the context holds only information for logs and bug reports
3. **Exception Chaining**: Original exceptions are properly chained using `raise ... from`
4. **Nothing Private Gets Out**: An exception from outside pyfidelity keeps its class, its traceback, its links and only the text listed under [What a foreign exception keeps](#what-a-foreign-exception-keeps)

## Exception Hierarchy

```text
FidelityAPIError (base)
├── AuthenticationError
│   ├── SessionExpiredError
│   ├── SessionStateError
│   ├── InvalidCredentialsError
│   ├── RateLimitedError
│   ├── LoginPageChangedError (also a PageChangedError)
│   └── TwoFactorRequiredError
│       ├── SMSCodeRequiredError
│       ├── TOTPCodeRequiredError
│       ├── AppNotificationRequiredError
│       ├── AppNotificationFailedError
│       └── TwoFactorCodeRejectedError
├── AccountError
│   └── AccountPageChangedError (also a PageChangedError)
├── TradingError
│   ├── OrderRejectedError
│   ├── TicketMismatchError
│   ├── SymbolNotFoundError
│   └── TradingPageChangedError (also a PageChangedError)
├── OrderMayBePlacedError
├── PageChangedError
├── ValidationError
└── BrowserError
    └── BrowserTimeoutError
```

## Exception Decorators

### Overview

Exception decorators automatically wrap external exceptions at module boundaries:

```python
from pyfidelity._utils.exception_handlers import browser_operation


class AsyncBrowserManager:
    @browser_operation("goto")
    async def goto(self, url: str) -> None:
        # If Playwright raises TimeoutError, it's automatically
        # wrapped as BrowserTimeoutError with context
        await self.page.goto(url)
```

### Available Decorators

#### `@wrap_exceptions(exception_class, operation)`

Generic decorator for any module:

```python
from pyfidelity._utils.exception_handlers import wrap_exceptions
from pyfidelity.exceptions import AccountError


@wrap_exceptions(AccountError, "fetch_data")
async def fetch_data(url: str):
    # External exceptions wrapped as AccountError
    response = await session.get(url)
    return response.json()
```

#### Module-Specific Decorators

- `@browser_operation(operation)` - Wraps as BrowserError, or BrowserTimeoutError for a Playwright timeout. `keeps_text=True` is for `start()` alone, see [What a foreign exception keeps](#what-a-foreign-exception-keeps)
- `@auth_operation(operation)` - Wraps as AuthenticationError
- `@trading_operation(operation)` - Wraps as TradingError
- `@account_operation(operation)` - Wraps as AccountError

### Decorator Rules

1. **Only apply to PUBLIC methods** - Don't decorate internal helpers
2. **Already-wrapped exceptions pass through** - Prevents double-wrapping
3. **Full logging at boundaries** - Includes traceback via `exc_info=True`
4. **Automatic context building** - Extracts safe parameter data
5. **Business logic exceptions are logged** - Uses the private `_decorator_wrapped` marker to distinguish. A 2FA request (`TwoFactorRequiredError` and its subclasses) and a `ValidationError` are outcomes the caller handles, so they are logged at DEBUG without a traceback
6. **Foreign exceptions are cleaned in place before they are logged** - No code after the decorator may read their text

### What a foreign exception keeps

Playwright quotes the page in its errors: account numbers, names, balances and what was typed. A
decode error keeps its whole input. So before a decorator logs or chains anything, it cleans every
exception from outside pyfidelity that the error leads to, through causes, contexts and groups. Each
stays the same object, with its class, traceback and links. Its notes go, its other attributes become
`None`, and its text becomes:

| Exception | Text kept |
|---|---|
| Playwright's | The operation with a time limit, a network code such as `NS_ERROR_UNKNOWN_HOST`, or that the page or browser was closed; nothing if the message starts another way |
| `JSONDecodeError`, `UnicodeDecodeError`, `UnicodeEncodeError` | The reason and the position |
| `OSError` | All of it: the system's reason and the path |
| Any other | None |

- **While the browser starts, everything is kept.** The user needs that text to fix an installation,
  and no page is loaded. `@browser_operation("start", keeps_text=True)` does it, for what fails in the
  method or in a decorated call it makes, and later decorators respect it. Use it nowhere else.
- **What the caller was already handling isn't touched.** Python links it as a context when a call is
  made in an `except` block, but it is the caller's.
- **A group's own message stays**, because Python makes it read-only. Its members are cleaned.
- **Decide by class, not by text.** After the decorator the text may be gone, so pyfidelity's own error
  has to say what failed: its context names the selector and the address.

An error that passes no decorator isn't cleaned. `tests/test_leak_check.py` brings every public call to
each failure and fails when a planted value comes out.

### How Decorators Handle Exceptions

The decorators use a private `_decorator_wrapped` marker to distinguish between:

- **Business logic exceptions**: Raised intentionally in our code (logged; at DEBUG without a traceback for a 2FA request or a `ValidationError`)
- **Decorator-wrapped exceptions**: Already wrapped by a decorator (not re-logged)

The snippet below is simplified from the decorators in `pyfidelity._utils.exception_handlers`:
`operation` is the decorator's argument.

```python
# First, in both cases:
call.clean(error)  # Cleans every foreign exception it leads to

# When a decorator wraps an external exception:
wrapped = BrowserError("Browser operation failed")
_mark_logged(wrapped)  # Sets _decorator_wrapped: a decorator created and logged it

# When checking if we should log:
except BrowserError as exc:
    if _was_logged(exc):
        # Already wrapped and logged - just re-raise
        raise
    else:
        # Business logic exception - log its class and its context: at DEBUG without a
        # traceback for a 2FA request or a ValidationError, otherwise at ERROR with one
        _log_passed_on(logger, operation, exc)
        raise
```

This ensures that:

- External exceptions are cleaned, then logged once when wrapped
- Business logic exceptions are logged when they occur
- Already-wrapped exceptions aren't logged multiple times

## Exception Design Patterns

### 1. A Class per Condition

A condition a caller acts on (log in again, fix the input, stop retrying) is a class, or a typed
attribute where one class covers several, as `OrderRejectedError.reason` does. `context` is untyped,
and its keys can change in any release, so nothing a caller needs may exist only there.

```python
# WRONG - a caller has to know the key
raise TradingError("Order failed", context={"insufficient_funds": True})

# RIGHT
raise OrderRejectedError(
    "Order failed: insufficient funds",
    reason=OrderRejection.INSUFFICIENT_FUNDS,
    operation="place_order",
    context={"account_number": account_number},
)
```

A failure that isn't a condition of its own keeps its area's class (`AccountError`, `TradingError`).

A `PageChangedError` subclass is only for a certain mismatch: pyfidelity has the page or response,
and a part it reads is missing or of the wrong kind. An element timeout, an HTTP error and a body
that isn't JSON aren't one, as a slow page or an outage explains them too.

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
from pyfidelity._redaction import mask_account


# Implement to_safe_dict() for models
class Order:
    def to_safe_dict(self) -> dict:
        return {
            "account_suffix": mask_account(self.account_number),  # ***5678
            "symbol": self.symbol,
            "quantity": str(self.quantity),
            # Don't include: passwords, full account numbers, etc.
        }
```

`_build_safe_context()` in `pyfidelity._utils.exception_handlers` builds a wrapped exception's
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
from pyfidelity._utils.exception_handlers import browser_operation


class AsyncBrowserManager:
    @browser_operation("goto")
    async def goto(self, url: str) -> None:
        """Navigate to URL.

        Raises:
            BrowserError: If navigation fails or times out.
        """
        # Playwright exceptions automatically wrapped
        await self.page.goto(url)
        await self.wait_for_loading()


# auth.py - Higher level module using browser
from pyfidelity._utils.exception_handlers import auth_operation


class AsyncAuthModule:
    @auth_operation("login")
    async def login(self, username: str, password: str) -> None:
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
            raise InvalidCredentialsError("Invalid username or password", operation="login")

        # No try/except needed! The decorator handles it all
```

## Testing Exception Handling

### 1. Test Exception Wrapping

```python
@pytest.mark.asyncio
async def test_playwright_timeout_wrapped():
    browser = AsyncBrowserManager(ClientSettings())

    with patch.object(browser, "page") as mock_page:
        mock_page.goto = AsyncMock(side_effect=PlaywrightTimeoutError("Timeout"))

        with pytest.raises(BrowserTimeoutError) as exc_info:
            await browser.goto("https://example.com")

        # Verify wrapping
        assert exc_info.value.operation == "goto"
        assert isinstance(exc_info.value.__cause__, PlaywrightTimeoutError)
```

### 2. Test the Class and Typed Attributes

Assert what a caller branches on, the class and its typed attributes, rather than the message.

```python
async def test_unowned_sell_is_refused():
    with pytest.raises(OrderRejectedError) as exc_info:
        await check_preview(browser, entered_sell_order)

    assert exc_info.value.reason is OrderRejection.POSITION_NOT_OWNED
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
            assert browser_err.__cause__ is original
```

### 4. Test Data Sanitization

```python
def test_order_sanitization():
    order = Order(
        account_number="123456789012",
        symbol="AAPL",
        quantity=Decimal(10),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
    )

    safe_dict = order.to_safe_dict()

    # Only last 4 digits shown
    assert safe_dict["account_suffix"] == "***9012"
    assert "account_number" not in safe_dict
```

## Adding New Exceptions

Add a class when a caller would do something different on catching it.

1. In `src/pyfidelity/exceptions.py`, make it a subclass of the class its condition raises today, so
   existing handlers still catch it. Its docstring says what the caller does. A typed attribute is a
   keyword argument with a default, so the class still builds from its message alone and can be
   copied and pickled.
2. Export it from `src/pyfidelity/__init__.py`.
3. Raise it where the condition occurs, and name it in the `Raises:` sections of the methods it
   reaches. Write the class in the call itself, `raise NewError(...)`: the test below doesn't see one
   held in a variable.
4. Add its row to the table in `docs/exceptions.md`, in its area's block, with its typed attributes.

`tests/test_exception_docs.py` compares the exported classes, the raise sites and the table, and
fails when one of them is missing. A class exported before anything raises it goes in that test's
`WAITING_FOR_A_RAISE_SITE`, with the issue that will raise it, and gets no row. The change that raises
it removes that entry and adds the row.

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
        raise InvalidCredentialsError("Invalid username or password", operation="login")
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
from pyfidelity._redaction import mask_account
from pyfidelity.exceptions import OrderRejectedError, OrderRejection

# WRONG - The message, and every traceback that shows it, holds the full account
raise OrderRejectedError(
    f"Account {account_number} is restricted",
    reason=OrderRejection.ACCOUNT_RESTRICTED,
    context={"account_number": account_number},
)

# RIGHT - Mask it in the message; the exception masks it in its context
raise OrderRejectedError(
    f"Account {mask_account(account_number)} is restricted",
    reason=OrderRejection.ACCOUNT_RESTRICTED,
    context={"account_number": account_number},
)
```

A URL in a message goes through `url_without_query()`, and the text of a Fidelity dialog through
`dialog_text_without_numbers()`, both from `pyfidelity._redaction`, in the message and the context alike.

`FidelityAPIError` cleans its context when it is built, nested dictionaries included: a value whose
key ends in `account_number` is masked, and one whose key is `url` or ends in `_url` loses its query.
It doesn't clean lists or values under other keys, nor a key set on `context` afterwards. Never put a
balance in a message or a context: name the field and the type of the value found.

### 4. Over-Specific Exceptions

```python
# WRONG - a caller fixes the input either way
class InvalidSymbolError(ValidationError):
    pass


class InvalidQuantityError(ValidationError):
    pass


# RIGHT
raise ValidationError(f"Invalid symbol format: {symbol}")
```

## Logging Best Practices

### 1. Log at Boundaries

```python
@browser_operation("goto")
async def goto(self, url: str):
    # Decorator logs with full traceback
    await self.page.goto(url)
```

### 2. Include Context in Logs

Put the context under one key. Passed as `extra` itself, a context key that is also a record
attribute (`module`, `name`, `msg`) makes `logging` raise `KeyError`.

```python
logger.error(
    f"Trading failed: {exc}",
    extra={
        "context": exc.context,
        "operation": exc.operation,
        "timestamp": exc.timestamp.isoformat(),
    },
    exc_info=True,  # Full traceback
)
```

### 3. Log a Caught Error's Class

```python
# WRONG - its text can quote the page, or name what the call was given
except Exception as e:
    logger.debug("The check failed: %s", e)

# RIGHT
except Exception as e:
    logger.debug("The check failed: %s", type(e).__name__)
```

### 4. Don't Log Already-Wrapped

```python
except BrowserError:
    # Already logged at boundary, just re-raise
    raise
```

## Checklist for Exception Handling

When implementing exception handling:

- [ ] Apply decorator to PUBLIC methods only
- [ ] Raise the class whose condition it is, not the module's general one
- [ ] Include operation name in decorator
- [ ] Use `raise ... from` for chaining
- [ ] Log a caught error's class, not the error
- [ ] Mask account numbers and drop URL queries in messages (`mask_account()`, `url_without_query()`)
- [ ] Update method docstring with Raises section
- [ ] Don't catch and re-wrap already wrapped exceptions
- [ ] Test exception wrapping and context
- [ ] Give a new exception class its row in `docs/exceptions.md`

## Example: Complete Module Implementation

```python
"""
Example module showing proper exception handling.
"""

from pyfidelity._utils.exception_handlers import wrap_exceptions
from pyfidelity._utils.logging import get_logger
from pyfidelity.exceptions import ExampleError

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
                "Operation failed: no result", operation="public_method", context={"param": param}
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
            raise ValidationError("Parameter cannot be empty")
```

This architecture ensures consistent, debuggable exception handling throughout the library while maintaining clean module boundaries, and keeps private values out of errors and logs.
