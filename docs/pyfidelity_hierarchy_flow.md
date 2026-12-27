# PyFidelity Library Hierarchy and Flow Documentation

## Overview

The PyFidelity library is structured as an async-first client library for interacting with Fidelity's web interface. The architecture follows a layered approach with clear separation of concerns between client interface, core functionality, data models, and utilities.

## Architecture Layers

### 1. Client Layer

- **FidelityAsyncClient** (`async_client.py`) - Main entry point and orchestrator

### 2. Core Layer

- **AsyncAuthModule** (`_core/auth.py`) - Session management and login flows
- **AsyncBrowserManager** (`_core/browser.py`) - Browser automation: Camoufox, driven through Playwright
- **AsyncAccountModule** (`_core/accounts.py`) - Account data retrieval and processing
- **AsyncTradingModule** (`_core/trading.py`) - Order placement and price quotes
- **Page fetch** (`_core/_page_fetch.py`, private) - Calls to Fidelity's endpoints with `fetch()` inside the logged-in page, checks on what came back, and the check for an ended session

### 3. Model Layer

- **Data Models** (`models/`) - Structured data representations
- **SessionData** (`_core/session.py`, private) - The session file's contents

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
- Session lifecycle management through JSON file persistence
- Coordination between core modules
- High-level convenience methods for common operations

**Key Methods**:

- `__init__()` - Initialize client with browser and session configuration
- `__aenter__()/__aexit__()` - Async context manager for resource cleanup
- `login()` - Authenticate and establish session
- `confirm_2fa()` - Handle app notification confirmation
- `submit_2fa()` - Submit 2FA codes (SMS/TOTP)
- `save_session()` - Persist session to JSON file
- `load_session()` - Restore session from JSON file; False when there is none to use
- `validate_session()` - Ask Fidelity whether the client is still logged in
- `get_accounts()` - Retrieve account information with positions
- `get_simple_accounts()` - Get accounts without positions (faster)
- `get_account_numbers()` - Get account numbers only, reading no balance
- `get_positions()` - Get position data for accounts
- `close()` - Save the session if its file is in use, close the browser and forget the login; does not log out on Fidelity's site

**Dependencies**:

- `_core.browser.AsyncBrowserManager` - For browser automation
- `_core.auth.AsyncAuthModule` - For authentication operations
- `_core.accounts.AsyncAccountModule` - For account operations
- `_core.trading.AsyncTradingModule` - For order placement and price quotes
- `_core.session.SessionData` - For session state management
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
- Browser state management for session persistence

**Key Methods**:

- `login()` - Execute login sequence with credentials
- `_handle_2fa()` - Detect and initiate 2FA flows
- `confirm_2fa()` - Complete app notification flow
- `submit_2fa()` - Submit 2FA codes
- `validate_session()` - Say whether the session is still logged in
- `_check_session()` - Load the summary page and check the FC cookie; raises SessionExpiredError for an ended session
- `get_current_session_data()` - Extract session state for persistence
- `restore_from_session()` - Restore authentication from session data; False when Fidelity no longer accepts it
- `clear_authentication()` - Forget the login; does not touch the browser or log out on Fidelity's site

**Dependencies**:

- `_core.browser.AsyncBrowserManager` - For web automation
- `_core.session.SessionData` - For session state persistence
- `_pages.login`, `_pages.session` - For selectors and URLs
- `_utils.validators.validate_non_empty_string` - For input validation
- `_utils.exception_handlers.auth_operation` - For wrapping errors as AuthenticationError
- `exceptions` - For authentication-specific errors

#### AsyncBrowserManager

**File**: `src/pyfidelity/_core/browser.py`

**Primary Responsibilities**:

- Playwright browser lifecycle management (Camoufox, with the session's fingerprint)
- Page navigation and interaction utilities
- Cookie and session state extraction/restoration
- Fidelity-specific loading detection and waiting

**Key Methods**:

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
- Data parsing and transformation to model objects
- Account balance and metadata extraction

**Key Methods**:

- `get_accounts()` - Retrieve all accounts with positions
- `get_simple_accounts()` - Get accounts without positions (faster)
- `get_account_numbers()` - Get account numbers only, reading no balance
- `get_positions()` - Download and parse positions CSV
- `download_positions_csv()` - Download positions data
- `_parse_positions_csv()` - Parse CSV into Position objects
- `_fetch_transfer_accounts()` - Fetch every account and its balances from the transfer page's account request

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
- `OrderResult` dataclass - What `place_order()` returns, frozen: the request, the outcome, the order type and limit price entered on the ticket, and when the order was placed
- `OrderOutcome` enum - PREVIEWED or PLACED

#### SessionData Model

**File**: `src/pyfidelity/_core/session.py`

**Primary Responsibilities**:

- Session state container for persistence
- Browser state storage (Playwright storage_state)
- Authentication metadata and timestamps

**Key Components**:

- `SessionData` dataclass - Session persistence structure
- Fields: username, timestamps, browser_state, authentication status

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

- Input validation for symbols, account numbers, quantities
- Data format normalization and cleaning
- Range and format checking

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
- `ticket` - The trade ticket's URLs, account list, symbol entry, quote panel and order fields
- `preview` - The Preview and Place Order buttons, the preview's warnings and errors, and the order confirmation

## Call Flow Hierarchies

### Authentication Flow

```text
FidelityAsyncClient.login()
├── FidelityAsyncClient._saved_device() [persistent cookies and fingerprint from the session file, if any]
├── AsyncAuthModule.login()
│   ├── AsyncBrowserManager.start(browser_state, fingerprint)
│   ├── AsyncBrowserManager.goto(BASE_URL), then goto(LOGIN_URL)
│   ├── AsyncBrowserManager.type_text() [username/password]
│   ├── AsyncBrowserManager.click() [login button]
│   ├── Raise InvalidCredentialsError [wrong username or password]
│   ├── Raise RateLimitedError [rate limit page]
│   ├── AsyncAuthModule._handle_2fa()
│   │   ├── Return [already on the portfolio summary: no 2FA]
│   │   ├── AsyncAuthModule._save_device() [if save_device]
│   │   ├── Raise TOTPCodeRequiredError [if TOTP needed]
│   │   ├── Raise AppNotificationRequiredError [after sending the app notification]
│   │   ├── Raise SMSCodeRequiredError [after requesting the SMS code]
│   │   └── Raise TwoFactorRequiredError [unknown 2FA page]
│   └── AsyncAuthModule._check_session()
└── FidelityAsyncClient._save_after_login() [unless save_session=False]
```

### 2FA Completion Flow

```text
FidelityAsyncClient.submit_2fa()
├── AsyncAuthModule.submit_2fa()
│   ├── AsyncAuthModule._save_device() [if save_device]
│   ├── AsyncBrowserManager.type_text() [SMS/TOTP code]
│   ├── AsyncBrowserManager.click() [Continue or Submit button]
│   └── AsyncAuthModule._check_session()
└── FidelityAsyncClient._save_after_login() [unless save_session=False]

FidelityAsyncClient.confirm_2fa()
├── AsyncAuthModule.confirm_2fa()
│   ├── Raise SMSCodeRequiredError [notification not approved or timed out: requests an SMS code]
│   └── AsyncAuthModule._check_session()
└── FidelityAsyncClient._save_after_login() [unless save_session=False]

FidelityAsyncClient._save_after_login()
├── Return [no session_file_path]
└── FidelityAsyncClient.save_session() [a failure is logged as a warning: Fidelity accepted the login]
```

A login after which `_check_session()` finds no valid session raises SessionExpiredError.

### Session Management Flow

```text
FidelityAsyncClient.save_session()
├── AsyncAuthModule.get_current_session_data()
│   ├── AsyncBrowserManager.get_state() [browser state]
│   └── Return SessionData object
├── Convert SessionData to JSON dict
└── Write to a temporary file, then replace the session file (never left half-written)

FidelityAsyncClient.load_session()
├── Read JSON from session file
├── Return False [no file: nothing in the client changes]
├── Convert to SessionData object
└── AsyncAuthModule.restore_from_session()
    ├── AsyncBrowserManager.start(browser_state)
    ├── AsyncAuthModule._check_session()
    ├── Return True [restored and logged in]
    └── AsyncBrowserManager.close(), return False [Fidelity no longer accepts the session]

FidelityAsyncClient.close()
├── FidelityAsyncClient.save_session() [if this client loaded or saved the session file and is authenticated]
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
│   │   ├── fetch() in the page: POST TRANSFER_ELIGIBILITY_FROM_URL [every account and its balances]
│   │   └── Map each account's balances to Decimal or None
│   ├── AsyncAccountModule.get_positions()
│   │   ├── AsyncAccountModule.download_positions_csv()
│   │   │   ├── AsyncBrowserManager.goto(SUMMARY_URL), then check for the login page
│   │   │   ├── AsyncBrowserManager.goto(POSITIONS_URL), then check for the login page
│   │   │   ├── AsyncBrowserManager.click() [Available Actions]
│   │   │   ├── AsyncBrowserManager.click() [Download]
│   │   │   └── Save the file
│   │   └── AsyncAccountModule._parse_positions_csv()
│   │       ├── Parse CSV rows into Position objects
│   │       ├── Group positions by account number
│   │       └── Return Dict[account_number, List[Position]]
│   └── Merge positions into account objects
└── Return List[Account] with positions
```

If the browser is on the login page after a navigation, or when a step up to saving the file fails, `download_positions_csv()` raises SessionExpiredError.

### Order Flow

```text
FidelityAsyncClient.place_order()
└── AsyncTradingModule.place_order() [on a copy of the caller's Order, whose types are checked again]
    ├── Check the order's values and normalize them on a copy of their own
    ├── AsyncBrowserManager.goto(SUMMARY_URL), then check for the login page
    ├── AsyncBrowserManager.goto(TRADE_URL), then check for the login page
    ├── Select the account [if it isn't listed: reload the page once, then check for the login page]
    ├── Enter the symbol and read its last price
    ├── Set the action, quantity, order type and limit price
    ├── AsyncBrowserManager.click() [Preview]
    ├── Check the preview against the order
    ├── ── a failure below this line is never reported as an ended session ──
    ├── Return an OrderResult: PREVIEWED [dry order]
    └── AsyncBrowserManager.click() [Place Order], wait for the confirmation, return an OrderResult: PLACED [live order]
```

If the browser is on the login page after a navigation, or when a step above the line fails, `place_order()` raises SessionExpiredError: nothing was placed. A failure below the line keeps its own error, because the order may have been placed.

### Session Validation Flow

```text
AsyncAuthModule.validate_session()
├── Clear the authentication state, return False [no open browser]
├── AsyncAuthModule._check_session()
│   ├── AsyncBrowserManager.goto(SUMMARY_URL)
│   ├── Check URL for login redirect
│   ├── AsyncBrowserManager.get_cookies()
│   ├── Find the FC cookie
│   └── Update SessionData [authenticated, last_validated_at; expires_at None, as FC is a session cookie]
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

Nothing retries an operation: applications choose their own retry strategy, and [Rate Limiting](exceptions.md#rate-limiting) says why a failed login must not be retried in a loop. A few steps repeat on their own where Fidelity's page is slow to settle: `AsyncAccountModule.download_positions_csv()` clicks Available Actions again with `force=True` after a click times out, and `AsyncTradingModule._select_account()` reloads the trade ticket once when the account is missing from its dropdown.

## Key Design Patterns

### 1. Layered Architecture

- Clear separation between client, core, models, and utilities
- Each layer has specific responsibilities and dependencies flow downward

### 2. Dependency Injection

- AsyncBrowserManager is injected into core modules
- Enables testing and modularity

### 3. Session State Management

- Centralized session handling through SessionData model
- Browser state persistence for seamless restoration

### 4. Error Handling Hierarchy

- One exception class per condition a caller acts on; the [Exception Handling Guide](exceptions.md) lists them
- Each core module raises its own error type from errors outside pyfidelity

### 5. Configuration Management

- Centralized configuration with environment variable support
- Separate concerns for browser and timeout settings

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
├── _core.trading.AsyncTradingModule
├── models.*
├── exceptions.*
└── _utils.logging

_core/auth.py
├── _core.browser.AsyncBrowserManager
├── _core.session.SessionData
├── _pages [login, session]
├── _redaction.url_without_query
├── exceptions.*
├── _utils.exception_handlers
├── _utils.logging
└── _utils.validators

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
├── exceptions.*
├── _utils._json_values
├── _utils.exception_handlers
└── _utils.logging

_core/_page_fetch.py
├── _core.browser.AsyncBrowserManager
├── _pages.session
└── exceptions.*

models/account.py
├── exceptions.AccountError
└── models.position.Position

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
