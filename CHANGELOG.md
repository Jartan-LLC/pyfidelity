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

### Fixed

- `get_accounts()` returns accounts that appear in Fidelity's positions download but not in its
  list of accounts money can move from, with their name and positions from the download, `None`
  for their balances and `balances_as_of`, and a warning that counts them without naming any
  account. Their positions were dropped. `get_simple_accounts()` and `get_account_numbers()`
  still return only the accounts in the transfer-source list, and the docstrings now say so.

## [4.0.0] - 2026-12-28

### Added

- pyfidelity ships its type annotations (`py.typed`), so type checkers such as pyright and mypy
  check your calls against them.
- The package declares its licence, MIT, and the wheel and sdist include `LICENSE`. 4.0.0-rc.1
  declared it proprietary.
- The documentation is on a public site: <https://jartan-llc.github.io/pyfidelity/>. It covers
  the latest full release.
- A [support policy](https://jartan-llc.github.io/pyfidelity/support.html): what versions cover,
  the supported Pythons, which versions get fixes, and how long a deprecated name stays.
- A [limitations page](https://jartan-llc.github.io/pyfidelity/limitations.html): what pyfidelity
  can't do, what to know before you trade or log in, and what had no live check.
- The README and the docs' first page say that pyfidelity is unofficial, isn't affiliated with
  Fidelity and trades real money.
- The docs say that the session file is a live login, and how to keep it safe.
- `FidelityAsyncClient` takes `page_load_timeout_ms` (60000 by default) and `element_timeout_ms`
  (10000 by default), so two clients in one process can wait differently. A value that isn't a
  positive whole number raises `ValidationError`. Neither shortens a wait after an order is
  submitted.
- `request_sms_code()`, which has Fidelity text a code from any 2FA page that leads to one. It
  returns `True` when `submit_2fa()` can take the code, and `False` when the login has gone through
  meanwhile. It raises `AuthenticationError` when Fidelity offers no text message, as for an account
  without a phone number.
- `confirm_2fa()` takes `timeout_ms`: how long it waits for the app notification's approval (two
  minutes by default).
- A class for each condition a caller acts on, exported from `pyfidelity`:
  - `SessionExpiredError`, `SessionStateError`, `InvalidCredentialsError` and `RateLimitedError`,
    under `AuthenticationError`; `TwoFactorCodeRejectedError`, under `TwoFactorRequiredError`.
  - `OrderRejectedError`, `TicketMismatchError` and `SymbolNotFoundError`, under `TradingError`.
    `OrderRejectedError` has `reason`, an `OrderRejection`, and `fidelity_message`, the dialog's
    text with `#` in place of each word that holds a digit, except the message code at its start.
  - `PageChangedError`, under `FidelityAPIError`, for a Fidelity page or response that no longer has
    the shape pyfidelity reads. Under it are `LoginPageChangedError`, `AccountPageChangedError` and
    `TradingPageChangedError`, which are also under `AuthenticationError`, `AccountError` and
    `TradingError`, in that order.
  - `BrowserTimeoutError`, under `BrowserError`.
  - `OrderMayBePlacedError`, under `FidelityAPIError` only, for an order that may have been placed.
- `AppNotificationFailedError`, a `TwoFactorRequiredError`, for an app notification that ended
  without an approval. It isn't an `AppNotificationRequiredError`, as the notification can't be
  approved any more.
- `OrderResult` and `OrderOutcome`, exported from `pyfidelity` and `pyfidelity.models`. A result
  can't be changed.
- `OrderResult.confirmation_number` holds Fidelity's confirmation number for a placed order. It is
  `None` when the page showed no number, or none that can be told for certain.
- `Position.unparsed_fields`, a dictionary from field name to the text of a cell that couldn't be
  read.
- `PositionType.SHORT`.
- `pyfidelity.models` exports `PositionType`, as `pyfidelity` does.

### Changed

- Breaking: pyfidelity requires Python 3.13 or later; Python 3.10, 3.11 and 3.12 are no longer
  supported.
- Breaking: the public API is what `pyfidelity`, `pyfidelity.models` and `pyfidelity.exceptions`
  export. The other modules are private, and importing one by its old name raises `ImportError`:
  - `pyfidelity.core` is now `pyfidelity._core`, and `pyfidelity.utils` is `pyfidelity._utils`. Use
    the client's methods, and import the validators from `pyfidelity`.
  - `pyfidelity.models.session` is internal; nothing replaces it.
- Breaking: the client's `browser`, `auth`, `accounts` and `trading` attributes are private. Call
  the client's own methods, which check that you are logged in.
- Breaking: every option of `FidelityAsyncClient` is keyword-only, and so are the options of
  `login()` (`save_device`, `save_session`), `confirm_2fa()` (`save_session`) and `submit_2fa()`
  (`save_device`, `save_session`); passing one by position raises `TypeError`. The username,
  password and code can still be passed by position.
- Breaking: `FidelityAsyncClient` raises `ValidationError` when `headless` isn't `True` or `False`,
  or `session_file_path` isn't a `str`, a `Path` or `None`, before it starts anything. A string
  such as `"false"` for `headless` went to the browser as given, and a number as
  `session_file_path` raised `TypeError`.
- Breaking: every field of `Order`, `Account` and `Position` is keyword-only; passing one by
  position raises `TypeError`. A positional `Order` could place a live order through its sixth
  argument.
- Breaking: `FidelityAsyncClient.session_file_path` can no longer be assigned. Pass it when you
  create the client. It is always a `Path` or `None`.
- Breaking: a leading `~` or `~user` in `session_file_path` is expanded to that home folder, for a
  `str` and a `Path`. The file went into a folder named `~` in the working directory. A file already
  there isn't found any more, and it holds a live login: move it to your home folder or delete it.
- Breaking: `repr()` and `str()` of a model no longer show every field. Read the fields you need, or
  `dataclasses.asdict()`, which still gives every value in full. What each prints now:
  - `Account`: its account number, masked (`***5678`).
  - `Position`: its account number, masked, its symbol and its position type.
  - `Order`: what `Order.to_safe_dict()` returns.
- Breaking: logger names changed with the modules, as from `pyfidelity.core.auth` to
  `pyfidelity._core.auth`. Configure the `pyfidelity` logger, which every one of them is under.
- Breaking: the error log records pyfidelity writes when an unexpected exception fails a browser,
  login, trading or account operation carry their context (`operation`, `account_number`, `url`,
  `order`, …) in one `context` dict, as pyfidelity's other error records already do, instead of as
  record attributes. A log handler or format that reads `record.account_number` or `%(url)s` reads
  `record.context["account_number"]` instead.
- Breaking: the two-factor exceptions end in `Error`: `TwoFactorRequiredError`,
  `AppNotificationRequiredError`, `SMSCodeRequiredError` and `TOTPCodeRequiredError`.
- Breaking: bad order input always raises `ValidationError`. A limit order without a price, a
  market order for a stock under $1.00 and an unknown order type raised `TradingError`.
- Breaking: an exception's `context` holds account numbers masked (`***5678`) and URLs without
  their query or fragment, as its message already did. Code that read a full account number from
  `context` must use the one it passed in.
- Breaking: the text of an `AuthenticationError` or a `TradingError` no longer repeats its reason in
  parentheses. Messages, `operation` and `context` can change in any release; branch on the class
  and its typed attributes.
- Breaking: `context` no longer holds the keys a class or attribute replaces:
  - `session_validation_error`: catch `SessionExpiredError`. `load_session()` and
    `validate_session()` return `False` instead of raising it.
  - `session_state_error`: catch `SessionStateError`. `load_session()` returns `False` instead of
    raising it for a missing file.
  - `invalid_credentials`, `rate_limited`: catch `InvalidCredentialsError`, `RateLimitedError`.
  - `2fa_required`, `2fa_type`: catch `TwoFactorRequiredError` or its subclass.
  - `insufficient_funds`, `position_not_owned`, `conflicting_order`, `account_restricted`,
    `foreign_settlement_fee`: read `OrderRejectedError.reason`.
  - `invalid_order` and `error_text`, for an order Fidelity refused with a dialog: read
    `OrderRejectedError.fidelity_message`. `invalid_order` and `reason`, for bad input: catch
    `ValidationError`.
  - `order_execution_error`: catch `TicketMismatchError`.
  - `timeout`: catch `BrowserTimeoutError`.
  - `csurf_token_missing` is now `csrf_token_missing`, as for accounts.
- Breaking: `login()`, `confirm_2fa()`, `submit_2fa()`, `save_session()` and `clear_session()`
  return `None`; they returned `True`. `if await client.login(...)` must change, because `None` is
  false: a call that returns has succeeded.
- Breaking: `load_session()` returns `False` when there is no session file, or when Fidelity no
  longer accepts the session in it. It raised an `AuthenticationError`. Code that logged in from
  `except AuthenticationError` must test the value, or it never logs in:

  ```python
  if not await client.load_session():
      await client.login(username, password)
  ```

  A client without a `session_file_path`, a file that can't be read and a page that fails to load
  still raise.
- Breaking: `validate_session()` returns `False` for a session Fidelity ended, and on a client with
  no open browser. It raised an `AuthenticationError` and a `BrowserError`.
- Breaking: after a call raises `SessionExpiredError`, the client is logged out: `is_authenticated`
  is false and `username` is `None`. A later data call or `save_session()` raises
  `SessionStateError` until you log in again. `close()` and the next `login()` don't save the
  ended session over the session file.
- Breaking: `login()` on a logged-in client ends the earlier login and logs in again. It raised a
  `BrowserError`. If that session is kept in the session file, it is saved first; a save that fails
  logs the warning `close()` logs, and the login goes on.
- Breaking: `load_session()` on a client with an open browser replaces the browser and ends an
  earlier login, without saving it. It raised a `BrowserError`. A missing or unusable file still
  changes nothing.
- Breaking: `login()` and `confirm_2fa()` save the session by default when the client has a
  `session_file_path`, as `submit_2fa()` did. Pass `save_session=False` to keep them from writing
  the file.
- Breaking: a login no longer raises when it is asked to save without a `session_file_path`, or when
  the save fails. Without a path it saves nothing; a failed save is logged as a warning, and the
  client stays logged in. To know that the session was saved, call `save_session()`, which raises.
- Breaking: after a login with `save_session=False`, `close()` no longer saves the session, even if
  an earlier `load_session()` or `save_session()` used the file. Call `save_session()` to save it.
- Breaking: `load_session()`, `save_session()` and `clear_session()` raise `SessionStateError` when
  the session file can't be read, decoded, written or deleted. They let the original error out: a
  `JSONDecodeError`, `UnicodeDecodeError`, `TypeError`, `AttributeError` or `OSError`. It is now the
  `__cause__`, without any of the file's content.
- Breaking: the session file gains `version` and loses `created_at`, `last_validated_at`,
  `expires_at` and `is_authenticated`, which nothing used. A file from 4.0.0-rc.1 still restores,
  but 4.0.0-rc.1 can't read a file 4.0.0 wrote.
- Breaking: a session file without a `username`, or with a field of the wrong type, isn't used for a
  login's saved device either. `login()` logs a warning and goes on as a new device.
- Breaking: `login()` raises `LoginPageChangedError` for a page it doesn't know, such as a locked
  account or details to verify, and closes the browser. It raised `TwoFactorRequiredError` and left
  the browser open. The new class is no 2FA error: log in with a normal browser to see what the page
  wants. It is raised once the page has lasted `page_load_timeout_ms`, as the page may still be
  loading until then.
- Breaking: `login()` raises `AppNotificationRequiredError` only once the page shows that the
  notification was sent. If the page still offers to send it after `page_load_timeout_ms`,
  `login()` raises `BrowserTimeoutError` and closes the browser; the notification may have been
  sent.
- Breaking: `login()` and `confirm_2fa()` no longer have Fidelity text a code; only the new
  `request_sms_code()` does. A handler of `SMSCodeRequiredError` must call it first, and ask for the
  code only when it returns `True`:

  ```python
  except SMSCodeRequiredError:
      if await client.request_sms_code():
          await client.submit_2fa(input("SMS code: "))
      else:  # the login has gone through: no text was sent
          await client.confirm_2fa()
  ```

- Breaking: `confirm_2fa()` waits for the notification's approval, for up to `timeout_ms` (two
  minutes by default). If it is still pending then, it raises `AppNotificationRequiredError`, and
  calling again waits again for the same notification. It looked once, and for a notification that
  was still pending it asked for a text and raised `SMSCodeRequiredError`.
- Breaking: `confirm_2fa()` raises `AppNotificationFailedError` when the notification ended without
  an approval. It asked for a text and raised `SMSCodeRequiredError`.
- Breaking: `submit_2fa()` raises `TwoFactorCodeRejectedError` for a code Fidelity rejects, and the
  page stays, so another `submit_2fa()` works without a new login. It raised an
  `AuthenticationError` for an ended session and left the page.
- Breaking: `submit_2fa()` waits for Fidelity's answer for up to `page_load_timeout_ms`. If none
  comes it raises `BrowserTimeoutError`; the code may have been accepted, and calling `submit_2fa()`
  or `confirm_2fa()` again then finishes the login.
- Breaking: `confirm_2fa()` and `submit_2fa()` raise the error of the page they find, such as
  `RateLimitedError` or `LoginPageChangedError`, instead of an `AuthenticationError` for an ended
  session.
- Breaking: a `confirm_2fa()` or `submit_2fa()` that fails with anything but a
  `TwoFactorRequiredError`, a `BrowserError` or a `ValidationError` closes the browser and leaves
  the client logged out. It left the browser open.
- Breaking: `get_accounts()`, `get_simple_accounts()`, `get_account_numbers()`, `get_positions()`,
  `get_current_price()` and `place_order()` raise `SessionExpiredError`, an `AuthenticationError`,
  as soon as Fidelity sends the browser, or a request they make, to its login page. They raised
  `AccountError`, or a `BrowserError` after waiting for an element, so a handler for those no
  longer catches it; catch `SessionExpiredError` to log in again. `get_accounts()` does the same
  when the session ends after the balances were read. From `place_order()` it means nothing was
  placed: a failure from the Place Order click on raises `OrderMayBePlacedError`. An HTTP error,
  401 and 403 included, raises `AccountError` or `TradingError` with `status_code`, not
  `AuthenticationError`.
- Breaking: `get_accounts()`, `get_simple_accounts()` and `get_account_numbers()` no longer list
  accounts in the transfer page dropdown's order, and pyfidelity guarantees no order. Find an
  account by its `account_number`, not by its position in the list.
- Breaking: the error for an unreadable balance, now an `AccountPageChangedError`, no longer holds
  the value Fidelity sent. Its message and `context["value_type"]` name the value's type, and
  `context["text"]` is gone.
- Breaking: `get_positions()` and `get_accounts()` raise `AccountError` when the positions download
  is empty or has a header but no rows. They returned `{}` and accounts without positions, as if
  nothing was held. `get_positions()` still returns `{}` when the download holds only rows that are
  skipped on purpose: managed accounts, pending activity and disclaimers.
- Breaking: they also raise `AccountError` when a position's row shows the marks of an unquoted
  comma in an amount: text beyond the last column, an amount in the Type column, or a dollar amount
  split at its thousands comma. Its values were read from the wrong columns.
- Breaking: `Account.positions` can be `None`, which means the positions weren't read, as in
  accounts from `get_simple_accounts()` and in managed accounts from `get_accounts()`. An empty list
  means the positions download lists none for the account.
- Breaking: a number in a `Position` is `None` when its cell can't be read, such as `--` or `n/a`,
  and `unparsed_fields` holds the cell's text. It was 0, so code that checked for 0 must check for
  `None`. A blank cell is `None` without an entry, also when it holds only spaces.
- Breaking: amounts and percents are read in the same form: a sign or parentheses, commas between
  groups of three digits, and `$` for an amount or `%` for a percent. Percents such as `+1,234.56%`
  and `(2.10%)` keep their value, where they were 0. Any other text can't be read, such as `1,5`,
  which was 15.
- Breaking: these fields have new names:

  | Model | Old name | New name |
  |---|---|---|
  | `Account` | `available_cash` | `cash_available_to_withdraw` |
  | `Account` | `last_updated` | `balances_as_of` |
  | `Position` | `type` | `position_type` |
  | `Position` | `todays_gainloss_dollar` | `todays_gain_loss` |
  | `Position` | `todays_gainloss_percent` | `todays_gain_loss_percent` |
  | `Position` | `total_gainloss_dollar` | `total_gain_loss` |
  | `Position` | `total_gainloss_percent` | `total_gain_loss_percent` |
  | `Position` | `cost_basis_total` | `total_cost_basis` |
  | `Position` | `last_updated` | `downloaded_at` |

- Breaking: the key `"available_cash"` in `Account.balance_errors` is now
  `"cash_available_to_withdraw"`.
- Breaking: `Account.balances_as_of` is the time Fidelity gives for the balances, not the time
  pyfidelity read the response. It is `None` if Fidelity gives none.
- Breaking: `Position` can't be built without `downloaded_at`.
- Breaking: `Position.symbol` no longer ends in the `**` that marks a core position: `SPAXX`, not
  `SPAXX**`.
- Breaking: `Position.account_name` keeps the download's casing. It was in capitals.
- Breaking: `Position.position_type` is `CASH` for every core position, also in a fund pyfidelity
  doesn't list, and `SHORT` for a negative quantity or a row Fidelity types as Short. These were
  `LONG`.
- Breaking: `Position.description` is `None` when Fidelity gives none. It was `""`.
- Breaking: `get_current_price()` takes only the symbol; remove `account_number` from calls. It no
  longer lists your accounts first or raises `AccountError`.
- Breaking: `get_current_price()` raises `TradingError` for an unknown symbol, with Fidelity's
  `error_code` and `error_text` when it sends them, instead of `BrowserError` after the element
  wait.
- Breaking: `get_current_price()` raises `TradingError` for a quote whose last price is 0 or
  below, which it returned. Handle `TradingError` where you read the price.
- Breaking: `FidelityAsyncClient.place_order()` takes an `Order` instead of the order's fields, and
  returns an `OrderResult`, not an `Order`: pass `place_order(Order(account_number=..., symbol=...,
  ...))`. A dry run is `OrderOutcome.PREVIEWED` and has no time; it reported `executed=True` and a
  time, as a live order did. An order Fidelity confirmed is `OrderOutcome.PLACED`.

  | On the returned order | On the result |
  |---|---|
  | `executed` | `outcome`, an `OrderOutcome` |
  | `executed_at` | `placed_at`, `None` for a dry run |
  | `order_type` | `entered_order_type`; `request.order_type` is what you asked for |
  | `limit_price` | `entered_limit_price`, the price read from the ticket and `None` for a market order; `request.limit_price` is what you asked for |
  | `account_number`, `symbol`, `quantity`, `action`, `dry`, `created_at` | the same name on `request` |

- Breaking: `request` holds the account number, symbol and quantity as you gave them. The returned
  order held them normalized, such as an account number without dashes.
- Breaking: `place_order()` raises `ValidationError` for anything but an `Order`, an earlier result
  included. To place an order again, pass an `Order`.
- Breaking: `Order` takes only the types its fields name: a `Decimal` for `quantity` and
  `limit_price` (or `None`), an `OrderAction` for `action` and an `OrderType` for `order_type`. A
  string, an int, a float or any other type raises `ValidationError`. This happens when the `Order`
  is built, so a handler for `ValidationError` must cover that line too. `place_order()` checks an
  order that was changed after it was built, before it uses the browser.
- Breaking: `place_order()` raises `ValidationError` for a market order that has a `limit_price`,
  zero included, before it uses the browser. It ignored the price and sent a plain market order. Use
  `OrderType.LIMIT`, or leave the price out.
- Breaking: `place_order()` selects the account whose whole number equals `account_number`, letter
  included, or raises `TicketMismatchError` before it sets anything else, also when the ticket's
  account list doesn't show the account after a page reload. It selected the first account whose
  text contained the number, so `12345678` could select `Z12345678`, and raised `BrowserError` for
  an account the list didn't show. Pass the number as `get_account_numbers()` returns it.
- Breaking: `place_order()` raises `TicketMismatchError`, for a dry order too, unless Fidelity's
  preview shows the order's account, symbol, action, quantity, order type, limit price and time in
  force. The message names each field that differs or can't be read. It only looked for the
  account, symbol and action anywhere on the page, where the ticket's own labels could supply them.
  The quantity unit and conditions aren't checked.
- Breaking: a failure in `place_order()` from the Place Order click on raises
  `OrderMayBePlacedError`. It isn't a `BrowserError` or a `TradingError`, which such a failure
  raised before, so a handler for those no longer catches it. Check the account's orders before
  placing the order again, and don't retry automatically. `order_details` holds the order with its
  account masked, and `confirmation_number` Fidelity's number if the page showed one.
- Breaking: `place_order()` types a limit price exactly as given, or raises `ValidationError` before
  the preview if Fidelity's ticket doesn't take its decimals. It rounded a price above $0.10 to two
  decimals, so `Decimal("10.555")` went in as 10.56.
- Breaking: `place_order()` raises `ValidationError` before the preview if Fidelity's ticket
  shortens the quantity or marks it invalid. It typed up to six decimals and didn't look at what the
  ticket kept, so an order could go in for fewer shares than asked.
- Breaking: `place_order()` raises `SymbolNotFoundError`, a `TradingError` with the `symbol`, when
  Fidelity doesn't know the symbol. It raised `BrowserError` after an element timeout.
- Breaking: `place_order()` raises `TicketMismatchError` when the ticket's quote can't be tied to
  the order's symbol, or the ticket doesn't accept a symbol that Fidelity quotes. It read whatever
  quote was showing, or raised `BrowserError` after a timeout.
- Breaking: `validate_quantity()` and `validate_price()` raise `ValidationError` for a string that
  isn't, as a whole, one number. They deleted every comma, and `validate_price()` every `$`, so they
  returned another number than the one written:

  | String | Returned before |
  |---|---|
  | `"1,5"` | 15 |
  | `"0,5"` | 5 |
  | `"12,34"` | 1234 |
  | `"1.000,5"` | 1.0005 |
  | `"0,500"` | 500 |
  | `"1_5"` | 15 |
  | `"1$5"`, as a price | 15 |

  A comma is accepted only between groups of three digits, before any decimal point, and the first
  group can't start with a zero: `"1,000"`, `"1,000.5"` and `"1,000,000"`. So `"1,500"` is still
  1500. A price may have one `$` in front, as in `"$1,000.50"`.
- Breaking: `account_suffix` in `Order.to_safe_dict()` is masked (`***5678`) instead of the bare
  last four characters.
- Breaking: `validate_non_empty_string()` takes `field_name` by keyword only; passing it by
  position raises `TypeError`.
- pyfidelity installs from PyPI: `pip install pyfidelity` or `uv add pyfidelity`. A project that
  took it from the private index removes that index and pyfidelity's `[tool.uv.sources]` entry
  from its `pyproject.toml`.
- pyfidelity needs `playwright` 1.51.0 or later. It allowed 1.40.0, but no version before 1.51.0
  works: 1.47 and earlier don't install on Python 3.13, and 1.48 to 1.50 fail every browser launch.
- The package names Linux, macOS and Windows as the systems it supports, instead of
  `OS Independent`.
- pyfidelity reads no environment variable. It no longer reads `CAMOUFOX_EXECUTABLE_PATH`: to
  launch a Camoufox build of your own, pass its path as `executable_path`. Camoufox itself may
  still honour the variable.
- After a `login()` that fails with anything but a 2FA request or an empty username or password
  (`ValidationError`), or a `load_session()` that fails after reading its file, the client has no
  browser and `is_authenticated` is false.
- A login that replaces an open browser presents the same device to Fidelity: that browser's
  lasting cookies and fingerprint, not the session file's. To log in as a new device, call
  `clear_session()` and `close()` first.
- The warning that a login without a `session_file_path` presents a new device is logged only when
  it does.
- After `close()`, `is_authenticated` is false and `username` is `None`, even when closing the
  browser fails. Before, the client still said it was logged in.
- When the save after a login fails, `close()` tries it once more.
- The warning for a session that couldn't be saved, after a login or in `close()`, names
  `SessionStateError` instead of the original error's class.
- If the home folder can't be found, creating the client still works, but `load_session()`,
  `save_session()` and `clear_session()` raise `SessionStateError`.
- `confirm_2fa()` and `submit_2fa()` on a client that is already logged in return without touching
  the page.
- `get_accounts()`, `get_simple_accounts()` and `get_account_numbers()` no longer take longer for
  each account you hold, and a change to the transfer page's account dropdown or balance cells no
  longer breaks them.
  - A balance Fidelity reports without an amount (`null`, or no balance field for that account)
    is `None`, as one the page showed as "--" was.
  - `allow_unreadable_balances=True` covers a balance Fidelity reports as something other than an
    amount, including an account whose balance details are not an object when another account in
    the response has a balance field.
  - A failed request raises with or without `allow_unreadable_balances`: `AccountError` with
    `status_code` for an HTTP error, and `BrowserTimeoutError` when it times out, where a balance
    cell that never appeared raised `BrowserError`.
- `get_accounts()` and `get_simple_accounts()` raise `AccountPageChangedError`, an `AccountError`,
  with `balance_fields_missing`, with or without `allow_unreadable_balances`, when no account in
  Fidelity's response has a balance field. An account whose balance details are not an object has
  no balance field.
- The `AccountError` for a positions row that is cut off names its line in the download.
- `Position.downloaded_at` is the time the download was received, the same for every position in
  it.
- `place_order()` always chooses Day as the time in force, so every order is a Day order. It left
  whatever the ticket showed.
- Every error from `place_order()` other than `OrderMayBePlacedError` means that nothing was
  placed.
- A `place_order()` call cancelled from the Place Order click on still raises
  `asyncio.CancelledError`, and now logs a WARNING that the order may have been placed.
- A market order for a stock under $1.00 is still refused, now with `ValidationError`, and the
  message says to use a limit order.
- A symbol Fidelity knows but shows no price for still raises `TradingError`, now with a message
  that says so.
- `place_order()` types the quantity and the limit price key by key, because the ticket limits the
  quantity's decimals only as they are typed. Each character adds about 0.15 s.
- `validate_price()`, and so a limit order's `limit_price`, accept a price up to 10,000,000. They
  refused any price above 100,000, so a stock priced above that took no limit order.
- `validate_quantity()` and `validate_price()` no longer limit decimals; they raised
  `ValidationError` for more than six in a quantity and four in a price. The ticket decides, and its
  limit can differ by symbol.
- Trailing zeros no longer count as decimals, so `place_order()`, `validate_quantity()` and
  `validate_price()` accept `Decimal("1.5000000")` as 1.5. They raised `ValidationError` for it.
- `Order.to_safe_dict()` works for every order that can be built. It shows a `limit_price` of zero
  as `"0"`, not `None`, and an `account_number` that isn't a string as `None`.
- A chained Playwright error, in `__cause__` and in the log, no longer carries its call log. That
  quotes the page: account numbers, names, balances and what was typed. It keeps its class and
  traceback, the operation with its time limit (`Page.click: Timeout 30000ms exceeded.`), a network
  code such as `NS_ERROR_UNKNOWN_HOST`, and that the page or browser was closed. pyfidelity's own
  error still names the selector and the address.
- Other chained errors from outside pyfidelity lose their text and attributes too. A decode error
  keeps its reason and position, without its input. An `OSError` keeps all of its text, and so does
  any error while the browser starts.
- The API reference's docstrings say what a caller acts on: history, request mechanics and repeated
  facts are gone, and docstrings that described behaviour pyfidelity doesn't have are corrected. The
  rules they follow are in `docs/development/api_convention.md`.
- A 2FA request (`TwoFactorRequiredError` and its subclasses) or a `ValidationError` that a call
  raises is logged at DEBUG without a traceback, instead of at ERROR with one. Your code handles
  both, so an alert on ERROR records no longer fires on every login that asks for 2FA.
- pyfidelity requires camoufox below 0.5.10. camoufox 0.5.11 is a shim over its renamed
  successor, camoucat, which pyfidelity doesn't support yet.

### Removed

- Breaking: the `dev` extra is gone. Install `pyfidelity`, not `pyfidelity[dev]`.
- Breaking: the `pyfidelity.config` module is gone, and importing it raises `ModuleNotFoundError`.
  What it held, and what to use now:
  - `config.timeouts.page_load`: the client's `page_load_timeout_ms`.
  - `config.timeouts.element_wait`: the client's `element_timeout_ms`.
  - `config.timeouts.account_load` and `config.timeouts.trade_execution`: nothing; these waits
    stay at 30 and 45 seconds.
  - `config.timeouts.login`: nothing; no wait used it.
  - `config.browser.headless`: the client's `headless`.
  - `config.browser.timeout` and `FIDELITY_TIMEOUT`, which never changed a timeout: nothing.
  - `FidelityConfig.from_env()` and `FIDELITY_HEADLESS`, which never changed how a client
    launched: read your own variable and pass `headless`.
  - `FidelityConfig.for_testing()` and `FidelityConfig.update()`: pass the client's options.
  - The URLs and selectors: nothing; they are internal.
- Breaking: the `AsyncFidelityClient` alias. Use `FidelityAsyncClient`.
- Breaking: `FidelityAsyncClient.open()`, which only built the client. Use
  `FidelityAsyncClient(...)` with `close()`, or `async with`.
- Breaking: `FidelityAsyncClient.logout()`: it never logged out on Fidelity's side. Call `close()`,
  which does what it did: closes the browser and forgets the login.
- Breaking: `pyfidelity.__author__`. The package's metadata names the author and the maintainer:
  `importlib.metadata.metadata("pyfidelity")`.
- Breaking: `SessionData`, from `pyfidelity` and `pyfidelity.models`. No public call takes or
  returns it; use `save_session()` and `load_session()`.
- Breaking: `get_logger`. Use `logging.getLogger("pyfidelity")`.
- Breaking: `validate_date_string`, `validate_email`, `validate_percentage`,
  `validate_phone_number`, `validate_positive_number` and `validate_range`, which pyfidelity never
  used. Nothing replaces them.
- Breaking: `validate_order_action` and `validate_order_type`. Use `OrderAction("buy")` and
  `OrderType("market")`, which raise `ValueError` for an unknown value. They take only the
  lower-case value, where the validators took any case and surrounding spaces.
- Breaking: `Account.account_type` and the `AccountType` enum: the type was guessed from words in
  the account's nickname and was often wrong. Passing `account_type` raises `TypeError`.
- Breaking: `Position.margin`: it was never checked against a margin account. Passing `margin`
  raises `TypeError`.
- Breaking: `Order.push_penny` and `Order.extended_hours`, which didn't work; passing either raises
  `TypeError`. For a stock under $1.00, place a limit order with your own `limit_price`.
- Breaking: `Order.executed` and `Order.executed_at`. Passing either to `Order` raises `TypeError`.
- Breaking: the `executed`, `push_penny` and `extended_hours` keys of `Order.to_safe_dict()`.
- Breaking: `NetworkError` and `ConfigurationError`, which nothing raised. A failed connection is a
  `BrowserError`, a bad option a `ValidationError`, and a missing session path a
  `SessionStateError`.
- Breaking: `AuthenticationError.requires_2fa` and `twofa_type`. Catch `TwoFactorRequiredError` or
  its subclass for the kind.
- Breaking: `original_exception` and `get_exception_chain()`. Read `__cause__`.
- Breaking: `add_context()` and `decorator_wrapped`, which were internal. Nothing replaces them.

### Fixed

- One `login()` call works after an expired session, a failed or abandoned 2FA, on a live session
  and after the browser crashed. The first call raised "A browser is already opened for this
  client" and only a second one worked.
- An error in closing the browser after a failed `login()` or `load_session()` no longer replaces
  the error that ended it.
- `login()` recognises a wrong password or a rate limit that Fidelity shows late, or writes with the
  other form of apostrophe. Either was reported as a 2FA request or a browser timeout.
- The page of a notification that timed out no longer passes as one that offers to send a
  notification.
- `login()` recognises the page that asks for an authenticator app's code (TOTP) and raises
  `TOTPCodeRequiredError`, and `submit_2fa()` types the code into that page's input. Detection and
  code entry looked for different inputs, so one of them always failed. This is tested offline
  only, not against Fidelity's live page.
- `submit_2fa()` lets Fidelity's redirect after a right code finish. It opened the summary page
  after a fixed pause, which could cut the redirect off.
- `validate_session()` and `login()` tell Fidelity's login page by the URL's path (`/login` or
  `/signin`), as the account and price reads do.
  - `validate_session()` returns `False` on a `/signin` page, and no longer when the page's URL
    names "login" only in its query.
  - `login()` takes a `/signin` page whose URL names the portfolio summary for a login page, and the
    portfolio summary with "login" in its query for the summary.
- The documented session examples work on a first run, when there is no session file yet. All of
  them restore the saved session before they log in.
- A `load_session()` that fails because the browser doesn't start or the page doesn't load no
  longer leaves `is_authenticated` true.
- A cookie in the session file whose expiry isn't a number no longer keeps a login from using the
  saved device.
- `close()`, and leaving `async with`, no longer write back the session file that `clear_session()`
  deleted. The client stays logged in after `clear_session()`; a later `save_session()`, or a login
  that saves, writes the file again.
- `place_order()` chooses Buy, Sell, Market and Limit by their whole text. It could choose Sell
  Short, Buy to Cover or Stop Limit where the ticket listed them first.
- `place_order()` reads the account, symbol, action, quantity, order type and limit price back from
  the ticket before the preview, and raises `TicketMismatchError` if one isn't what was asked or
  can't be read.
- `place_order()` raises `OrderRejectedError` with `reason` `OrderRejection.POSITION_NOT_OWNED` when
  you sell a stock the account doesn't hold, instead of "Order preview failed - no place order
  button found" after a 10-second wait. An order-preview error pyfidelity doesn't recognise raises
  `OrderRejectedError` with Fidelity's message ("Order error: …") in `fidelity_message`.
- `place_order()` raises `OrderRejectedError` for a foreign settlement fee notice that appears after
  the Place order button. It looked for the notice once, before the button, and could place the
  order with the fee.
- `place_order()` raises `BrowserTimeoutError` after `element_timeout_ms` (10 seconds by default)
  when the ticket never shows a quote for the symbol, instead of after 30 seconds.
- The `TradingError` that `place_order()` or `get_current_price()` raises on an unexpected error
  holds what you passed: the order in `context["order"]`, which carries the account number masked,
  or the symbol in `context["symbol"]`, which `get_current_price()`'s message shows.
- pyfidelity's exception messages, and its warning and error log records with the context they
  carry, show an account number masked (`***5678`), a page URL without its query and the session
  file by its name, instead of the whole value.
- When pyfidelity fails to open a page, the `BrowserError`'s text shows the URL without its query
  as "(Target URL: …)", and its `context["target_url"]` and error log record hold that URL.
  Before, the text showed the whole URL as "(Selector: …)" and `context["selector"]` held it.
- `get_positions()` and `get_accounts()` no longer log the query of the positions page's address at
  DEBUG.
- A NaN quantity or price raises `ValidationError` instead of `decimal.InvalidOperation`.
- `get_positions()` and `get_accounts()` running at the same time in two clients no longer return
  each other's accounts or fail. One could return the other client's positions or raise
  `AccountError`.
- `clear_session()` also deletes the temporary copy of the session (`.<file name>.tmp.<random>`)
  that a save cut off by a crash can leave beside the file. It holds a live login.

### Security

- In 4.0.0-rc.1, when `login()` failed on an unexpected error and you passed `save_device` as its
  third positional argument, the `AuthenticationError`'s `context` and its error log record held
  your password under `"username"`. 4.0.0 no longer does, and takes `save_device` by keyword only.

[Unreleased]: https://github.com/Jartan-LLC/pyfidelity/compare/v4.0.0...HEAD
[4.0.0]: https://github.com/Jartan-LLC/pyfidelity/releases/tag/v4.0.0
