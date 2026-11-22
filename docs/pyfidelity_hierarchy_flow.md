# PyFidelity Library Hierarchy and Flow Documentation

## Overview

The PyFidelity library is structured as an async-first client library for interacting with Fidelity's web interface. The architecture follows a layered approach with clear separation of concerns between client interface, core functionality, data models, and utilities.

## Architecture Layers

### 1. Client Layer

- **FidelityAsyncClient** (`async_client.py`) - Main entry point and orchestrator

### 2. Core Layer

- **AsyncAuthModule** (`core/auth.py`) - Session management and login flows
- **AsyncBrowserManager** (`core/browser.py`) - Playwright browser automation
- **AsyncAccountModule** (`core/accounts.py`) - Account data retrieval and processing
- **Page fetch** (`core/_page_fetch.py`, private) - Calls to Fidelity's endpoints with `fetch()` inside the logged-in page, and checks on what came back

### 3. Model Layer

- **Data Models** (`models/`) - Structured data representations
- **SessionData** (`models/session.py`) - Session state persistence

### 4. Utility Layer

- **Retry Logic** (`utils/retry.py`) - Robust error handling and retries
- **Logging** (`utils/logging.py`) - Centralized logging configuration
- **Validators** (`utils/validators.py`) - Input validation utilities
- **JSON values** (`utils/_json_values.py`, private) - Objects and amounts read from Fidelity's parsed JSON

### 5. Configuration Layer

- **FidelityConfig** (`config.py`) - Centralized configuration management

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
- `load_session()` - Restore session from JSON file
- `get_accounts()` - Retrieve account information with positions
- `get_simple_accounts()` - Get accounts without positions (faster)
- `get_account_numbers()` - Get account numbers only, reading no balance
- `get_positions()` - Get position data for accounts
- `close()` - Clean up resources

**Dependencies**:

- `core.browser.AsyncBrowserManager` - For browser automation
- `core.auth.AsyncAuthModule` - For authentication operations
- `core.accounts.AsyncAccountModule` - For account operations
- `models.session.SessionData` - For session state management
- `models.account.Account` - For account data structures
- `models.position.Position` - For position data structures
- `utils.logging` - For logging configuration

### Core Modules

#### AsyncAuthModule

**File**: `src/pyfidelity/core/auth.py`

**Primary Responsibilities**:

- Handle login flow automation with username/password
- Manage 2FA flows (app notifications, SMS, TOTP)
- Session validation and expiration checking
- Browser state management for session persistence

**Key Methods**:

- `login()` - Execute login sequence with credentials
- `_handle_2fa()` - Detect and initiate 2FA flows
- `confirm_2fa()` - Complete app notification flow
- `submit_2fa()` - Submit 2FA codes
- `validate_session()` - Check session validity via connect.sid cookie
- `get_current_session_data()` - Extract session state for persistence
- `restore_from_session()` - Restore authentication from session data
- `logout()` - Clean logout and resource cleanup

**Dependencies**:

- `core.browser.AsyncBrowserManager` - For web automation
- `models.session.SessionData` - For session state persistence
- `config.FidelityConfig` - For selectors and URLs
- `utils.validators.validate_non_empty_string` - For input validation
- `exceptions` - For authentication-specific errors

#### AsyncBrowserManager

**File**: `src/pyfidelity/core/browser.py`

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
- `click()`, `fill()`, `select_option()` - Element interaction
- `get_cookies()` - Extract session cookies
- `get_state()` - Extract browser state for persistence
- `is_visible()` - Element visibility checking

**Dependencies**:

- `playwright` - Browser automation framework
- `camoufox` - Firefox build that hides automation inside the browser; its fingerprint is saved with the session
- `config.FidelityConfig` - For browser settings and selectors
- `exceptions` - For browser-specific errors

#### AsyncAccountModule

**File**: `src/pyfidelity/core/accounts.py`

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
- `_determine_account_type()` - Classify account types from names

**Dependencies**:

- `core.browser.AsyncBrowserManager` - For page navigation and the positions download
- `core._page_fetch` - For the account request, made inside the page
- `utils._json_values` - For the response's objects and balances
- `models.account.Account` - For account data structure
- `models.position.Position` - For position data structure
- `config.FidelityConfig` - For URLs and selectors
- `exceptions` - For account-specific errors

### Model Layer

#### Account Model

**File**: `src/pyfidelity/models/account.py`

**Primary Responsibilities**:

- Account data structure definition with required fields
- Account type enumeration (IRA, Individual, Joint, etc.)
- Container for position data

**Key Components**:

- `AccountType` enum - Account type classifications
- `Account` dataclass - Account data structure with positions list
- Required fields: account_number, account_name, account_type, total_value, available_cash (total_value and available_cash may be None)
- `balance_errors` - field name -> `AccountError` for each balance that could not be read; filled only with `allow_unreadable_balances=True`

#### Position Model

**File**: `src/pyfidelity/models/position.py`

**Primary Responsibilities**:

- Position data structure definition
- Position type enumeration (LONG, CASH)
- Financial calculations and metadata

**Key Components**:

- `PositionType` enum - Position classifications
- `Position` dataclass - Comprehensive position data
- Fields for prices, gains/losses, percentages, cost basis

#### SessionData Model

**File**: `src/pyfidelity/models/session.py`

**Primary Responsibilities**:

- Session state container for persistence
- Browser state storage (Playwright storage_state)
- Authentication metadata and timestamps

**Key Components**:

- `SessionData` dataclass - Session persistence structure
- Fields: username, timestamps, browser_state, authentication status

### Utility Layer

#### Retry Utilities

**File**: `src/pyfidelity/utils/retry.py`

**Primary Responsibilities**:

- Configurable retry logic with exponential backoff
- Exception classification for retry decisions
- Both decorator and function-based retry patterns

**Key Components**:

- `retry_with_backoff()` decorator - Async/sync retry wrapper
- `calculate_delay()` - Exponential backoff calculation
- `RetryableError` - Base class for retryable exceptions

#### Logging Utilities

**File**: `src/pyfidelity/utils/logging.py`

**Primary Responsibilities**:

- Logger creation following Python standards
- Sensitive data sanitization for logs
- No configuration (left to applications)

#### Validators

**File**: `src/pyfidelity/utils/validators.py`

**Primary Responsibilities**:

- Input validation for symbols, account numbers, quantities
- Data format normalization and cleaning
- Range and format checking

### Configuration Layer

#### FidelityConfig

**File**: `src/pyfidelity/config.py`

**Primary Responsibilities**:

- Centralized URL and selector management
- Browser, retry, and timeout configuration
- Environment variable integration

**Key Components**:

- URL constants for Fidelity pages
- CSS/XPath selectors for elements
- Configuration dataclasses for different concerns

## Call Flow Hierarchies

### Authentication Flow

```text
FidelityAsyncClient.login()
├── AsyncAuthModule.login()
│   ├── AsyncBrowserManager.start(browser_state) [persistent cookies from session file, if any]
│   ├── AsyncBrowserManager.goto(LOGIN_URL)
│   ├── AsyncBrowserManager.fill() [username/password]
│   ├── AsyncBrowserManager.click() [login button]
│   ├── AsyncAuthModule._handle_2fa()
│   │   ├── Check for 2FA requirements
│   │   ├── Raise TOTPCodeRequiredError [if TOTP needed]
│   │   └── Raise AppNotificationRequiredError [if app notification]
│   └── AsyncAuthModule.validate_session()
└── FidelityAsyncClient.save_session() [if requested]
```

### 2FA Completion Flow

```text
FidelityAsyncClient.submit_2fa() / confirm_2fa()
├── AsyncAuthModule.submit_2fa() / confirm_2fa()
│   ├── AsyncBrowserManager.fill() [for SMS/TOTP codes]
│   ├── AsyncBrowserManager.click() [submit button]
│   └── AsyncAuthModule.validate_session()
└── FidelityAsyncClient.save_session() [if requested]
```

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
├── Convert to SessionData object
└── AsyncAuthModule.restore_from_session()
    ├── AsyncBrowserManager.start(browser_state)
    └── AsyncAuthModule.validate_session()

FidelityAsyncClient.close()
├── FidelityAsyncClient.save_session() [if this client loaded or saved the session file and is authenticated]
└── AsyncBrowserManager.close()
```

### Account Data Retrieval Flow

```text
FidelityAsyncClient.get_accounts()
├── AsyncAccountModule.get_accounts()
│   ├── AsyncAccountModule.get_simple_accounts()
│   │   ├── fetch() in the page: GET TRANSFER_URL [its HTML holds the CSRF token]
│   │   │   └── AsyncBrowserManager.goto(TRANSFER_URL) [only off Fidelity's origin, or no token in the HTML]
│   │   ├── fetch() in the page: POST TRANSFER_ELIGIBILITY_FROM_URL [every account and its balances]
│   │   ├── Determine account types from names
│   │   └── Map each account's balances to Decimal or None
│   ├── AsyncAccountModule.get_positions()
│   │   ├── AsyncAccountModule.download_positions_csv()
│   │   │   ├── AsyncBrowserManager.goto(POSITIONS_URL)
│   │   │   ├── AsyncBrowserManager.click() [Available Actions]
│   │   │   └── AsyncBrowserManager.click() [Download]
│   │   └── AsyncAccountModule._parse_positions_csv()
│   │       ├── Parse CSV rows into Position objects
│   │       ├── Group positions by account number
│   │       └── Return Dict[account_number, List[Position]]
│   └── Merge positions into account objects
└── Return List[Account] with positions
```

### Session Validation Flow

```text
AsyncAuthModule.validate_session()
├── AsyncBrowserManager.goto(SUMMARY_URL)
├── Check URL for login redirect
├── AsyncBrowserManager.get_cookies()
├── Find connect.sid cookie
├── Validate cookie format and expiration
├── Update SessionData with expiration
└── Return validation result
```

### Error Handling Flow

```text
Any Core Operation
├── @retry_with_backoff decorator [if applied]
│   ├── Execute operation
│   ├── Catch retryable exceptions
│   ├── Calculate exponential backoff delay
│   ├── Log retry attempt
│   └── Re-raise if max retries exceeded
├── Custom exception handling per module
│   ├── AuthenticationError for auth failures
│   ├── BrowserError for browser issues
│   ├── AccountError for account operations
│   └── ValidationError for input validation
└── Propagate to FidelityAsyncClient
```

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

- Specific exception types for different error categories
- Retry logic for transient failures

### 5. Configuration Management

- Centralized configuration with environment variable support
- Separate concerns for browser, retry, and timeout settings

### 6. Data Model Validation

- Input validation at model boundaries
- Type safety through dataclasses and enums

## Module Interdependencies

### Import Hierarchy (excluding trading.py)

```text
pyfidelity/__init__.py
├── async_client.FidelityAsyncClient
├── exceptions.*
├── models.account.*
├── models.order.*
└── models.position.*

async_client.py
├── core.browser.AsyncBrowserManager
├── core.auth.AsyncAuthModule
├── core.accounts.AsyncAccountModule
├── models.*
├── exceptions.*
└── utils.logging

core/auth.py
├── core.browser.AsyncBrowserManager
├── models.session.SessionData
├── config
├── exceptions.*
├── utils.logging
└── utils.validators

core/browser.py
├── config
├── exceptions.*
└── utils.logging

core/accounts.py
├── core._page_fetch
├── core.browser.AsyncBrowserManager
├── models.account.*
├── models.position.*
├── config
├── exceptions.*
├── utils._json_values
├── utils.exception_handlers
└── utils.logging

core/_page_fetch.py
├── core.browser.AsyncBrowserManager
├── config
└── exceptions.*

models/account.py
└── models.position.Position

utils/retry.py
├── config
└── exceptions.*

utils/validators.py
└── exceptions.*
```

This hierarchy shows a clean dependency flow with no circular dependencies, enabling maintainable and testable code.
