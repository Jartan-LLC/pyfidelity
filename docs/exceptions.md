# Exception Handling Guide

Which exception to catch when a pyfidelity call fails, and what to do about it.

## Which exception to catch

Every exception pyfidelity raises is a `FidelityAPIError`, and each is imported from `pyfidelity`.
A class nearer the bottom of the hierarchy says more: `SessionExpiredError` is also an
`AuthenticationError`, so put the specific `except` first.

| What happened | Class to catch | What to do | Typed attributes |
|---|---|---|---|
| **Login and session** | | | |
| Fidelity ended the session; `load_session()` and `validate_session()` return `False` instead | `SessionExpiredError` | Log in again | |
| There is no session to use or save: not logged in, no `session_file_path`, or a session file that can't be read, written or deleted | `SessionStateError` | Log in, or set `session_file_path`; for the file, see [Session file errors](#session-file-errors) | |
| Wrong username or password | `InvalidCredentialsError` | Correct them before trying again | |
| Fidelity is refusing logins | `RateLimitedError` | Stop; see [Rate Limiting](#rate-limiting) | |
| Fidelity sent a code by SMS | `SMSCodeRequiredError` | Pass the code to `submit_2fa()` | |
| Fidelity wants an authenticator app's code | `TOTPCodeRequiredError` | Pass the code to `submit_2fa()` | |
| Fidelity sent a notification to its app | `AppNotificationRequiredError` | Approve it, then call `confirm_2fa()` | |
| Any of these three, or a 2FA page pyfidelity doesn't know | `TwoFactorRequiredError` | Catch the three first; report a page that is none of them | |
| Any other login or session failure | `AuthenticationError` | Read the message and `__cause__` | |
| **Accounts** | | | |
| An account page, response or positions file no longer has the shape pyfidelity reads | `AccountPageChangedError` | Don't retry; report it | |
| Any other failure to read accounts, balances or positions, such as an HTTP error, or a positions download that is empty or has a damaged row | `AccountError` | Read the message; an HTTP error may be an outage; for the download, see [Failed positions downloads](#failed-positions-downloads) | |
| **Orders and quotes** | | | |
| Fidelity's preview refused the order, or showed a warning pyfidelity stops on; nothing was placed | `OrderRejectedError` | Act on `reason`; for `OrderRejection.OTHER`, read `fidelity_message` | `reason`, `fidelity_message` |
| The ticket or its preview doesn't match the order, or can't be read to check; nothing was placed | `TicketMismatchError` | Check the account number and the order, then look at the ticket on Fidelity's site | |
| A quote or trading page no longer has the shape pyfidelity reads | `TradingPageChangedError` | Don't retry; report it | |
| Any other failure to quote a symbol or place an order | `TradingError` | Read the message; for an order, see [Placing an order](#placing-an-order) | |
| **Input and browser** | | | |
| pyfidelity refused the input; for an order, nothing was placed | `ValidationError` | Change the input | |
| A page, a request or an element took too long; an element Fidelity renamed looks the same | `BrowserTimeoutError` | Retry a read; never an order automatically | |
| Any other browser failure, such as no Camoufox browser installed | `BrowserError` | Read the message | |
| Any of the page changes above | `PageChangedError` | Don't retry; report it | |
| Anything pyfidelity raises | `FidelityAPIError` | Log it | |

`ValidationError` isn't a `ValueError`.

### What an exception holds

- The typed attributes in the table are for your code to branch on.
- `message`, `operation`, `context` and `timestamp`, on every exception, are for logs and bug
  reports. The messages and the values of `operation` and `context` can change in any release.
- `__cause__` is the exception that caused this one, if any.

Account numbers are masked (`***5678`) and URLs have no query. In Fidelity's own text, every word
that holds a digit is replaced by `#`, except the message code at its start. This covers what
pyfidelity writes: a chained Playwright exception, which a traceback shows, keeps its own text.

## Logging in

Restore the saved session first, and log in only when `load_session()` returns `False`:

```python
from pyfidelity import (
    AppNotificationRequiredError,
    FidelityAsyncClient,
    InvalidCredentialsError,
    RateLimitedError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
)

async with FidelityAsyncClient(session_file_path="session.json") as client:
    if not await client.load_session():
        try:
            await client.login(username, password)
        except (SMSCodeRequiredError, TOTPCodeRequiredError):
            await client.submit_2fa(input("Enter the code: "))
        except AppNotificationRequiredError:
            input("Approve the notification on your device, then press Enter")
            try:
                await client.confirm_2fa()
            except SMSCodeRequiredError:
                # Not approved in time: Fidelity sent a code by SMS instead.
                await client.submit_2fa(input("Enter the code: "))
        except InvalidCredentialsError:
            print("Wrong username or password")
        except RateLimitedError:
            print("Fidelity is refusing logins: stop, and try again by hand another day")
```

`load_session()` returns `False` when there is no session file, as on a first run, and when Fidelity
no longer accepts the saved session. It raises for anything else, such as a file that can't be read
or a page that fails to load. After an unreadable file, `login()` still works, and the session it
saves replaces the file. After a page that fails to load, the saved session may still be good: try
again before you log in.

`login()`, `confirm_2fa()` and `submit_2fa()` save the session if the client has a
`session_file_path`; pass `save_session=False` to keep them from writing. A save that fails after
Fidelity accepted the login is logged as a warning and doesn't raise, and `close()` tries it once
more. If you must know, call `save_session()`, which does raise.

### Session file errors

`load_session()`, `save_session()` and `clear_session()` raise `SessionStateError` when the session
file can't be used. `__cause__` is the original error: an `OSError` such as `PermissionError`, or for
a damaged file a `JSONDecodeError`, `UnicodeDecodeError`, `ValueError` or `TypeError`. None of them
holds any of the file's content. A `RuntimeError` means that the home folder a leading `~` stands for
can't be found.

A failed save leaves the previous file as it was.

### Rate Limiting

Fidelity blocks logins from devices it does not recognize, and the block
typically lasts a day or more. A browser Fidelity already knows can still log in
from the same network meanwhile. Every attempt while blocked can extend it, so
do not retry automatically.

Keep the session file between runs and log in as rarely as possible: restore the
saved session first, and log in only when there is none to use. A new login starts from
the device cookies and browser fingerprint of the client's open browser, or else of the
session file, and `close()` saves the cookies Fidelity rotated during the run, so the client
stays a device Fidelity has seen before.

```python
from pyfidelity import (
    AppNotificationRequiredError,
    FidelityAsyncClient,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
)

async with FidelityAsyncClient(session_file_path="session.json") as client:
    if not await client.load_session():
        try:
            # One attempt: a RateLimitedError from here reaches the caller.
            await client.login(username, password)
        except AppNotificationRequiredError:
            input("Approve the notification on your device, then press Enter")
            await client.confirm_2fa()
        except (SMSCodeRequiredError, TOTPCodeRequiredError):
            await client.submit_2fa(input("Enter the code: "))
```

### Session Expiration

`get_accounts()`, `get_simple_accounts()`, `get_account_numbers()`, `get_positions()`,
`get_current_price()` and `place_order()` raise `SessionExpiredError` when Fidelity sends the browser
or a request to its login page. From `place_order()` it means that nothing was placed: a failure from
the Place Order click on is never reported as an expired session. `login()`, `confirm_2fa()` and
`submit_2fa()` raise it when the login doesn't give a valid session.

One `login()` call logs in again. It works on a client in any state, a failed 2FA included, so
there is nothing to close first:

```python
from pyfidelity import SessionExpiredError

try:
    accounts = await client.get_accounts()
except SessionExpiredError:
    await client.login(username, password)
    accounts = await client.get_accounts()
```

`load_session()` and `validate_session()` return `False` when Fidelity no longer accepts the session.
`validate_session()` also does when the client has no open browser.

An HTTP error, 401 and 403 included, is an `AccountError` or a `TradingError` instead.

## Reading accounts

Retry a read that timed out, and nothing else:

```python
from pyfidelity import BrowserTimeoutError


async def read_accounts(client, attempts=3):
    for attempt in range(1, attempts + 1):
        try:
            return await client.get_simple_accounts()
        except BrowserTimeoutError:
            if attempt == attempts:
                raise
```

Report a page that changed:

```python
from pyfidelity import PageChangedError

try:
    accounts = await client.get_accounts()
except PageChangedError as e:
    print(f"Fidelity changed a page; pyfidelity needs an update: {e}")
    raise
```

### Failed positions downloads

`get_accounts()` and `get_positions()` raise `AccountError` when Fidelity's positions download is
empty or has a header but no rows, and when a position's row is cut off or has text beyond its last
column. Don't read this as "no holdings": try again later. Until then, `get_simple_accounts()` still
gives the balances, as it doesn't use the download.

### Unreadable balances

A balance Fidelity reports as something other than an amount raises `AccountPageChangedError`,
which names the balance and the kind of value found, never the value. To get every account
instead, pass `allow_unreadable_balances=True` to `get_accounts()` or `get_simple_accounts()`. The
unreadable balance is then `None`, and the account's `balance_errors` maps its field name to the
error that would have been raised:

```python
accounts = await client.get_accounts(allow_unreadable_balances=True)
for account in accounts:
    for field, error in account.balance_errors.items():
        print(f"Unreadable {field}: {error}")
```

A balance Fidelity reports without an amount is also `None`, but has no entry in `balance_errors`.

With or without the option, a failed request still raises, and so does a response in which no
account has a balance field (`AccountPageChangedError`). An account whose balance details are not an
object has no balance field, so the option covers it only when another account in the response has
one.

## Placing an order

Don't retry `place_order()` automatically. With `dry=False`, a failure after the Place Order click
is a `BrowserError`, as one before it is, and the order may have been placed: check your orders on
Fidelity's site before you place it again. After a `ValidationError`, a `SessionExpiredError`, an
`OrderRejectedError` or a `TicketMismatchError`, nothing was placed.

A `quantity`, `action`, `order_type` or `limit_price` of the wrong type raises `ValidationError` when
the `Order` is built, before `place_order()` is called: pass a `Decimal` or the enums, not a string,
an int or a float. `place_order()` checks the types again, and the values. It refuses a market order
that has a `limit_price`, zero included: use a limit order, or leave the price out.

```python
from decimal import Decimal

from pyfidelity import (
    BrowserError,
    Order,
    OrderAction,
    OrderRejectedError,
    OrderRejection,
    OrderType,
    SessionExpiredError,
    TicketMismatchError,
    ValidationError,
)

order = Order(
    account_number="Z12345678",
    symbol="AAPL",
    quantity=Decimal(10),
    action=OrderAction.BUY,
    order_type=OrderType.LIMIT,
    limit_price=Decimal("150.00"),
)

try:
    result = await client.place_order(order)
except ValidationError as e:
    print(f"Fix the order: {e}")
except SessionExpiredError:
    print("Nothing was placed: log in again before you place the order")
except OrderRejectedError as e:
    if e.reason is OrderRejection.INSUFFICIENT_FUNDS:
        print("Not enough money in the account")
    else:
        print(f"Fidelity refused the order: {e.fidelity_message or e}")
except TicketMismatchError as e:
    print(f"The ticket doesn't match the order: {e}")
except BrowserError:
    print("Check your orders on Fidelity's site before placing this one again")
    raise
else:
    print(f"Order {result.outcome.value}")  # previewed, or placed with dry=False
```

`reason` is one of `INSUFFICIENT_FUNDS`, `POSITION_NOT_OWNED`, `CONFLICTING_ORDER`,
`ACCOUNT_RESTRICTED`, `FOREIGN_SETTLEMENT_FEE` and `OTHER`. A later release may add a value, so
handle one you don't know as you handle `OTHER`. `fidelity_message` is what Fidelity's dialog said;
it is `None` when pyfidelity recognised the refusal without reading the dialog.
