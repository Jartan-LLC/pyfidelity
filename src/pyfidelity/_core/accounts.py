"""Account management module for Fidelity API.

Handles account listing, details, holdings, and balance information.
"""

import asyncio
import csv
import json
import re
import tempfile
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple, cast

from pyfidelity._core import _page_fetch
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._pages import accounts as accounts_page
from pyfidelity._pages import session
from pyfidelity._redaction import url_without_query
from pyfidelity._utils._json_values import at_least_two_places, object_or_empty
from pyfidelity._utils.exception_handlers import account_operation
from pyfidelity._utils.logging import get_logger
from pyfidelity.exceptions import AccountError, AccountPageChangedError, BrowserTimeoutError
from pyfidelity.models.account import Account
from pyfidelity.models.position import Position, PositionType

logger = get_logger(__name__)

# Money market funds that are cash wherever they are held. A core position is cash whether or
# not it is listed: the positions CSV marks it.
CASH_SYMBOLS = ("FCASH", "SPAXX", "FDRXX", "FDVXX")

_CORE_MARKER = "**"

# The feature flags the transfer page sends with its own request for the accounts
# money can move from.
_ELIGIBILITY_FROM_BODY = {
    "isAccountV2Enabled": True,
    "isSE401KEnabled": True,
    "isPOAEnabled": True,
    "isBankWireOutModeEnabled": False,
    "isBankWireOutModeNewEligibleAccountsAPIEnabled": True,
    "isEFTOutModeEnabled": False,
    "isRMDHandoffOutModeEnabled": False,
}

_ACCOUNT_REQUEST_TIMEOUT_MS = 30000

# The positions CSV's columns, as Fidelity names them; the header may differ in case.
POSITION_CSV_COLUMNS = (
    "Account Number",
    "Account Name",
    "Symbol",
    "Description",
    "Quantity",
    "Last Price",
    "Last Price Change",
    "Current Value",
    "Today's Gain/Loss Dollar",
    "Today's Gain/Loss Percent",
    "Total Gain/Loss Dollar",
    "Total Gain/Loss Percent",
    "Percent Of Account",
    "Cost Basis Total",
    "Average Cost Basis",
    "Type",
)

# Text in the Account Number cell of the positions CSV's disclaimer rows.
POSITION_CSV_DISCLAIMERS = (
    "The data",
    "Brokerage services",
    "Date downloaded",
    "Fidelity Crypto",
)

_DIGITS = r"(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)"
# A comma anywhere but between groups of three, or the other column's unit, leaves a cell
# unread: "1,5" isn't 15, and "5%" isn't an amount.
_AMOUNT = re.compile(rf"(?:[+-]\$?|\$[+-]?)?{_DIGITS}|\(\$?{_DIGITS}\)")
_PERCENT = re.compile(rf"[+-]?{_DIGITS}%?|\({_DIGITS}%?\)")
_NOT_DIGITS = str.maketrans("", "", "+-$%(),")

# Position field -> the column that fills it, and the form its cells have.
_NUMBER_CELLS = {
    "quantity": ("Quantity", _AMOUNT),
    "last_price": ("Last Price", _AMOUNT),
    "last_price_change": ("Last Price Change", _AMOUNT),
    "current_value": ("Current Value", _AMOUNT),
    "todays_gain_loss": ("Today's Gain/Loss Dollar", _AMOUNT),
    "todays_gain_loss_percent": ("Today's Gain/Loss Percent", _PERCENT),
    "total_gain_loss": ("Total Gain/Loss Dollar", _AMOUNT),
    "total_gain_loss_percent": ("Total Gain/Loss Percent", _PERCENT),
    "percent_of_account": ("Percent Of Account", _PERCENT),
    "total_cost_basis": ("Cost Basis Total", _AMOUNT),
    "average_cost_basis": ("Average Cost Basis", _AMOUNT),
}

_PARSE_POSITIONS = "parse_positions_csv"

_GET_ACCOUNT_NUMBERS = "get_account_numbers"
_GET_SIMPLE_ACCOUNTS = "get_simple_accounts"

# Account balance field -> its key in the response's balanceDetail.
_BALANCE_KEYS = (
    ("total_value", "totalAcctVal"),
    ("cash_available_to_withdraw", "totalAcctCashToWithdraw"),
)


class _Balances(NamedTuple):
    """An account's balances, by the Account field each fills."""

    total_value: Decimal | None
    cash_available_to_withdraw: Decimal | None


class _UnreadableDetail(NamedTuple):
    """A balanceDetail that is there but not an object: both balances are unreadable."""

    value: object


class _TransferAccount(NamedTuple):
    """An account as the transfer page's account request lists it."""

    number: str
    name: str
    # {} when the response's balanceDetail is absent or null.
    balance_detail: dict[str, object] | _UnreadableDetail


class _TransferListing(NamedTuple):
    """The accounts in the transfer page's account response, and where it came from."""

    accounts: list[_TransferAccount]
    url: str
    status: int


def _parse_transfer_accounts(
    data: object, *, url: str, status: int, operation: str
) -> _TransferListing:
    """List the accounts in the transfer page's parsed account response.

    Args:
        data: The parsed response.
        url: The URL the response came from, for the error.
        status: The response's HTTP status, for the error.
        operation: Name of the calling operation, for logs and errors.

    Returns:
        Every entry with an account number, in response order, with `url` and
        `status`.

    Raises:
        AccountPageChangedError: If the response has no list of accounts, or no
            entry in it has an account number.
        AccountError: If the list is empty.
    """
    details = object_or_empty(data).get("brokerageAcctDetails")
    if not isinstance(details, list):
        raise AccountPageChangedError(
            "Fidelity's account response has no account list",
            operation=operation,
            context={"url": url, "status_code": status},
        )
    entries = [object_or_empty(entry) for entry in cast("list[object]", details)]
    if not entries:
        raise AccountError(
            "Fidelity's account response lists no account",
            operation=operation,
            context={"url": url, "status_code": status},
        )

    listed: list[_TransferAccount] = []
    for entry in entries:
        number = entry.get("acctNum")
        if not isinstance(number, str) or not number:
            continue
        name = entry.get("acctName")
        detail = entry.get("balanceDetail")
        balance_fields = object_or_empty(detail)
        balance_detail = (
            balance_fields
            if detail is None or isinstance(detail, dict)
            else _UnreadableDetail(detail)
        )
        listed.append(
            _TransferAccount(number, name.strip() if isinstance(name, str) else "", balance_detail)
        )

    if not listed:
        raise AccountPageChangedError(
            f"Fidelity's account list has no account number in its {len(entries)} entries",
            operation=operation,
            context={"url": url, "status_code": status, "entry_count": len(entries)},
        )

    # A skipped entry shortens the list callers sum balances over; say so.
    if len(listed) < len(entries):
        logger.warning(
            "%s: Skipped %s of %s account entries that have no account number",
            operation,
            len(entries) - len(listed),
            len(entries),
        )
    logger.debug("%s: Listed %s accounts from %s entries", operation, len(listed), len(entries))
    return _TransferListing(listed, url, status)


def _require_balance_fields(listing: _TransferListing, *, operation: str) -> None:
    """Raise unless some account in the response has a balance field.

    One account without balance fields reads as "--"; every account without
    them means Fidelity renamed or moved the fields, which must not read as a
    list of accounts that show no amount.

    Raises:
        AccountPageChangedError: If no account's balanceDetail holds either
            balance key, even with a null value.
    """
    if any(
        isinstance(account.balance_detail, dict) and key in account.balance_detail
        for account in listing.accounts
        for _, key in _BALANCE_KEYS
    ):
        return
    raise AccountPageChangedError(
        f"None of the {len(listing.accounts)} accounts in Fidelity's response has a balance field",
        operation=operation,
        context={
            "url": listing.url,
            "status_code": listing.status,
            "account_count": len(listing.accounts),
            "balance_fields_missing": True,
        },
    )


def _unreadable_balance(
    account: _TransferAccount, field: str, value: object, *, operation: str
) -> AccountPageChangedError:
    """The error for a balance Fidelity reports as something other than an amount."""
    # Only the type: the value could be the balance itself, as text.
    value_type = type(value).__name__
    return AccountPageChangedError(
        f"Could not read {field} from Fidelity's balance response: "
        f"found a value of type {value_type}",
        operation=operation,
        context={"account_number": account.number, "field": field, "value_type": value_type},
    )


def _read_balance_field(
    account: _TransferAccount, field: str, key: str, *, operation: str
) -> Decimal | AccountPageChangedError | None:
    """Read one balance of an account from Fidelity's response.

    Args:
        account: The account, as the response lists it.
        field: Name of the balance, for the error ("total_value" or
            "cash_available_to_withdraw").
        key: The balance's key in the account's balanceDetail.
        operation: Name of the calling operation, for logs and errors.

    Returns:
        The balance as a finite Decimal with at least two decimal places;
        None if Fidelity reports no amount for it (null, no such key, or no
        balanceDetail), since 0 would be indistinguishable from an empty
        account; or, if Fidelity reports
        something that is not a finite amount (a string, a boolean, an
        object or list, NaN or Infinity, or a balanceDetail that is not an
        object), the AccountPageChangedError for it.
    """
    if isinstance(account.balance_detail, _UnreadableDetail):
        return _unreadable_balance(
            account, field, account.balance_detail.value, operation=operation
        )
    value = account.balance_detail.get(key)
    if value is None:
        logger.warning(
            "%s: Fidelity reports no %s for an account; reporting it as None",
            operation,
            field,
        )
        return None
    # bool is an int: True must not read as $1.
    if isinstance(value, int) and not isinstance(value, bool):
        return at_least_two_places(Decimal(value))
    if isinstance(value, Decimal) and value.is_finite():
        return at_least_two_places(value)
    return _unreadable_balance(account, field, value, operation=operation)


def _balances_as_of(account: _TransferAccount) -> datetime | None:
    """The time Fidelity gives for an account's balances, or None if it gives no valid one."""
    if isinstance(account.balance_detail, _UnreadableDetail):
        return None
    seconds = account.balance_detail.get("asOfDateTime")
    # bool is an int, and NaN can't be compared with 0.
    if isinstance(seconds, bool) or not isinstance(seconds, (int, Decimal)):
        return None
    if isinstance(seconds, Decimal) and not seconds.is_finite():
        return None
    if seconds <= 0:
        return None
    try:
        return datetime.fromtimestamp(float(seconds), UTC)
    except (OverflowError, ValueError, OSError):  # past the last year, or what the platform takes
        return None


def _read_balances(
    account: _TransferAccount, *, allow_unreadable: bool, operation: str
) -> tuple[_Balances, dict[str, AccountError]]:
    """Read every balance of an account from Fidelity's response.

    Args:
        account: The account, as the response lists it.
        allow_unreadable: If True, an unreadable balance is None and its error
            is returned instead of raised.
        operation: Name of the calling operation, for logs and errors.

    Returns:
        The balances, and the error for each balance that could not be read,
        by field name.

    Raises:
        AccountPageChangedError: If a balance is unreadable and allow_unreadable
            is False, as _read_balance_field() returns it.
    """
    balances: dict[str, Decimal | None] = {}
    errors: dict[str, AccountError] = {}
    for field, key in _BALANCE_KEYS:
        balance = _read_balance_field(account, field, key, operation=operation)
        if isinstance(balance, AccountPageChangedError):
            if not allow_unreadable:
                raise balance
            # The message names the field and the value's type, never the account.
            logger.warning("%s: %s; reporting it as None", operation, balance.message)
            errors[field] = balance
            balance = None
        balances[field] = balance
    return _Balances(**balances), errors


class _CsrfTokenParser(HTMLParser):
    """Finds the content of the first <meta name="csrf-token">."""

    def __init__(self) -> None:
        super().__init__()
        self.content: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "meta" or self.content is not None:
            return
        values = dict(attrs)
        if values.get("name") == accounts_page.CSRF_META_NAME:
            self.content = values.get("content")


def _csrf_token_in(html: str) -> str | None:
    """Return the content of the first <meta name="csrf-token"> in `html`, or None.

    >>> _csrf_token_in('<head><meta content="t0k" name="csrf-token"></head>')
    't0k'
    >>> _csrf_token_in("<head></head>") is None
    True
    """
    parser = _CsrfTokenParser()
    parser.feed(html)
    parser.close()
    return parser.content


def _account_key(number: str) -> str:
    """The form in which account numbers from two sources compare equal."""
    return number.strip().upper()


def _is_managed(account_number: str) -> bool:
    return _account_key(account_number).startswith("Y")


def _number_in(cell: str, form: re.Pattern[str]) -> Decimal | None:
    """Return the number a trimmed cell holds, or None if it isn't in `form`.

    >>> _number_in("($1,234.50)", _AMOUNT)
    Decimal('-1234.50')
    >>> _number_in("+1,234.56%", _PERCENT)
    Decimal('1234.56')
    >>> _number_in("--", _AMOUNT) is None
    True
    """
    if not form.fullmatch(cell):
        return None
    # The sign goes in as text: negating a Decimal rounds a long one.
    sign = "-" if cell.startswith("(") or "-" in cell else ""
    return Decimal(sign + cell.translate(_NOT_DIGITS))


def _position_type(
    symbol: str, *, is_core: bool, quantity: Decimal | None, type_cell: str
) -> PositionType:
    if is_core or symbol in CASH_SYMBOLS:
        return PositionType.CASH
    if (quantity is not None and quantity < 0) or type_cell.strip().lower() == "short":
        return PositionType.SHORT
    return PositionType.LONG


def _position_from_row(row: dict[str, str], *, downloaded_at: datetime) -> Position:
    """Build a Position from a positions CSV row.

    Args:
        row: The row's cells, keyed by the names in POSITION_CSV_COLUMNS.
        downloaded_at: When the file was received.

    Returns:
        The position. A number cell that is blank or can't be read is None; only the second
        is in its unparsed_fields.
    """
    numbers: dict[str, Decimal | None] = {}
    unparsed_fields: dict[str, str] = {}
    for field, (column, form) in _NUMBER_CELLS.items():
        cell = row[column].strip()
        numbers[field] = _number_in(cell, form)
        if cell and numbers[field] is None:
            unparsed_fields[field] = cell

    marked_symbol = row["Symbol"].strip().upper()
    symbol = marked_symbol.removesuffix(_CORE_MARKER)
    return Position(
        account_number=_account_key(row["Account Number"]),
        account_name=row["Account Name"].strip(),
        symbol=symbol,
        position_type=_position_type(
            symbol,
            is_core=symbol != marked_symbol,
            quantity=numbers["quantity"],
            type_cell=row["Type"],
        ),
        description=row["Description"].strip() or None,
        downloaded_at=downloaded_at,
        unparsed_fields=unparsed_fields,
        **numbers,
    )


def _is_skipped_on_purpose(account_cell: str, symbol_cell: str | None) -> bool:
    """Whether a row is a disclaimer, a managed account's or a pending activity."""
    return (
        any(phrase in account_cell for phrase in POSITION_CSV_DISCLAIMERS)
        or _is_managed(account_cell)
        or (symbol_cell or "").strip() == "Pending activity"
    )


def _damaged_row(line: int, problem: str) -> AccountError:
    return AccountError(
        f"Line {line} of Fidelity's positions download {problem}",
        operation=_PARSE_POSITIONS,
        context={"line": line},
    )


class _PositionsDownload(NamedTuple):
    """The positions file's text, without a byte-order mark, and when it was received."""

    text: str
    received_at: datetime


def _read_as_owner_only(path: Path) -> str:
    # save_as() leaves the file readable by whoever the umask allows.
    path.chmod(0o600)
    return path.read_text(encoding="utf-8-sig")


class AsyncAccountModule:
    """Async account management module for Fidelity account operations.

    Handles account listing, position retrieval, balance information, and
    CSV data processing.

    Args:
        browser_manager: AsyncBrowserManager instance for browser operations.

    Attributes:
        browser: Browser manager for page interactions and data retrieval

    Example:
        accounts_module = AsyncAccountModule(browser_manager)
        accounts = await accounts_module.get_accounts()
        positions = await accounts_module.get_positions()
    """

    def __init__(self, browser_manager: AsyncBrowserManager):
        """Initialize the account management module.

        Args:
            browser_manager: AsyncBrowserManager instance for browser operations.
        """
        self.browser = browser_manager

    @account_operation("download_positions_csv")
    async def download_positions_csv(self) -> _PositionsDownload:
        """Download the positions CSV from Fidelity.

        Navigates to the positions page, triggers the CSV download and reads it from
        a private temporary directory, which is removed whether or not that succeeds.

        Returns:
            The file's text, which may be empty, and when it was received.

        Raises:
            SessionExpiredError: If Fidelity sends the browser to its login page
                before the file is saved.
            AccountError: If download fails, CSV is inaccessible, or file operations fail.
            BrowserError: If browser operations fail.
        """
        operation = "download_positions_csv"
        with _page_fetch.reports_expired_session(self.browser, operation=operation):
            # Navigate to summary page
            logger.debug("download_positions_csv: Navigating to summary page")
            await self.browser.goto(session.SUMMARY_URL)
            await self.browser.wait_for_loading()
            _page_fetch.check_signed_in(self.browser.url, operation=operation)

            # Navigate to positions page
            logger.debug("download_positions_csv: Navigating to positions page")
            await self.browser.goto(accounts_page.POSITIONS_URL)
            await self.browser.wait_for_loading()
            _page_fetch.check_signed_in(self.browser.url, operation=operation)
            logger.debug(
                "download_positions_csv: Current URL after navigation: %s",
                url_without_query(self.browser.url),
            )

            # Check which UI elements are present (wrapped in try/except for safety)
            try:
                has_available_actions = await self.browser.is_visible(
                    accounts_page.AVAILABLE_ACTIONS_BUTTON
                )
                has_kebab_download = await self.browser.is_visible(accounts_page.KEBAB_DOWNLOAD)
                has_kebab_trigger = await self.browser.is_visible(accounts_page.KEBAB_TRIGGER)
                logger.debug(
                    "download_positions_csv: UI detection - available_actions_button=%s, kebab_download=%s, kebab_trigger=%s",
                    has_available_actions,
                    has_kebab_download,
                    has_kebab_trigger,
                )
            except Exception as e:
                logger.debug(
                    "download_positions_csv: UI detection check failed (non-fatal): %s",
                    type(e).__name__,
                )

            await self.browser.wait_for_selector(accounts_page.AVAILABLE_ACTIONS_BUTTON)
            logger.debug("download_positions_csv: available_actions_button selector found")

            # Try normal click, fallback to force click on timeout
            try:
                await self.browser.click(accounts_page.AVAILABLE_ACTIONS_BUTTON)
                logger.debug(
                    "download_positions_csv: Normal click on available_actions_button succeeded"
                )
            except BrowserTimeoutError:
                logger.debug("download_positions_csv: Normal click timed out")
                # Force click bypasses actionability checks
                await self.browser.click(accounts_page.AVAILABLE_ACTIONS_BUTTON, force=True)
                logger.debug(
                    "download_positions_csv: Force click on available_actions_button succeeded"
                )

            # Check download_menuitem visibility after clicking actions button
            download_visible = await self.browser.is_visible(accounts_page.DOWNLOAD_MENUITEM)
            logger.debug(
                "download_positions_csv: download_menuitem visible after click = %s",
                download_visible,
            )

            async def download_callback():
                logger.debug(
                    "download_positions_csv: download_callback - waiting for download_menuitem selector"
                )
                await self.browser.wait_for_selector(accounts_page.DOWNLOAD_MENUITEM)
                logger.debug(
                    "download_positions_csv: download_callback - download_menuitem found, clicking"
                )
                await self.browser.click(accounts_page.DOWNLOAD_MENUITEM)
                logger.debug("download_positions_csv: download_callback - click completed")

            download = await self.browser.expect_download(download_callback)
            logger.debug(
                "download_positions_csv: Download received - suggested_filename=%s, url=%s",
                download.suggested_filename,
                url_without_query(download.url),
            )

        with tempfile.TemporaryDirectory(prefix="pyfidelity-") as private_directory:
            positions_csv = Path(private_directory) / "positions.csv"
            with _page_fetch.reports_expired_session(self.browser, operation=operation):
                await download.save_as(positions_csv)
            received_at = datetime.now(UTC)
            csv_content = await asyncio.to_thread(_read_as_owner_only, positions_csv)

        logger.debug(
            "download_positions_csv: CSV content - length=%s, lines=%s",
            len(csv_content),
            len(csv_content.splitlines()),
        )
        return _PositionsDownload(csv_content, received_at)

    def _parse_positions_csv(
        self, csv_content: str, *, downloaded_at: datetime
    ) -> dict[str, list[Position]]:
        """Parse the positions CSV into positions, grouped by account number.

        Args:
            csv_content: The file's text, without a byte-order mark.
            downloaded_at: When the file was received.

        Returns:
            The positions of each account that has one, in the file's order. {} if every
            row is one skipped on purpose: a disclaimer, a managed account's or a
            pending activity.

        Raises:
            AccountPageChangedError: If the header lacks a required column.
            AccountError: If the file is empty or has no header or no rows, or a
                position's row lacks a cell or has text beyond the last column.
        """
        if not csv_content.strip():
            raise AccountError("Fidelity's positions download is empty", operation=_PARSE_POSITIONS)

        csv_reader = csv.DictReader(csv_content.splitlines())
        column_names = self._map_position_columns(csv_reader.fieldnames)

        account_positions: dict[str, list[Position]] = {}
        position_count = 0
        skipped_count = 0
        unreadable_cells: Counter[str] = Counter()
        for csv_row in csv_reader:
            # DictReader gives None for a cell a short row lacks.
            cells: dict[str, str | None] = {
                column: csv_row[name] for column, name in column_names.items()
            }
            account_cell = (cells["Account Number"] or "").strip()
            if not account_cell:
                continue
            if _is_skipped_on_purpose(account_cell, cells["Symbol"]):
                skipped_count += 1
                continue

            row = {column: cell for column, cell in cells.items() if cell is not None}
            if len(row) < len(cells):
                raise _damaged_row(
                    csv_reader.line_num,
                    "lacks cells: the file was cut off, or isn't the positions file",
                )
            # DictReader puts the cells of a long row under None.
            if any(cell.strip() for cell in csv_row.get(None, [])):
                raise _damaged_row(
                    csv_reader.line_num,
                    "has text beyond its last column: its values may be in the wrong columns",
                )

            position = _position_from_row(row, downloaded_at=downloaded_at)
            account_positions.setdefault(position.account_number, []).append(position)
            position_count += 1
            unreadable_cells.update(position.unparsed_fields.keys())

        logger.debug(
            "_parse_positions_csv: positions=%s, rows skipped=%s, unreadable cells=%s",
            position_count,
            skipped_count,
            dict(unreadable_cells),
        )
        if not position_count and not skipped_count:
            raise AccountError(
                "Fidelity's positions download has a header but no rows",
                operation=_PARSE_POSITIONS,
            )
        return account_positions

    def _map_position_columns(self, fieldnames: Sequence[str] | None) -> dict[str, str]:
        """Map each of POSITION_CSV_COLUMNS to the header's name for it.

        Args:
            fieldnames: The positions CSV's header, as csv.DictReader reads it.

        Returns:
            Each column in POSITION_CSV_COLUMNS mapped to the header field that
            matches it, exactly or else ignoring case (Fidelity has changed the
            casing before).

        Raises:
            AccountPageChangedError: If the header lacks any column.
            AccountError: If the CSV has no header.
        """
        if not fieldnames:
            logger.debug("_parse_positions_csv: CSV has no fieldnames at all")
            raise AccountError("CSV has no fieldnames", operation=_PARSE_POSITIONS)

        actual_fields_lower = {f.lower(): f for f in fieldnames}
        column_names: dict[str, str] = {}
        missing_fields: list[str] = []
        for column in POSITION_CSV_COLUMNS:
            if column in fieldnames:
                column_names[column] = column
            elif column.lower() in actual_fields_lower:
                column_names[column] = actual_fields_lower[column.lower()]
                logger.debug("_parse_positions_csv: Column '%s' found in another casing", column)
            else:
                missing_fields.append(column)

        if missing_fields:
            logger.debug("_parse_positions_csv: Missing fields = %s", missing_fields)
            raise AccountPageChangedError(
                f"CSV missing required fields: {', '.join(missing_fields)}",
                operation=_PARSE_POSITIONS,
                context={"missing_fields": missing_fields},
            )
        return column_names

    @account_operation("get_positions")
    async def get_positions(self) -> dict[str, list[Position]]:
        """Get the positions of every account in Fidelity's positions download.

        Returns:
            Each account's positions, by account number, in the download's order. An
            account that isn't there is managed or has no holdings listed;
            get_accounts() tells the two apart. {} if the download holds only rows
            that are skipped on purpose, such as managed accounts and disclaimers.

        Raises:
            SessionExpiredError: If Fidelity sends the browser to its login page
                during the download.
            AccountPageChangedError: If the positions file lacks a column
                pyfidelity reads.
            AccountError: If the download fails, is empty or holds no rows, or a
                position's row is damaged.
            BrowserError: If browser operations fail during download;
                BrowserTimeoutError when one times out.
        """
        download = await self.download_positions_csv()
        return self._parse_positions_csv(download.text, downloaded_at=download.received_at)

    async def _fetch_transfer_accounts(self, operation: str) -> _TransferListing:
        """Fetch every account the transfer page lists, with its balances.

        Gets the transfer page's CSRF token (see _transfer_page_token()), then
        makes the page's own request for the accounts money can move from: one
        response lists them all.

        Args:
            operation: Name of the calling operation, for logs and errors.

        Returns:
            The accounts in response order, with the response's URL and status.

        Raises:
            SessionExpiredError: If Fidelity sends the page or the request to
                its login page.
            AccountPageChangedError: If the page's CSRF token is gone, as
                _transfer_page_token() tells it, or the response has no account
                list or no account number in it.
            AccountError: If the opened page has no CSRF token, Fidelity answers
                with an HTTP error or a body that is not JSON, or the account
                list is empty.
            BrowserError: If the request fails in the browser;
                BrowserTimeoutError when it times out.
        """
        token = await self._transfer_page_token(operation)
        response = await _page_fetch.fetch(
            self.browser,
            accounts_page.TRANSFER_ELIGIBILITY_FROM_URL,
            headers={"accept": "*/*", "content-type": "application/json", "csrf-token": token},
            body=json.dumps(_ELIGIBILITY_FROM_BODY),
            timeout_ms=_ACCOUNT_REQUEST_TIMEOUT_MS,
        )
        data = _page_fetch.read_json(response, error_class=AccountError, operation=operation)
        return _parse_transfer_accounts(
            data, url=response.url, status=response.status, operation=operation
        )

    async def _transfer_page_token(self, operation: str) -> str:
        """Get the CSRF token the transfer page's account request needs.

        From a page on Fidelity's origin, fetches the transfer page's HTML and
        reads the token from its <meta name="csrf-token">, without navigating:
        opening the page costs seconds, the fetch a fraction of one. It opens
        the page only when the browser is elsewhere, or the fetched HTML holds
        no token.

        Args:
            operation: Name of the calling operation, for logs and errors.

        Returns:
            The token.

        Raises:
            SessionExpiredError: If Fidelity sends the page, fetched or opened,
                to its login page.
            AccountPageChangedError: If neither the page fetched with a 2xx
                status nor the opened page has a CSRF token.
            AccountError: If the opened page has no CSRF token and there was no
                such fetch: opening a page does not tell its status, so it may
                be an outage page.
            BrowserError: If the fetch or the navigation fails.
        """
        fetched_without_token = False
        if _page_fetch.same_origin(self.browser.url, accounts_page.TRANSFER_URL):
            page = await _page_fetch.fetch(
                self.browser, accounts_page.TRANSFER_URL, headers={"accept": "text/html"}
            )
            _page_fetch.check_signed_in(page.url, operation=operation, status_code=page.status)
            token = _csrf_token_in(page.text)
            if token and page.ok:
                return token
            fetched_without_token = page.ok
            logger.debug(
                "%s: no CSRF token in the fetched transfer page (HTTP %s); opening it",
                operation,
                page.status,
            )

        await self.browser.goto(accounts_page.TRANSFER_URL)
        await self.browser.wait_for_loading()
        _page_fetch.check_signed_in(self.browser.url, operation=operation)
        token = await _page_fetch.meta_content(self.browser, accounts_page.CSRF_META)
        if token:
            return token
        message = "The transfer page has no CSRF token"
        context = {"url": self.browser.url, "csrf_token_missing": True}
        if fetched_without_token:
            raise AccountPageChangedError(message, operation=operation, context=context)
        raise AccountError(message, operation=operation, context=context)

    @account_operation(_GET_ACCOUNT_NUMBERS)
    async def get_account_numbers(self) -> list[str]:
        """Get the number of every account, without reading any balance.

        Returns:
            The number of every account Fidelity lists, in no guaranteed order.

        Raises:
            SessionExpiredError: If Fidelity sends the request to its login page.
            AccountPageChangedError: If the page or its account response no
                longer has the shape pyfidelity reads.
            AccountError: If the account list cannot be retrieved in another
                way, as on an HTTP error.
            BrowserError: If browser operations fail; BrowserTimeoutError when
                one times out.
        """
        listing = await self._fetch_transfer_accounts(_GET_ACCOUNT_NUMBERS)
        return [account.number for account in listing.accounts]

    @account_operation(_GET_SIMPLE_ACCOUNTS)
    async def get_simple_accounts(
        self, *, allow_unreadable_balances: bool = False
    ) -> list[Account]:
        """Get list of all accounts with basic information only.

        Retrieves account list with account numbers, names, total values, and
        cash available to withdraw, but without detailed position information. More
        efficient than get_accounts() when position data is not needed. One
        request to Fidelity returns every account and its balances.

        Args:
            allow_unreadable_balances: If True, a balance Fidelity reports as
                something other than an amount does not raise: it is None, and
                the account's balance_errors maps its field name to the
                AccountPageChangedError that would have been raised. It does not cover a
                failed request, or a response in which no account has a
                balance field, which raise either way. A balanceDetail that is
                not an object has no balance field, so the option covers it
                only when another account in the response has one.

        Returns:
            List of Account objects with basic account information and balances,
            in no guaranteed order. Their positions are None: they were not read.
            A balance is None when Fidelity reports no amount for it; the
            account is still listed and its balance_errors does not name the
            field.

        Raises:
            SessionExpiredError: If Fidelity sends the request to its login page.
            AccountPageChangedError: If the page or its account response no
                longer has the shape pyfidelity reads: among others, when no
                account has a balance field, or, unless
                allow_unreadable_balances is True, when any account's total
                value or cash available to withdraw is something other than a
                finite amount.
            AccountError: If account data cannot be retrieved in another way,
                as on an HTTP error.
            BrowserError: If browser operations fail; BrowserTimeoutError when
                one times out.
        """
        listing = await self._fetch_transfer_accounts(_GET_SIMPLE_ACCOUNTS)
        _require_balance_fields(listing, operation=_GET_SIMPLE_ACCOUNTS)

        accounts: list[Account] = []
        for listed_account in listing.accounts:
            balances, balance_errors = _read_balances(
                listed_account,
                allow_unreadable=allow_unreadable_balances,
                operation=_GET_SIMPLE_ACCOUNTS,
            )
            accounts.append(
                Account(
                    account_number=listed_account.number,
                    account_name=listed_account.name,
                    total_value=balances.total_value,
                    cash_available_to_withdraw=balances.cash_available_to_withdraw,
                    balances_as_of=_balances_as_of(listed_account),
                    balance_errors=balance_errors,
                )
            )

        return accounts

    @account_operation("get_accounts")
    async def get_accounts(self, *, allow_unreadable_balances: bool = False) -> list[Account]:
        """Get every account with its balances and positions.

        Args:
            allow_unreadable_balances: As get_simple_accounts() takes it.

        Returns:
            Every account, in no guaranteed order, with balances as
            get_simple_accounts() reports them. Its positions are None if it is
            managed, and [] if the positions download lists none for it.

        Raises:
            SessionExpiredError: If Fidelity sends the account request or the
                positions download to its login page, as get_simple_accounts()
                and get_positions() raise it.
            AccountPageChangedError: If a page or response no longer has the
                shape pyfidelity reads, as get_simple_accounts() and
                get_positions() raise it.
            AccountError: If account or position data cannot be retrieved in
                another way, as get_simple_accounts() and get_positions() raise it.
            BrowserError: If browser operations fail, as get_simple_accounts()
                and get_positions() raise it.
        """
        accounts = await self.get_simple_accounts(
            allow_unreadable_balances=allow_unreadable_balances
        )

        positions = await self.get_positions()

        for account in accounts:
            account.positions = (
                None
                if _is_managed(account.account_number)
                else positions.get(_account_key(account.account_number), [])
            )

        listed = {_account_key(account.account_number) for account in accounts}
        logger.debug(
            "get_accounts: positions left out, of accounts Fidelity's account list lacks=%s",
            sum(len(held) for number, held in positions.items() if number not in listed),
        )
        return accounts
