# PyFidelity Library Hierarchy and Flow Documentation

## Overview

The PyFidelity library is structured as an async-first client library for interacting with Fidelity's web interface. The architecture follows a layered approach with clear separation of concerns between client interface, core functionality, data models, and utilities.

## Architecture Layers

### 1. Client Layer

- **FidelityAsyncClient** (`async_client.py`) - Main entry point and orchestrator

### 2. Core Layer

- **AsyncAuthModule** (`_core/auth.py`) - Session management and login flows
- **Login page reader** (`_core/login_page.py`, private) - Which login or 2FA page the browser shows
- **AsyncBrowserManager** (`_core/browser.py`) - Browser automation: Camoufox, driven through Playwright
- **AsyncAccountModule** (`_core/accounts.py`) - Account data retrieval and processing
- **AsyncTradingModule** (`_core/trading.py`) - Order placement and price quotes
- **SessionFile** (`_core/session.py`, private) - The session file: its format, reading, writing and deleting it
- **Ticket entry** (`_core/_ticket_entry.py`) - Fills the trade ticket and confirms what it holds
- **Preview check** (`_core/_preview_check.py`, private) - Opens Fidelity's order preview and stops the order, before the Place Order click, if Fidelity refuses it or the preview doesn't match what the ticket holds
- **Confirmation number** (`_core/_confirmation.py`, private) - Reads Fidelity's confirmation number from the page after an order was submitted
- **Page fetch** (`_core/_page_fetch.py`, private) - Calls to Fidelity's endpoints with `fetch()` inside the logged-in page, checks on what came back, and the check for an ended session

### 3. Model Layer

- **Data Models** (`models/`) - Structured data representations

### 4. Utility Layer

- **Exception Handlers** (`_utils/exception_handlers.py`) - Wrap and log errors at the core modules' public methods
- **Logging** (`_utils/logging.py`, private) - Logger creation; configuring logging is left to the application
- **Validators** (`_utils/validators.py`) - Input validation utilities
- **Redaction** (`_redaction.py`, private) - What messages, contexts and logs may show of account numbers, URLs and dialog texts
- **JSON values** (`_utils/_json_values.py`, private) - Objects and amounts read from Fidelity's parsed JSON

### 5. Configuration Layer

- **ClientSettings** (`_settings.py`, private) - One client's launch options and timeouts
- **Page knowledge** (`_pages/`, private) - Fidelity's URLs, selectors and page text, one module per area

## Detailed Component Analysis

### FidelityAsyncClient (Entry Point)

**File**: `src/pyfidelity/async_client.py`

**Primary Responsibilities**:

- Main client interface for all library operations
- Session lifecycle management, including whether the session is saved before its browser closes
- Choosing the device a login presents: the open browser's, else the session file's, else a new one
- Coordination between core modules
- High-level convenience methods for common operations

**Key Methods**:

- `__init__()` - Initialize client with browser and session configuration
- `__aenter__()/__aexit__()` - Async context manager for resource cleanup
- `login()` - Authenticate and establish session, whatever state the client is in; replaces an open browser
- `confirm_2fa()` - Wait for the app notification's approval and finish the login
- `request_sms_code()` - Ask Fidelity to text a code; the only call that does. False when the login has gone through
- `submit_2fa()` - Enter an SMS or TOTP code, wait for the answer and finish the login
- `save_session()` - Write the session to the session file
- `load_session()` - Restore the session from the session file; False when there is none to use. Replaces an open browser once the file has been read
- `clear_session()` - Delete the session file; `close()` doesn't write it back. An open browser stays the same device
- `validate_session()` - Ask Fidelity whether the client is still logged in
- `get_accounts()` - Retrieve accounts from the transfer-source list and any additional accounts with positions in the positions download
- `get_simple_accounts()` - Get the transfer-source list's accounts with balances, without positions (faster)
- `get_account_numbers()` - Get the numbers of the accounts in the transfer-source list, reading no balance
- `get_positions()` - Get position data for accounts
- `close()` - Save the session if it is kept in the file, close the browser and forget the login; does not log out on Fidelity's site

**The browser's lifetime**: a client has at most one browser.

| Client state | Browser |
|---|---|
| New, or after `close()` | none |
| Logged in | open |
| 2FA wanted | open, on the 2FA page |
| Session found expired by a data call or `validate_session()` | open: it still holds the device; the client is logged out |
| `login()` failed with anything but a 2FA request | none; refused input leaves it as it was |
| `load_session()` returned False for a refused session, or raised after its file was read | none |
| `load_session()` found no file or an unusable one | as it was |

After a failed `confirm_2fa()`, `request_sms_code()` or `submit_2fa()` the browser stays open for a `TwoFactorRequiredError`, a `BrowserError` or a `ValidationError`, as the caller can call again; any other error closes it. An error elsewhere, or a cancelled call, can leave one open too; the next `login()`, `load_session()` or `close()` deals with it.

**Dependencies**:

- `_core.browser.AsyncBrowserManager` - For browser automation
- `_core.auth.AsyncAuthModule` - For authentication operations
- `_core.accounts.AsyncAccountModule` - For account operations
- `_core.trading.AsyncTradingModule` - For order placement and price quotes
- `_core.session.SessionFile` - For the session file; `lasting_device()` for the device a login presents
- `models.account.Account` - For account data structures
- `models.position.Position` - For position data structures
- `models.order.Order`, `models.order.OrderResult` - For the order it takes and the result it returns
- `_utils.logging` - For its logger

### Core Modules

#### AsyncAuthModule

**File**: `src/pyfidelity/_core/auth.py`

**Primary Responsibilities**:

- Handle login flow automation with username/password
- Manage 2FA flows (app notifications, SMS, TOTP)
- Session validation (login redirect and FC cookie)
- Hold the username and whether Fidelity accepted the session when last checked
- Capture a session to save, and restore a saved one
- Close the open browser before a login or restore starts one, and after either fails

**Key Methods**:

- `check_credentials()` - Refuse an empty username or password before anything changes
- `read_open_device()` - The open browser's state and fingerprint, or None if none is open or it can't be read
- `login()` - Execute login sequence with credentials
- `_end_browser()` - Forget the login and close the browser; an error in closing is logged, not raised
- `_browser_kept_for()` - End the browser if a call fails with an error it isn't kept for
- `_page_after_credentials()` - Wait for the page the credentials lead to; send an offered notification, once
- `_require_signed_in()` - Raise the error of a page that isn't the signed-in one; the one table from page to error
- `confirm_2fa()` - Wait while the app notification is pending
- `request_sms_code()` - Reach the page that takes an SMS code, asking for a text if none was sent
- `submit_2fa()` - Enter a code and read the page's answer to it
- `validate_session()` - Say whether the session is still logged in
- `_check_session()` - Load the summary page and check the FC cookie; raises SessionExpiredError for an ended session
- `get_current_session_data()` - Capture the username, browser state and fingerprint as `SessionData`
- `restore_from_session()` - Start a browser with a `SessionData`; logged in only once Fidelity accepts it, False when it no longer does
- `clear_authentication()` - Forget the login; does not touch the browser or log out on Fidelity's site

**Dependencies**:

- `_core.browser.AsyncBrowserManager` - For web automation
- `_core.login_page` - For which page a login shows
- `_core.session.SessionData` - For the session it captures and restores
- `_pages.login`, `_pages.session` - For selectors and URLs
- `_utils.validators.validate_non_empty_string` - For input validation
- `_utils.exception_handlers.auth_operation` - For wrapping errors as AuthenticationError
- `exceptions` - For authentication-specific errors

#### SessionFile

**File**: `src/pyfidelity/_core/session.py` (private)

**Primary Responsibilities**:

- Own the session file: no other module knows its format or touches it
- Check the file's shape and version before returning anything from it
- Turn every failure into a `SessionStateError` that holds none of the file's content
- Expand a leading `~` in the path

**Key Components**:

- `SessionData` dataclass - What the file holds: username, browser state (Playwright's storage state) and Camoufox fingerprint
- `SessionFile.read()` - The saved session, or None if there is no file
- `SessionFile.write()` - Replace the file through a temporary one, readable and writable by its owner only
- `SessionFile.delete()` - Delete the file if there is one, and any temporary file a crashed write left
- `lasting_device()` - The cookies and storage that outlast a browser restart, for a fresh login

The file is a JSON object:

| Key | Holds | When absent |
|---|---|---|
| `version` | `1`; any other value makes the file unusable | read as `1` |
| `username` | text | unusable |
| `browser_state` | an object with the lists `cookies` and `origins` | unusable |
| `metadata` | an object with `camoufox_fingerprint`, an object | no fingerprint: a new one is generated |

Other keys are ignored, so a file from 4.0.0-rc.1 restores.

**Dependencies**:

- `exceptions.SessionStateError` - For every failure

#### Login Page Reader

**File**: `src/pyfidelity/_core/login_page.py` (private)

**Primary Responsibilities**:

- Say which login or 2FA page the browser shows, and whether a code entry page marks the code as rejected
- Never click, type, raise for a page or close the browser: that is `AsyncAuthModule`'s

**Key Functions**:

- `look()` - The page shown now, as a `Reading`
- `wait()` - Look until a page is an answer. A recognised page is one at once, an unrecognised one after lasting the client's page-load timeout. A reading the caller says is no answer yet is one only once that timeout, or the caller's own, has passed
- `still_on()`, `unanswered_code()` - Those tests: for a page just clicked on or a pending notification, and for a code just sent

**Dependencies**:

- `_core.browser.AsyncBrowserManager` - For what the page shows, and the timeout
- `_pages.login`, `_pages.session` - For what each page is known by

#### AsyncBrowserManager

**File**: `src/pyfidelity/_core/browser.py`

**Primary Responsibilities**:

- Playwright browser lifecycle management (Camoufox, with the session's fingerprint)
- Page navigation and interaction utilities
- Cookie and session state extraction/restoration
- Fidelity-specific loading detection and waiting

**Key Methods**:

- `is_open` - Whether a browser is open; `start()` then refuses
- `start()` - Initialize browser with optional state restoration
- `close()` - Clean browser shutdown and resource cleanup
- `goto()` - Navigate to URLs with loading detection
- `wait_for_loading()` - Wait for Fidelity loading indicators
- `click()`, `fill()`, `type_text()`, `select_option()` - Element interaction
- `get_cookies()` - Extract session cookies
- `get_state()` - Extract browser state for persistence
- `is_visible()` - Element visibility checking

**Dependencies**:

- `playwright` - Browser automation framework
- `camoufox` - Firefox build that hides automation inside the browser; its fingerprint is saved with the session
- `_settings.ClientSettings` - For the launch options and timeouts of the client it belongs to
- `_pages.session` - For the loading spinners' selectors
- `_utils.exception_handlers.browser_operation` - For wrapping Playwright errors as BrowserError, and timeouts as BrowserTimeoutError
- `exceptions` - For browser-specific errors

#### AsyncAccountModule

**File**: `src/pyfidelity/_core/accounts.py`

**Primary Responsibilities**:

- Account and balance data from the transfer page's JSON request
- Position data retrieval via CSV download
- Refusing a download that holds nothing or has a damaged row
- Data parsing and transformation to model objects
- Account balance and metadata extraction

**Key Methods**:

- `get_accounts()` - Retrieve the transfer-source list's accounts with positions, plus any CSV-only accounts with positions (with None balances)
- `get_simple_accounts()` - Get the transfer-source list's accounts without positions (faster)
- `get_account_numbers()` - Get the numbers of the accounts in the transfer-source list, reading no balance
- `get_positions()` - Download and parse positions CSV
- `download_positions_csv()` - Download the positions CSV; returns its text and when it was received
- `_parse_positions_csv()` - Parse CSV into Position objects, or raise when it holds none and skipped none on purpose
- `_fetch_transfer_accounts()` - Fetch the accounts and balances listed by the transfer page's transfer-from request

**Dependencies**:

- `_core.browser.AsyncBrowserManager` - For page navigation and the positions download
- `_core._page_fetch` - For the account request, made inside the page, and the check for an ended session
- `_utils._json_values` - For the response's objects and balances
- `models.account.Account` - For account data structure
- `models.position.Position` - For position data structure
- `_pages.accounts`, `_pages.session` - For URLs and selectors
- `_utils.exception_handlers.account_operation` - For wrapping errors as AccountError
- `exceptions` - For account-specific errors

### Model Layer

#### Account Model

**File**: `src/pyfidelity/models/account.py`

**Primary Responsibilities**:

- Account data structure definition with required fields
- Container for position data

**Key Components**:

- `Account` dataclass - Account data structure
- Required fields: `account_number`, `account_name`, `total_value`, `cash_available_to_withdraw` (the two balances may be None)
- `positions` - the account's positions, or None when they weren't read, as from `get_simple_accounts()`
- `balances_as_of` - the time Fidelity gives for the balances, or None
- `balance_errors` - field name -> `AccountPageChangedError` for each balance that could not be read; filled only with `allow_unreadable_balances=True`

#### Position Model

**File**: `src/pyfidelity/models/position.py`

**Primary Responsibilities**:

- Position data structure definition
- Position type enumeration (LONG, CASH, SHORT)
- Financial values and metadata, as the positions CSV gives them

**Key Components**:

- `PositionType` enum - Position classifications
- `Position` dataclass - Comprehensive position data
- Required fields: `account_number`, `account_name`, `symbol`, `position_type`, `downloaded_at`
- Fields for prices, gains/losses, percentages, cost basis
- `unparsed_fields` - field name -> the cell's text for each number that couldn't be read

#### Order Models

**File**: `src/pyfidelity/models/order.py`

**Primary Responsibilities**:

- What a caller asks for, checked for types when it is built
- What came of it, apart from the request

**Key Components**:

- `Order` dataclass - The request; `quantity`, `action`, `order_type` and `limit_price` take only a `Decimal` or their enum
- `OrderAction`, `OrderType` enums - Buy or sell, market or limit
- `OrderResult` dataclass - What `place_order()` returns, frozen: the request, the outcome, the order type and limit price entered on the ticket, when the order was placed, and Fidelity's confirmation number (`confirmation_number`), `None` when there is none to report
- `OrderOutcome` enum - PREVIEWED or PLACED

### Utility Layer

#### Exception Handlers

**File**: `src/pyfidelity/_utils/exception_handlers.py`

**Primary Responsibilities**:

- Wrap the core modules' public operations, so an error from outside pyfidelity (Playwright, file access) reaches the caller as the module's own error type
- Log each error with its context, leaving out password-like arguments; errors and log records alike drop URL queries and mask context values whose key ends in `account_number`
- No retry: an error is re-raised at once, and applications choose their own retry strategy

**Key Components**:

- `auth_operation()`, `account_operation()`, `trading_operation()`, `browser_operation()` - Decorators that raise their module's error type from any other exception
- `wrap_exceptions()` - Generic form that takes the error type

The [Exception Handling Development Guide](development/exception_handling.md) covers the decorators.

#### Logging Utilities

**File**: `src/pyfidelity/_utils/logging.py`

**Primary Responsibilities**:

- Logger creation following Python standards
- No configuration (left to applications)

#### Validators

**File**: `src/pyfidelity/_utils/validators.py`

**Primary Responsibilities**:

- Input validation for symbols, account numbers, quantities, prices and required strings
- Return each value in the form the library uses, such as a symbol in upper case or a quantity as a `Decimal`

### Configuration Layer

#### ClientSettings

**File**: `src/pyfidelity/_settings.py` (private)

**Primary Responsibilities**:

- Hold what the client's options set, except the session file's path: how to launch the browser, and how long to wait for a page load and for something on a page
- Hold the two timeouts' defaults

`FidelityAsyncClient` checks the timeouts, builds one immutable `ClientSettings` and gives it to its `AsyncBrowserManager`. The feature modules and `_page_fetch` read their waits from that manager, so two clients in one process can differ. A wait no option sets is a constant beside its use. From the Place Order click on, a timeout below its default counts as the default. pyfidelity reads no environment variable.

#### Page Knowledge

**Files**: `src/pyfidelity/_pages/` (private)

**Primary Responsibilities**:

- Hold every URL, selector and page text the core modules use; `_core/` holds none of its own

**Areas**:

- `login` - The login URL, credential fields, login errors and 2FA pages
- `session` - The base and summary URLs, how login and summary pages are recognised by URL, and the loading spinners
- `accounts` - The positions and transfer URLs, the account request URL, the download controls and the CSRF token's `<meta>` tag
- `ticket` - The trade ticket's URLs, account list, symbol entry, quote panel, order fields and time in force
- `preview` - The Preview and Place Order buttons, the preview's fields, warnings and errors, and the order confirmation

## Call Flow Hierarchies

### Authentication Flow

```text
FidelityAsyncClient.login()
├── AsyncAuthModule.check_credentials() [ValidationError: nothing has changed]
├── FidelityAsyncClient._save_before_closing() [as close() does]
├── FidelityAsyncClient._login_device() [persistent cookies and storage, through lasting_device(), and the fingerprint]
│   ├── AsyncAuthModule.read_open_device() [the open browser's device]
│   └── FidelityAsyncClient._saved_device() [no open browser, or it can't be read]
│       └── SessionFile.read() [an unusable file is logged as a warning and ignored]
├── AsyncAuthModule.login()
│   ├── AsyncAuthModule._end_browser() [here, and again if the login fails with anything but a 2FA request]
│   ├── AsyncBrowserManager.start(browser_state, fingerprint)
│   ├── AsyncBrowserManager.goto(BASE_URL), then goto(LOGIN_URL)
│   ├── AsyncBrowserManager.type_text() [username/password]
│   ├── AsyncBrowserManager.click() [login button]
│   ├── AsyncAuthModule._page_after_credentials()
│   │   ├── login_page.wait() [a known page at once; an unrecognised one after the page-load timeout]
│   │   └── If the page offers a notification:
│   │       ├── AsyncAuthModule._save_device() [if save_device]
│   │       ├── AsyncBrowserManager.click() [Send notification, once]
│   │       └── login_page.wait(still_on) [the next page; BrowserTimeoutError if the notification is still offered]
│   ├── AsyncAuthModule._save_device() [if save_device, on a 2FA page]
│   ├── AsyncAuthModule._require_signed_in()
│   │   ├── Return [portfolio summary]
│   │   ├── Raise InvalidCredentialsError [wrong username or password]
│   │   ├── Raise RateLimitedError [rate limit page]
│   │   ├── Raise AppNotificationRequiredError [the notification waits for approval]
│   │   ├── Raise AppNotificationFailedError [the notification ended]
│   │   ├── Raise SMSCodeRequiredError [a code by SMS is offered or wanted; none is asked for]
│   │   ├── Raise TOTPCodeRequiredError [authenticator app code wanted]
│   │   └── Raise LoginPageChangedError [unrecognised page]
│   └── AsyncAuthModule._check_session()
└── FidelityAsyncClient._keep_after_login(save_session)
```

### 2FA Completion Flow

```text
FidelityAsyncClient.confirm_2fa()
├── AsyncAuthModule.confirm_2fa()
│   ├── Return [already logged in]
│   ├── login_page.wait(still_on, timeout_ms) [while the notification is pending]
│   ├── AsyncAuthModule._require_signed_in() [raises the page's error]
│   └── AsyncAuthModule._check_session()
└── FidelityAsyncClient._keep_after_login(save_session)

FidelityAsyncClient.request_sms_code()
└── AsyncAuthModule.request_sms_code()
    ├── Return False [already logged in]
    ├── login_page.wait() [the page shown now]
    ├── AsyncAuthModule._page_after_other_way() [a notification or TOTP page]
    │   ├── AsyncBrowserManager.click() [Try another way, once]
    │   ├── login_page.wait(still_on) [the next page]
    │   └── Raise AuthenticationError [no text message on offer]
    ├── AsyncAuthModule._page_after_text_request() [the page that offers a text]
    │   ├── AsyncBrowserManager.click() [Text me the code]
    │   ├── login_page.wait(still_on) [the next page]
    │   └── Raise BrowserTimeoutError [the text is still on offer]
    ├── Return True [the page takes the SMS code]
    ├── AsyncAuthModule._require_signed_in() [raises the page's error]
    └── Return False [the login has gone through]

FidelityAsyncClient.submit_2fa()
├── AsyncAuthModule.submit_2fa()
│   ├── Raise ValidationError [empty code]
│   ├── Return [already logged in]
│   ├── login_page.wait() [the page shown now]
│   ├── If the page takes a code:
│   │   ├── AsyncAuthModule._save_device() [if save_device]
│   │   └── AsyncAuthModule._page_after_code()
│   │       ├── AsyncBrowserManager.type_text() [SMS/TOTP code]
│   │       ├── login_page.look() [does the page still mark the last code as rejected?]
│   │       ├── AsyncBrowserManager.click() [Continue or Submit button]
│   │       ├── login_page.wait(unanswered_code) [the answer]
│   │       ├── Raise TwoFactorCodeRejectedError [the page marks the code as rejected]
│   │       └── Raise BrowserTimeoutError [no answer: the code may have been accepted]
│   ├── AsyncAuthModule._require_signed_in() [raises the page's error]
│   └── AsyncAuthModule._check_session()
└── FidelityAsyncClient._keep_after_login(save_session)

FidelityAsyncClient._keep_after_login(save_session)
├── Set whether the session is kept in the file [save_session, and there is a session_file_path]
├── Return [not kept]
└── FidelityAsyncClient.save_session() [a failure is logged as a warning: Fidelity accepted the login; close() tries again]
```

A login after which `_check_session()` finds no valid session raises SessionExpiredError.

### Session Management Flow

```text
FidelityAsyncClient.save_session()
├── AsyncAuthModule.get_current_session_data()
│   ├── AsyncBrowserManager.get_state() [browser state]
│   └── Return SessionData object
├── SessionFile.write() [a temporary file, then replace the session file (never left half-written)]
└── Mark the session as kept in the file

FidelityAsyncClient.load_session()
├── SessionFile.read() [SessionStateError if the file can't be used]
├── Return False [no file: nothing in the client changes]
├── AsyncAuthModule.restore_from_session()
│   ├── AsyncAuthModule._end_browser() [here, and again if the restore fails]
│   ├── AsyncBrowserManager.start(browser_state, fingerprint)
│   ├── AsyncAuthModule._check_session()
│   ├── Return True [restored and logged in]
│   └── AsyncAuthModule._end_browser(), return False [Fidelity no longer accepts the session]
└── Mark the session as kept in the file [restored]

FidelityAsyncClient.clear_session()
├── Mark the session as not kept in the file
└── SessionFile.delete()

FidelityAsyncClient.close()
├── FidelityAsyncClient._save_before_closing()
│   └── FidelityAsyncClient.save_session() [if the session is kept in the file, the browser is open and the client is authenticated; a failure is logged as a warning]
├── AsyncBrowserManager.close()
└── AsyncAuthModule.clear_authentication() [even when closing the browser fails]
```

### Account Data Retrieval Flow

```text
FidelityAsyncClient.get_accounts()
├── AsyncAccountModule.get_accounts()
│   ├── AsyncAccountModule.get_simple_accounts()
│   │   ├── fetch() in the page: GET TRANSFER_URL [its HTML holds the CSRF token]
│   │   │   └── AsyncBrowserManager.goto(TRANSFER_URL) [only off Fidelity's origin, or no token in the HTML]
│   │   ├── fetch() in the page: POST TRANSFER_ELIGIBILITY_FROM_URL [the accounts money can move from and their balances]
│   │   └── Map each account's balances to Decimal or None, and their time to balances_as_of
│   ├── AsyncAccountModule.get_positions()
│   │   ├── AsyncAccountModule.download_positions_csv()
│   │   │   ├── AsyncBrowserManager.goto(SUMMARY_URL), then check for the login page
│   │   │   ├── AsyncBrowserManager.goto(POSITIONS_URL), then check for the login page
│   │   │   ├── AsyncBrowserManager.click() [Available Actions]
│   │   │   ├── AsyncBrowserManager.click() [Download]
│   │   │   ├── Save the file in a private temporary directory
│   │   │   └── Read it and remove the directory, also when a step fails
│   │   └── AsyncAccountModule._parse_positions_csv()
│   │       ├── Raise AccountError [empty file]
│   │       ├── Raise AccountPageChangedError [a required column is missing]
│   │       ├── Skip disclaimer, managed-account and pending-activity rows
│   │       ├── Raise AccountError [a position's row lacks a cell, or its values may have moved a column]
│   │       ├── Parse the other rows into Position objects [a number that can't be read: None, its text in unparsed_fields]
│   │       ├── Raise AccountError [a header and no rows]
│   │       └── Return the positions, grouped by account number
│   ├── Set each listed account's positions by account number [None if managed, [] if the download lists none]
│   └── Append an Account (with None balances) for each unlisted account in the positions download, logging a warning with counts
└── Return List[Account] with positions
```

If the browser is on the login page after a navigation, or when a step up to saving the file fails, `download_positions_csv()` raises SessionExpiredError. `get_accounts()` and `get_positions()` then log the client out.

### Order Flow

```text
FidelityAsyncClient.place_order()
└── AsyncTradingModule.place_order() [on a copy of the caller's Order, whose types are checked again]
    ├── Check the order's values and normalize them on a copy of their own
    ├── AsyncBrowserManager.goto(SUMMARY_URL), then check for the login page
    ├── AsyncBrowserManager.goto(TRADE_URL), then check for the login page
    ├── enter_order() [_core/_ticket_entry.py; each step is confirmed on the ticket before the next]
    │   ├── Select the account of exactly that number [if it isn't listed: reload the page once, then check for the login page]
    │   ├── Enter the symbol and read the last price of its own quote [if the ticket doesn't accept it: ask the quote service whether Fidelity knows it]
    │   ├── Refuse a market order under $1.00
    │   ├── Set the action, quantity, order type and limit price
    │   ├── Choose Day as the time in force, also where it already shows
    │   └── Read every value again and compare it with the order
    ├── check_preview() [_core/_preview_check.py; the same for a dry and a live order]
    │   ├── AsyncBrowserManager.click() [Preview], wait for loading
    │   ├── Wait for the Place Order button or the error dialog
    │   ├── Wait for loading once more [the button came: a notice can appear after it]
    │   ├── Raise OrderRejectedError [the error dialog, a known refusal or the fee notice shows]
    │   ├── Raise TicketMismatchError [neither the button nor the dialog came]
    │   ├── Read the visible text of the one preview
    │   ├── Look for a refusal or the fee notice again
    │   └── Raise TicketMismatchError [a field differs from what the ticket holds, or can't be read]
    ├── Return an OrderResult: PREVIEWED [dry order]
    ├── ── from here on the order may have been placed ──
    └── AsyncTradingModule._execute_order() [live order; holds the only Place Order click]
        ├── AsyncBrowserManager.click() [Place Order], wait for loading, wait for "Order received"
        ├── Return an OrderResult: PLACED [confirmed; read_confirmation_number() gives its number, or None]
        ├── Raise OrderMayBePlacedError [anything failed before the confirmation; with the number if the page shows one]
        └── Log a WARNING and let the CancelledError through [the call was cancelled]
```

If the browser is on the login page after a navigation, or when a step above the line fails, `place_order()` raises SessionExpiredError: nothing was placed. The client is then logged out. A failure below the line raises OrderMayBePlacedError, on the login page too, because the order may have been placed.

### Session Validation Flow

```text
AsyncAuthModule.validate_session()
├── Clear the authentication state, return False [no open browser]
├── AsyncAuthModule._check_session()
│   ├── AsyncBrowserManager.goto(SUMMARY_URL)
│   ├── Check URL for login redirect
│   ├── AsyncBrowserManager.get_cookies()
│   ├── Find the FC cookie
│   └── Mark the session authenticated
├── Return False [SessionExpiredError from _check_session(): the session ended]
└── Return True
```

In `_check_session()`, a redirect to login or a missing or empty FC cookie clears the authentication state and raises SessionExpiredError. Any other failure passes through `validate_session()` and keeps the state.

### Error Handling Flow

```text
Public operation of a core module
├── @auth_operation / @account_operation / @trading_operation / @browser_operation
│   ├── Run the operation
│   ├── pyfidelity exception: log it unless a decorator created it, re-raise it unchanged
│   └── Any other exception: log it, raise the module's error type from it
│       ├── AuthenticationError from _core/auth.py
│       ├── AccountError from _core/accounts.py
│       ├── TradingError from _core/trading.py
│       └── BrowserError, or BrowserTimeoutError for a Playwright timeout, from _core/browser.py [context adds URL, selector, Playwright error type]
├── ValidationError from _utils.validators [invalid input]
└── Propagate through FidelityAsyncClient to the caller
```

Nothing retries an operation: applications choose their own retry strategy, and [Rate Limiting](exceptions.md#rate-limiting) says why a failed login must not be retried in a loop. A few steps repeat on their own where Fidelity's page is slow to settle: `AsyncAccountModule.download_positions_csv()` clicks Available Actions again with `force=True` after a click times out, and `enter_order()` reloads the trade ticket once when the account is missing from its dropdown.

## Key Design Patterns

### 1. Layered Architecture

- Clear separation between client, core, models, and utilities
- Each layer has specific responsibilities and dependencies flow downward

### 2. Dependency Injection

- AsyncBrowserManager is injected into core modules
- Enables testing and modularity

### 3. Session State Management

- One owner of the session file, SessionFile
- Browser state persistence for seamless restoration

### 4. Error Handling Hierarchy

- One exception class per condition a caller acts on; the [Exception Handling Guide](exceptions.md) lists them
- Each core module raises its own error type from errors outside pyfidelity

### 5. Configuration Management

- One immutable `ClientSettings` per client, built from the client's launch and timeout options
- No process-wide configuration, and no environment variable read
- URLs, selectors and page texts kept apart from the settings, in `_pages/`

### 6. Input Validation and Typed Models

- Input validation in `_utils/validators.py`, called where input enters the core modules; of the models, only `Order` checks anything, its fields' types
- Type safety through dataclasses and enums

## Module Interdependencies

### Import Hierarchy (excluding trading.py)

```text
pyfidelity/__init__.py
├── async_client.FidelityAsyncClient
├── exceptions.*
├── models.account.*
├── models.order.*
├── models.position.*
└── _utils.validators.*

async_client.py
├── _settings
├── _core.browser.AsyncBrowserManager
├── _core.auth.AsyncAuthModule
├── _core.accounts.AsyncAccountModule
├── _core.session [SessionFile, lasting_device]
├── _core.trading.AsyncTradingModule
├── models.*
├── exceptions.*
└── _utils.logging

_core/auth.py
├── _core._page_fetch
├── _core.browser.AsyncBrowserManager
├── _core.login_page [LoginPage, wait]
├── _core.session.SessionData
├── _pages [login, session]
├── _redaction.url_without_query
├── exceptions.*
├── _utils.exception_handlers
├── _utils.logging
└── _utils.validators

_core/login_page.py
├── _core.browser.AsyncBrowserManager
└── _pages [login, session]

_core/session.py
└── exceptions.SessionStateError

_core/browser.py
├── _pages.session
├── _settings.ClientSettings
├── exceptions.*
├── _utils.exception_handlers
└── _utils.logging

_core/accounts.py
├── _core._page_fetch
├── _core.browser.AsyncBrowserManager
├── models.account.*
├── models.position.*
├── _pages [accounts, session]
├── _redaction.url_without_query
├── exceptions.*
├── _utils._json_values
├── _utils.exception_handlers
└── _utils.logging

_core/_page_fetch.py
├── _core.browser.AsyncBrowserManager
├── _pages.session
└── exceptions.*

models/account.py
├── _redaction [mask_account, model_repr]
├── exceptions.AccountError
└── models.position.Position

models/position.py
└── _redaction [mask_account, model_repr]

models/order.py
├── _redaction [mask_account, model_repr]
└── exceptions.ValidationError

exceptions.py
└── _redaction

_utils/exception_handlers.py
├── exceptions.*
└── _utils.logging

_utils/validators.py
├── _redaction.mask_account
└── exceptions.*
```

This hierarchy shows a clean dependency flow with no circular dependencies, enabling maintainable and testable code.
