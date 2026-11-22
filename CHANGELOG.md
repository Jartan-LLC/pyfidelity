# Changelog

This file lists what changes for users in each release.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

<!--
Add each change users will notice, under a heading such as ### Added, ### Changed or ### Fixed.
Say what changes for them, not how or why it was done.
Say what they must do to upgrade, if anything.
Put a breaking change first under its heading, starting with "Breaking:".
-->

### Added

- `mask_account()` and `url_without_query()` in `pyfidelity.exceptions` return an account number
  and a URL as pyfidelity's messages show them, for apps that log or display an exception's
  `context`.

### Changed

- Breaking: `place_order()` and `get_current_price()` raise `TradingError`, with
  `context["account_not_found"]` set, when the trade ticket's account list doesn't show the
  account after a page reload, instead of `BrowserError`. Where you caught `BrowserError` for
  that case, catch `TradingError`.
- Breaking: the error log records pyfidelity writes when an unexpected exception fails a browser,
  login, trading or account operation carry their context (`operation`, `account_number`, `url`,
  `order`, …) in one `context` dict, as pyfidelity's other error records already do, instead of as
  record attributes. A log handler or format that reads `record.account_number` or `%(url)s` reads
  `record.context["account_number"]` instead.

### Removed

- Breaking: `FidelityConfig.get_account_option_selector()`, whose selector held the whole account
  number. The trade ticket's account options are `config.SELECTORS["account_options"]`; find the
  account's option by its text.
- Breaking: `BrowserConfig.timeout` and the `FIDELITY_TIMEOUT` environment variable that set it.
  Setting it never changed a timeout. Remove reads of `config.browser.timeout` and
  `BrowserConfig(timeout=...)`; the timeouts pyfidelity uses are in `config.timeouts`.

### Fixed

- `place_order()` raises `TradingError` with `position_not_owned` when you sell a stock the
  account doesn't hold, instead of "Order preview failed - no place order button found" after a
  10-second wait. Order-preview errors pyfidelity doesn't recognise raise `TradingError` with
  Fidelity's message ("Order error: …").
- `get_simple_accounts()`, `get_current_price()` and `place_order()` fail with `BrowserError`
  after the element wait (`config.timeouts.element_wait`, 10 seconds by default) when a balance or
  the last price never appears on the page, instead of after 30 seconds.
- pyfidelity's exception messages, and its warning and error log records with the context they
  carry, show an account by its last four characters, a page URL without its query and the session
  file by its name, instead of the whole value. An exception's `context` still holds the full
  values.
  - Tracebacks in those records can still show them: they include Playwright's and Fidelity's own
    error text.
- When `AsyncBrowserManager.goto()` fails, the `BrowserError` text and its error log record show
  the URL you passed without its query: the text as "(Target URL: …)" and the record under
  `context["target_url"]`. Before, the text showed the whole URL as "(Selector: …)" and the
  record held it under `context["selector"]`. The record's traceback still shows the whole URL, in
  Playwright's error text. The exception's `context["target_url"]` holds the full URL;
  `context["selector"]` no longer does.
- When `login()` fails on an unexpected error and you passed `save_device` as its third positional
  argument, the `AuthenticationError`'s `context` and its error log record no longer hold your
  password under `"username"`.
- The `TradingError` that `place_order()` or `get_current_price()` raises on an unexpected error
  now holds what you passed: the order in `context["order"]`, which carries only the account's
  last four characters, or the symbol and account number in `context["symbol"]` and
  `context["account_number"]`. `get_current_price()`'s message shows that symbol; its log record
  shows the account by its last four characters.
- A method you decorate with `auth_operation`, `trading_operation` or `account_operation` from
  `pyfidelity.utils.exception_handlers` raises its pyfidelity error, and logs it, when it fails
  on an unexpected exception and has a parameter named like a log record attribute (`module`,
  `name`, `msg`, …), instead of raising `KeyError` and logging nothing.

## [4.0.0-rc.1] - 2026-11-10

### Added

- pyfidelity ships its type annotations (`py.typed`), so type checkers such as pyright and mypy
  check your calls against them.
- The package declares its license: proprietary, all rights reserved (`LicenseRef-Proprietary`),
  and the wheel and sdist include `LICENSE`.

### Changed

- Breaking: pyfidelity requires Python 3.13 or later; Python 3.10, 3.11 and 3.12 are no longer
  supported.
- Breaking: `FidelityAsyncClient.place_order()` takes an `Order` instead of the order's fields:
  pass `place_order(Order(account_number=..., symbol=..., ...))`. It returns a copy of the
  `Order`, updated with the result; the one you pass is not changed.
- Breaking: an `Order`'s `push_penny` defaults to `False`, as `place_order()`'s did not: a market
  order for a stock under $1.00 now raises `TradingError` instead of becoming a limit order. Set
  `push_penny=True` on the `Order` for the old behaviour.
- Breaking: the two-factor exceptions end in `Error`: `TwoFactorRequiredError`,
  `AppNotificationRequiredError`, `SMSCodeRequiredError` and `TOTPCodeRequiredError`.
- Breaking: `AsyncBrowserManager`'s methods take `timeout_ms` instead of `timeout` (still in
  milliseconds).
- Breaking: `validate_order_type()` takes `order_type` instead of `type`.
- Breaking: the loading-spinner selectors moved from `FidelityConfig.SELECTORS["fidelity_loading"]`
  to `FidelityConfig.LOADING_SELECTORS`, a tuple.

### Removed

- Breaking: the `dev` extra is gone. Install `pyfidelity`, not `pyfidelity[dev]`.
- Breaking: the `AsyncFidelityClient` alias. Use `FidelityAsyncClient`.
- Breaking: unused `FidelityConfig.SELECTORS` keys (`totp_input`, `all_accounts_header`,
  `account_option`, `close_dialog_button`, `from_dropdown`, `to_dropdown`,
  `transfer_amount_input`, `old_limit_price_label`) and `FidelityConfig.XPATH_SELECTORS`'s
  `account_balance`.

### Fixed

- `FidelityConfig.for_testing()` no longer raises `AttributeError`, and neither it nor
  `FidelityConfig.from_env()` changes the browser and timeout settings of other configs.
- A NaN quantity, price, percentage or number raises `ValidationError` instead of
  `decimal.InvalidOperation`, and `validate_positive_number()` and `validate_range()` reject
  Infinity.

[Unreleased]: https://github.com/Jartan-LLC/pyfidelity/compare/v4.0.0-rc.1...HEAD
[4.0.0-rc.1]: https://github.com/Jartan-LLC/pyfidelity/releases/tag/v4.0.0-rc.1
