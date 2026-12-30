"""Reading the accounts, their balances and their positions."""

import asyncio
import csv
import itertools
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
from urllib.parse import urlsplit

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
    """List the accounts in the transfer page's parsed account response, in its order.

    An entry without an account number is left out with a warning, but a response where no entry
    has one raises, as Fidelity must have changed it. The other arguments are for the errors.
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
    """Raise unless some account in the response has a balance field, if only with a null value.

    One account without balance fields has balances of None; every account without
    them means Fidelity renamed or moved the fields, which must not read as a
    list of accounts that show no amount.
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
    """Read one balance of an account from Fidelity's response, or return the error for it.

    It is None if Fidelity reports no amount (null, no such key, or no balanceDetail), since 0
    would be indistinguishable from an empty account. A value that is there but isn't a finite
    amount gives the error, returned so that the caller decides whether to raise it.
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

    An unreadable balance raises its error. With `allow_unreadable` it is None instead, and
    the error is returned by the balance's field name.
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
    """Build a Position from a positions CSV row, keyed by the names in POSITION_CSV_COLUMNS.

    A number cell that is blank or can't be read is None; only the second is in the position's
    unparsed_fields.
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


# Characters of an amount, which no account type has.
_SHIFTED_TYPE = re.compile(r"[\d$%]")
# The two halves of a dollar amount an unquoted thousands comma split: "$1" then "234.56".
_THOUSANDS_HEAD = re.compile(r"[+-]?\$[+-]?[0-9]{1,3}")
_THOUSANDS_TAIL = re.compile(r"[0-9]{3}(?:\.|$)")


def _is_shifted(row: dict[str, str], cells_in_order: list[str], overflow: list[str]) -> bool:
    """Whether a row's values may sit one column right, as an unquoted comma in an amount puts them.

    Such a shift leaves text beyond the last column, an amount in the Type column, or a dollar
    amount split at its thousands comma. Any one can be missing, as when the cells it would show
    are blank, so each is checked. Blank cells beyond the last column are accepted, and so is a
    cell in the other column's unit, which is only unreadable.

    Args:
        row: The cells the parser reads, by column.
        cells_in_order: Every cell of the row, in the file's order.
        overflow: The cells beyond the header's last column.
    """
    if any(cell.strip() for cell in overflow) or _SHIFTED_TYPE.search(row["Type"]):
        return True
    stripped = [cell.strip() for cell in cells_in_order]
    return any(
        _THOUSANDS_HEAD.fullmatch(head) is not None and _THOUSANDS_TAIL.match(tail) is not None
        for head, tail in itertools.pairwise(stripped)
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
    """Reads the accounts of the login on one browser.

    Args:
        browser_manager: Browser that is logged in to Fidelity.

    Attributes:
        browser: The browser given to the constructor.

    Example:
        ::

            accounts_module = AsyncAccountModule(browser_manager)
            accounts = await accounts_module.get_accounts()
            positions = await accounts_module.get_positions()
    """

    def __init__(self, browser_manager: AsyncBrowserManager):
        """Take the browser the class docstring describes."""
        self.browser = browser_manager

    @account_operation("download_positions_csv")
    async def download_positions_csv(self) -> _PositionsDownload:
        """Download the positions CSV from Fidelity's positions page.

        The file is read from a private temporary directory, which is removed whether or not that
        succeeds.

        Returns:
            The file's text, which may be empty, and when it was received.

        Raises:
            SessionExpiredError: If Fidelity sends the browser to its login page
                before the file is saved.
            AccountError: If saving the file fails or takes too long, or it can't be read.
            BrowserTimeoutError: If a page, an element or the start of the download takes too
                long.
            BrowserError: If browser operations fail in another way.
        """
        operation = "download_positions_csv"
        with _page_fetch.reports_expired_session(self.browser, operation=operation):
            logger.debug("download_positions_csv: Navigating to summary page")
            await self.browser.goto(session.SUMMARY_URL)
            await self.browser.wait_for_loading()
            _page_fetch.check_signed_in(self.browser.url, operation=operation)

            logger.debug("download_positions_csv: Navigating to positions page")
            await self.browser.goto(accounts_page.POSITIONS_URL)
            await self.browser.wait_for_loading()
            _page_fetch.check_signed_in(self.browser.url, operation=operation)
            logger.debug(
                "download_positions_csv: Current URL after navigation: %s",
                url_without_query(self.browser.url),
            )

            # For the debug log only: a failure here must not stop the download.
            try:
                has_available_actions = await self.browser.is_visible(
                    accounts_page.AVAILABLE_ACTIONS_BUTTON
                )
                has_kebab_download = await self.browser.is_visible(accounts_page.KEBAB_DOWNLOAD)
                has_kebab_trigger = await self.browser.is_visible(accounts_page.KEBAB_TRIGGER)
                logger.debug(
                    "download_positions_csv: Visible: Available Actions=%s, kebab download=%s, "
                    "kebab trigger=%s",
                    has_available_actions,
                    has_kebab_download,
                    has_kebab_trigger,
                )
            except Exception as e:
                logger.debug(
                    "download_positions_csv: Visibility check failed, continuing: %s",
                    type(e).__name__,
                )

            await self.browser.wait_for_selector(accounts_page.AVAILABLE_ACTIONS_BUTTON)
            logger.debug("download_positions_csv: Available Actions button found")

            try:
                await self.browser.click(accounts_page.AVAILABLE_ACTIONS_BUTTON)
                logger.debug("download_positions_csv: Clicked Available Actions")
            except BrowserTimeoutError:
                logger.debug(
                    "download_positions_csv: Click on Available Actions timed out; forcing it"
                )
                # Force click bypasses actionability checks
                await self.browser.click(accounts_page.AVAILABLE_ACTIONS_BUTTON, force=True)
                logger.debug("download_positions_csv: Force-clicked Available Actions")

            download_visible = await self.browser.is_visible(accounts_page.DOWNLOAD_MENUITEM)
            logger.debug(
                "download_positions_csv: Download menu item visible: %s",
                download_visible,
            )

            async def download_callback():
                logger.debug("download_positions_csv: Waiting for the Download menu item")
                await self.browser.wait_for_selector(accounts_page.DOWNLOAD_MENUITEM)
                logger.debug("download_positions_csv: Clicking Download")
                await self.browser.click(accounts_page.DOWNLOAD_MENUITEM)
                logger.debug("download_positions_csv: Clicked Download")

            download = await self.browser.expect_download(download_callback)
            # The rest of the URL can hold the file itself, as a data: URL does.
            address = urlsplit(download.url)
            logger.debug(
                "download_positions_csv: Download received: suggested filename=%s, "
                "url scheme=%s, host=%s",
                download.suggested_filename,
                address.scheme,
                address.hostname,
            )

        with tempfile.TemporaryDirectory(prefix="pyfidelity-") as private_directory:
            positions_csv = Path(private_directory) / "positions.csv"
            with _page_fetch.reports_expired_session(self.browser, operation=operation):
                await download.save_as(positions_csv)
                # Playwright keeps its own copy until the browser closes.
                await download.delete()
            received_at = datetime.now(UTC)
            csv_content = await asyncio.to_thread(_read_as_owner_only, positions_csv)

        logger.debug(
            "download_positions_csv: Read %s characters in %s lines",
            len(csv_content),
            len(csv_content.splitlines()),
        )
        return _PositionsDownload(csv_content, received_at)

    def _parse_positions_csv(
        self, csv_content: str, *, downloaded_at: datetime
    ) -> dict[str, list[Position]]:
        """Parse the positions CSV into positions, grouped by account number, in the file's order.

        A file whose rows are all skipped on purpose gives {}. One that is empty or has a header
        but no rows raises, as a failed download looks the same. So does a position's row that lacks
        a cell or whose values may have moved a column (_is_shifted).
        """
        if not csv_content.strip():
            raise AccountError("Fidelity's positions download is empty", operation=_PARSE_POSITIONS)

        csv_reader = csv.DictReader(csv_content.splitlines())
        column_names = self._map_position_columns(csv_reader.fieldnames)
        fieldnames = csv_reader.fieldnames or []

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
            # DictReader puts the cells of a long row under None, a list its row type doesn't
            # express, and gives None for an extra column a short row lacks.
            overflow = cast(list[str], csv_row.get(None, []))
            named = (csv_row[name] for name in fieldnames)
            if _is_shifted(row, [cell for cell in named if cell is not None] + overflow, overflow):
                raise _damaged_row(
                    csv_reader.line_num,
                    "looks shifted: its values may have moved a column",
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
        """Map each of POSITION_CSV_COLUMNS to the header's name for it, or raise if one is missing.

        A name matches exactly, or else ignoring case: the header's casing may differ.
        """
        if not fieldnames:
            logger.debug("_parse_positions_csv: No header row")
            raise AccountError(
                "Fidelity's positions download has no header row", operation=_PARSE_POSITIONS
            )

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
            logger.debug("_parse_positions_csv: Missing columns: %s", missing_fields)
            raise AccountPageChangedError(
                f"Fidelity's positions download lacks the columns: {', '.join(missing_fields)}",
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
            get_accounts() tells the two apart for accounts in Fidelity's
            transfer-source list. {} if the download holds only rows that are
            skipped on purpose: managed accounts, pending activity and disclaimers.

        Raises:
            SessionExpiredError: If Fidelity sends the browser to its login page
                during the download.
            AccountPageChangedError: If the positions file lacks a column
                pyfidelity reads.
            AccountError: If the download fails, is empty or holds no rows, or a
                position's row lacks a cell or its values may have moved a column.
            BrowserTimeoutError: If a page, an element or the start of the download takes too
                long.
            BrowserError: If browser operations fail in another way.
        """
        download = await self.download_positions_csv()
        return self._parse_positions_csv(download.text, downloaded_at=download.received_at)

    async def _fetch_transfer_accounts(self, operation: str) -> _TransferListing:
        """Fetch the accounts the transfer page lists as transfer sources, with their balances.

        It makes the page's own request for the accounts money can move from; an account Fidelity
        leaves out of that list is absent here too.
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

        From a page on Fidelity's origin, fetches the transfer page's HTML without navigating:
        opening the page costs seconds, the fetch a fraction of one. It opens the page only when
        the browser is elsewhere, or the fetched HTML holds no token.

        A missing token means that the page changed only if a fetch with a 2xx status lacked it
        too. Opening a page doesn't tell its status, so an opened page alone may be an outage page,
        which is an AccountError.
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
        """Get the numbers of the accounts in Fidelity's transfer-source list, reading no balance.

        Returns:
            The number of each account Fidelity lists as one money can move from,
            in no guaranteed order. An account Fidelity leaves out of that list
            isn't included.

        Raises:
            SessionExpiredError: If Fidelity sends the request to its login page.
            AccountPageChangedError: If the page or its account response doesn't
                have the shape pyfidelity reads.
            AccountError: If the account list cannot be retrieved in another
                way, as on an HTTP error.
            BrowserTimeoutError: If a browser operation times out.
            BrowserError: If browser operations fail in another way.
        """
        listing = await self._fetch_transfer_accounts(_GET_ACCOUNT_NUMBERS)
        return [account.number for account in listing.accounts]

    @account_operation(_GET_SIMPLE_ACCOUNTS)
    async def get_simple_accounts(
        self, *, allow_unreadable_balances: bool = False
    ) -> list[Account]:
        """Get the accounts in Fidelity's transfer-source list with their balances.

        Faster than get_accounts(), which also downloads the positions: one request to
        Fidelity returns the accounts money can move from and their balances. An
        account Fidelity leaves out of that list isn't returned; get_accounts() adds
        any with holdings from the positions download.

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
            Each account Fidelity lists as one money can move from, in no guaranteed
            order. Their positions are None: they were not read. A balance is None
            when Fidelity reports no amount for it; the account is still listed and
            its balance_errors does not name the field.

        Raises:
            SessionExpiredError: If Fidelity sends the request to its login page.
            AccountPageChangedError: If the page or its account response doesn't
                have the shape pyfidelity reads: among others, when no
                account has a balance field, or, unless
                allow_unreadable_balances is True, when any account's total
                value or cash available to withdraw is something other than a
                finite amount.
            AccountError: If account data cannot be retrieved in another way,
                as on an HTTP error.
            BrowserTimeoutError: If a browser operation times out.
            BrowserError: If browser operations fail in another way.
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
        """Get the accounts from the transfer-source list and the positions download.

        An account that appears only in the positions download is built from its rows
        there, with None balances and a warning that logs only the counts.

        Args:
            allow_unreadable_balances: As get_simple_accounts() takes it.

        Returns:
            Each account from get_simple_accounts() and any other account with a
            position in get_positions(), in no guaranteed order. Balances come from
            get_simple_accounts() and are None for an account only in the positions
            download. An account's positions are None if it is managed, and [] if the
            positions download lists none for it.

        Raises:
            SessionExpiredError: If Fidelity sends the account request or the
                positions download to its login page.
            AccountPageChangedError: If a page, response or file doesn't have the
                shape pyfidelity reads, as get_simple_accounts() and
                get_positions() raise it.
            AccountError: If account or position data cannot be retrieved in
                another way, as get_simple_accounts() and get_positions() raise it.
            BrowserTimeoutError: If a browser operation times out.
            BrowserError: If browser operations fail in another way.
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
        csv_only_accounts = 0
        csv_only_positions = 0
        for number, held in positions.items():
            if number not in listed:
                accounts.append(
                    Account(
                        account_number=number,
                        account_name=next((p.account_name for p in held if p.account_name), ""),
                        total_value=None,
                        cash_available_to_withdraw=None,
                        positions=held,
                    )
                )
                csv_only_accounts += 1
                csv_only_positions += len(held)

        if csv_only_accounts:
            logger.warning(
                "get_accounts: Accounts in the positions download absent from Fidelity's "
                "account list, added without balances: %s (positions: %s)",
                csv_only_accounts,
                csv_only_positions,
            )
        return accounts
