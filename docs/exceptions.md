# Exception Handling Guide

This guide explains how to handle exceptions when using the Pyfidelity library.

## Exception Hierarchy

All Pyfidelity exceptions inherit from `FidelityAPIError`, making it easy to catch all library exceptions:

```python
from pyfidelity import FidelityAsyncClient, FidelityAPIError

try:
    async with FidelityAsyncClient() as client:
        await client.login("username", "password")
except FidelityAPIError as e:
    print(f"Error: {e}")
    print(f"Operation: {e.operation}")
    print(f"Context: {e.context}")
```

## Main Exception Categories

### Authentication Exceptions

```python
from pyfidelity import (
    AuthenticationError,
    TwoFactorRequiredError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    AppNotificationRequiredError,
)

try:
    await client.login("username", "password")
except SMSCodeRequiredError:
    # SMS verification needed
    code = input("Enter SMS code: ")
    await client.submit_2fa(code)
except TOTPCodeRequiredError:
    # TOTP app code needed
    code = input("Enter TOTP code: ")
    await client.submit_2fa(code)
except AppNotificationRequiredError:
    # App notification sent
    print("Please approve the notification on your device")
    await asyncio.sleep(10)
    await client.confirm_2fa()
except AuthenticationError as e:
    # Other auth errors (wrong password, rate limit, etc.)
    if e.context.get("rate_limited"):
        print("Too many login attempts. Please wait.")
    elif e.context.get("invalid_credentials"):
        print("Invalid username or password")
```

### Trading Exceptions

```python
from pyfidelity import Order, TradingError

try:
    order = await client.place_order(
        Order(
            account_number="123456", symbol="AAPL", quantity=10, action="buy", order_type="market"
        )
    )
except TradingError as e:
    # Check specific error conditions via context
    if e.context.get("insufficient_funds"):
        print("Not enough money in account")
    elif e.context.get("position_not_owned"):
        print("Cannot sell - you don't own this stock")
    elif e.context.get("account_restricted"):
        print("Account is restricted from trading")
    elif e.context.get("invalid_order"):
        print(f"Order validation failed: {e.context.get('reason')}")
    elif e.context.get("account_not_found"):
        print("The trade ticket doesn't list this account")
    else:
        print(f"Trading error: {e}")
```

### Account Exceptions

```python
from pyfidelity import AccountError

try:
    accounts = await client.get_accounts()
except AccountError as e:
    print(f"Failed to retrieve accounts: {e}")
    # Context provides additional details
    if e.context.get("csv_parsing_error"):
        print("Failed to parse account data")
    elif e.context.get("field") in ("total_value", "available_cash"):
        # Fidelity reported the balance as something other than an amount; text
        # shows the value, or only its type for an object or list. A balance
        # it reports without an amount does not raise: it is None.
        print(f"Unreadable {e.context['field']}: {e.context['text']}")
    elif e.context.get("balance_fields_missing"):
        print("Fidelity's response has no balance field: its shape changed")
    elif e.context.get("status_code", 0) >= 400:
        print(f"Fidelity answered with HTTP {e.context['status_code']}")
```

To get every account instead, pass `allow_unreadable_balances=True` to `get_accounts()` or `get_simple_accounts()`. An unreadable balance is then `None`, and the account's `balance_errors` maps its field name to the `AccountError` that would have been raised. These still raise, with or without the option:

- an HTTP error: `AccountError` with `status_code`;
- a request that times out: `BrowserError` with `timeout`;
- a request Fidelity sends to its login page: `AuthenticationError` (see [Session Expiration](#session-expiration));
- a response in which no account has a balance field: `AccountError` with `balance_fields_missing`.

An account whose balance details are not an object has no balance field, so the option covers it only when another account in the response has one.

A balance Fidelity reports without an amount is also `None`, but has no entry in `balance_errors`:

```python
accounts = await client.get_accounts(allow_unreadable_balances=True)
for account in accounts:
    for field, error in account.balance_errors.items():
        print(f"{account.account_number}: unreadable {field}: {error.context['text']}")
```

### Browser Exceptions

```python
from pyfidelity import BrowserError

try:
    await client.login("username", "password")
except BrowserError as e:
    # Browser automation failures
    print(f"Browser error: {e}")
    if e.context.get("timeout"):
        print("Page load timeout - Fidelity might be slow")
    elif e.context.get("not_initialized"):
        print("Browser not started properly")
```

### Validation Exceptions

```python
from pyfidelity import Order, ValidationError

try:
    order = await client.place_order(
        Order(
            account_number="invalid",
            symbol="",  # Empty symbol
            quantity=-10,  # Negative quantity
            action="buy",
            order_type="market",
        )
    )
except ValidationError as e:
    print(f"Invalid input: {e}")
    print(f"Field: {e.context.get('field')}")
    print(f"Requirement: {e.context.get('requirement')}")
```

## Exception Context

All exceptions include a `context` dictionary with additional information:

```python
from pyfidelity.exceptions import mask_account

try:
    await client.place_order(order)
except TradingError as e:
    # Access exception details
    print(f"Message: {e.message}")
    print(f"Operation: {e.operation}")
    print(f"Timestamp: {e.timestamp}")

    # Context provides specific error details
    context = e.context
    account = context.get("account_number")
    print(f"Account: {mask_account(account) if account else None}")
    print(f"Symbol: {context.get('symbol')}")
    print(f"Insufficient funds: {context.get('insufficient_funds')}")
```

An exception's message shows an account number by its last four characters and a URL without its
query, but `context` holds the full values. Before you log or display them, pass them through
`mask_account()` and `url_without_query()` from `pyfidelity.exceptions`, which return them as the
messages show them. The `BrowserError` from a failed `goto()` holds the URL you passed in
`context["target_url"]`; pass it through `url_without_query()` too.

## Exception Chaining

Pyfidelity preserves the original exception chain for debugging:

```python
try:
    await client.login("username", "password")
except FidelityAPIError as e:
    # Get the original exception if wrapped
    original = e.original_exception
    if original:
        print(f"Caused by: {original}")

    # Get full exception chain
    chain = e.get_exception_chain()
    for exc in chain:
        print(f"- {type(exc).__name__}: {exc}")
```

## Best Practices

### 1. Catch Specific Exceptions When Possible

```python
# Good - handles specific 2FA scenarios
try:
    await client.login(username, password)
except SMSCodeRequiredError:
    code = get_sms_code()
    await client.submit_2fa(code)
except TOTPCodeRequiredError:
    code = get_totp_code()
    await client.submit_2fa(code)
except AuthenticationError as e:
    handle_auth_error(e)

# Less ideal - loses specificity
try:
    await client.login(username, password)
except FidelityAPIError as e:
    handle_any_error(e)
```

### 2. Use Context for Error Recovery

```python
async def place_order_with_retry(client, order, max_retries=3):
    for attempt in range(max_retries):
        try:
            return await client.place_order(order)
        except TradingError as e:
            if e.context.get("insufficient_funds"):
                # Can't retry this
                raise
            elif e.context.get("timeout"):
                # Retry on timeout
                if attempt < max_retries - 1:
                    await asyncio.sleep(2**attempt)
                    continue
            raise
```

### 3. Log Exception Details

```python
import logging

from pyfidelity.exceptions import mask_account

try:
    await client.place_order(order)
except TradingError as e:
    # The message is masked; context holds the full account number
    account = e.context.get("account_number")
    logging.error(
        f"Trading failed: {e}",
        extra={
            "operation": e.operation,
            "account": mask_account(account) if account else None,
            "timestamp": e.timestamp.isoformat(),
        },
        exc_info=True,  # Include full traceback
    )
```

### 4. Handle 2FA Flow Gracefully

```python
async def login_with_2fa(client, username, password):
    """Login with automatic 2FA handling."""
    try:
        await client.login(username, password)
        return True
    except AppNotificationRequiredError:
        print("Please approve the notification on your device...")
        await asyncio.sleep(10)

        try:
            await client.confirm_2fa()
            return True
        except SMSCodeRequiredError:
            # Fallback to SMS if app notification times out
            code = input("Enter SMS code: ")
            await client.submit_2fa(code)
            return True
    except (SMSCodeRequiredError, TOTPCodeRequiredError) as e:
        code = input(f"Enter {e.context.get('2fa_type', '2FA')} code: ")
        await client.submit_2fa(code)
        return True
    except AuthenticationError as e:
        print(f"Login failed: {e}")
        return False
```

## Common Error Scenarios

### Rate Limiting

Fidelity blocks logins from devices it does not recognize, and the block
typically lasts a day or more. A browser Fidelity already knows can still log in
from the same network meanwhile. Every attempt while blocked can extend it, so
do not retry automatically.

Keep the session file between runs and log in as rarely as possible: restore the
saved session first, and log in only when that fails. A new login starts from
the device cookies and browser fingerprint in the session file, and `close()`
saves the cookies Fidelity rotated during the run, so the client stays a device
Fidelity has seen before.

```python
client = await FidelityAsyncClient.open(session_file_path=session_file)
if not await client.load_session():
    try:
        await client.login(username, password, save_session=True)
    except AuthenticationError as e:
        if e.context.get("rate_limited"):
            # Stop here; retry manually after the block lifts, not in a loop.
            raise
```

### Session Expiration

```python
try:
    accounts = await client.get_accounts()
except AuthenticationError as e:
    if e.context.get("session_validation_error"):
        # Session expired, need to re-login
        await client.login(username, password)
        accounts = await client.get_accounts()
```

`get_accounts()`, `get_simple_accounts()`, `get_account_numbers()` and `get_current_price()` raise `AuthenticationError` when the request they make ends on Fidelity's login page. An HTTP error, 401 and 403 included, raises `AccountError` or `TradingError` with `status_code` instead.

### Order Validation

```python
try:
    order = await client.place_order(
        Order(
            account_number=account,
            symbol=symbol,
            quantity=qty,
            action="buy",
            order_type="limit",
            limit_price=None,  # Oops, forgot price
        )
    )
except TradingError as e:
    if e.context.get("invalid_order"):
        reason = e.context.get("reason")
        if reason == "missing_limit_price":
            # Retry with price
            order = await client.place_order(
                Order(
                    account_number=account,
                    symbol=symbol,
                    quantity=qty,
                    action="buy",
                    order_type="limit",
                    limit_price=100.00,
                )
            )
```

## Exception Reference

| Exception | When Raised | Key Context Fields |
|-----------|------------|-------------------|
| **AuthenticationError** | Login failures, session issues | `invalid_credentials`, `rate_limited`, `session_validation_error` |
| **TwoFactorRequiredError** | 2FA needed (base class) | `2fa_required`, `2fa_type` |
| **SMSCodeRequiredError** | SMS verification needed | `2fa_type: "sms"` |
| **TOTPCodeRequiredError** | TOTP app code needed | `2fa_type: "totp"` |
| **AppNotificationRequiredError** | App approval needed | `2fa_type: "app_notification"` |
| **TradingError** | Order/trading failures, quotes Fidelity doesn't return | `insufficient_funds`, `position_not_owned`, `account_restricted`, `invalid_order`, `symbol`, `quoted_symbol`, `error_code`, `error_text`, `last_price`, `status_code`, `csurf_token_missing`, `account_not_found` |
| **AccountError** | Account data retrieval issues, unreadable balances | `account_number`, `not_found`, `access_denied`, `field`, `text`, `status_code`, `csrf_token_missing`, `balance_fields_missing` |
| **BrowserError** | Browser automation failures, including no usable Camoufox browser fetched (none, or an outdated one) | `url`, `target_url`, `selector`, `timeout`, `not_initialized`, `already_open`, `browser_not_fetched`, `off_origin` |
| **ValidationError** | Input validation failures | `field`, `value`, `requirement` |
| **NetworkError** | Network/connection issues | `status_code`, `url` |
| **ConfigurationError** | Configuration problems | Various config-specific fields |

## Debugging Tips

1. **Enable debug logging** to see full exception details:

   ```python
   import logging

   logging.basicConfig(level=logging.DEBUG)
   ```

2. **Access the full exception chain** for root cause analysis:

   ```python
   except FidelityAPIError as e:
       for exc in e.get_exception_chain():
           print(f"{type(exc).__name__}: {exc}")
   ```

3. **Check context for specific error conditions** rather than parsing messages:

   ```python
   # Good
   if e.context.get("insufficient_funds"):
       handle_insufficient_funds()

   # Avoid
   if "insufficient funds" in str(e):
       handle_insufficient_funds()
   ```

4. **Use exception timestamps** for correlating with logs:

   ```python
   except FidelityAPIError as e:
       print(f"Error at {e.timestamp.isoformat()}: {e}")
