"""Account management module for Fidelity API.

Handles account listing, details, holdings, and balance information.
"""

import asyncio
import csv
import json
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple, cast

from pyfidelity._pages import accounts as accounts_page
from pyfidelity._pages import session
from pyfidelity.core import _page_fetch
from pyfidelity.core.browser import AsyncBrowserManager
from pyfidelity.exceptions import AccountError, AccountPageChangedError, BrowserTimeoutError
from pyfidelity.models.account import Account
from pyfidelity.models.position import Position, PositionType
from pyfidelity.utils._json_values import at_least_two_places, object_or_empty
from pyfidelity.utils.exception_handlers import account_operation
from pyfidelity.utils.logging import get_logger

logger = get_logger(__name__)

# Money market and cash core positions. Base symbols: the positions CSV marks a
# core position with a trailing "**" (FCASH**, SPAXX**), which is stripped before
# comparing.
CASH_SYMBOLS = ("FCASH", "SPAXX", "FDRXX", "FDVXX")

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
# Nothing reads "Type", but a file without it isn't the positions file this parser knows.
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


_GET_ACCOUNT_NUMBERS = "get_account_numbers"
_GET_SIMPLE_ACCOUNTS = "get_simple_accounts"

# Account balance field -> its key in the response's balanceDetail.
_BALANCE_KEYS = (
    ("total_value", "totalAcctVal"),
    ("available_cash", "totalAcctCashToWithdraw"),
)


class _Balances(NamedTuple):
    """An account's balances, by the Account field each fills."""

    total_value: Decimal | None
    available_cash: Decimal | None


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
            "available_cash").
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


class AsyncAccountModule:
    """Async account management module for Fidelity account operations.

    Handles account listing, position retrieval, balance information, and
    CSV data processing. Provides comprehensive account data management
    including parsing of position data and account metadata.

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

    def _parse_currency_value(self, value: str) -> Decimal | None:  # TODO refactor
        """Convert a currency string to Decimal, or None if it cannot be read.

        Removes currency symbols, commas, and handles negative values
        in parentheses format. Converts to Decimal for precise calculations.

        Args:
            value: Raw currency string (e.g., "$1,234.56", "($500.00)").

        Returns:
            Decimal representation of the currency value, or None if the text
            is empty or does not parse (e.g. "--", "n/a"). Text such as "NaN"
            parses to a non-finite Decimal.
        """
        if not value:
            return None

        # Remove currency symbols, commas, and whitespace
        clean_value = value.replace("$", "").replace(",", "").replace(" ", "").strip()

        # Handle negative values in parentheses
        if clean_value.startswith("(") and clean_value.endswith(")"):
            clean_value = "-" + clean_value[1:-1]

        try:
            return Decimal(clean_value)
        except InvalidOperation:
            return None

    def _clean_currency_value(self, value: str) -> Decimal:
        """Convert a currency string to Decimal, reading unreadable text as 0.

        Positions CSV parsing relies on this 0 for fields that do not parse.
        Do not use it for balances, where 0 reads as a real amount.

        Args:
            value: Raw currency string (e.g., "$1,234.56", "($500.00)").

        Returns:
            Decimal representation of the currency value, or Decimal("0") if invalid.
        """
        parsed = self._parse_currency_value(value)
        return Decimal(0) if parsed is None else parsed

    def _clean_percent_value(self, value: str) -> Decimal:  # TODO refactor
        """Clean and convert percentage string to Decimal.

        Removes percentage symbols and converts to Decimal for calculations.

        Args:
            value: Raw percentage string (e.g., "5.25%", "-2.1%").

        Returns:
            Decimal representation of the percentage value, or Decimal("0") if invalid.
        """
        if not value:
            return Decimal(0)

        # Remove percentage symbols
        clean_value = value.replace("%", "").strip()

        try:
            return Decimal(clean_value)
        except Exception:
            return Decimal(0)

    @account_operation("download_positions_csv")
    async def download_positions_csv(self) -> str:
        """Download positions CSV data from Fidelity and return content.

        Navigates to positions page, triggers CSV download, saves to temporary
        file, reads content, and cleans up the file.

        Returns:
            CSV content as string containing all position data.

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
                "download_positions_csv: Current URL after navigation: %s", self.browser.url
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
                logger.debug("download_positions_csv: UI detection check failed (non-fatal): %s", e)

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
                download.url,
            )

            # Save to temp file (use tempfile.gettempdir() for cross-platform compatibility)
            positions_csv = Path(tempfile.gettempdir()) / download.suggested_filename
            await download.save_as(positions_csv)
            logger.debug("download_positions_csv: File saved to %s", positions_csv)

        try:
            # Read CSV file content off the event loop
            csv_content = await asyncio.to_thread(positions_csv.read_text, encoding="utf-8-sig")

            # Log CSV details for debugging
            csv_lines = csv_content.splitlines()
            logger.debug(
                "download_positions_csv: CSV content - total_length=%s, total_lines=%s, first_line=%s",
                len(csv_content),
                len(csv_lines),
                csv_lines[0][:200] if csv_lines else "EMPTY",
            )
            if len(csv_lines) > 1:
                logger.debug(
                    "download_positions_csv: CSV second line (first 200 chars): %s",
                    csv_lines[1][:200],
                )
        finally:
            # Clean up the downloaded file
            await asyncio.to_thread(positions_csv.unlink, missing_ok=True)

        return csv_content

    def _parse_positions_csv(self, csv_content: str) -> dict[str, list[Position]]:
        """Parse positions data from CSV content into structured objects.

        Processes CSV data to create Position objects with complete financial
        data including quantities, prices, gains/losses, and cost basis information.
        Groups positions by account number.

        Args:
            csv_content: Raw CSV content string from Fidelity download.

        Returns:
            Dictionary mapping account numbers to lists of Position objects.

        Raises:
            AccountPageChangedError: If the header lacks a required column.
            AccountError: If the CSV has no header.
        """
        account_positions: dict[str, list[Position]] = {}

        # Handle empty CSV content
        if not csv_content or not csv_content.strip():
            return account_positions

        csv_reader = csv.DictReader(csv_content.splitlines())
        column_names = self._map_position_columns(csv_reader.fieldnames)

        for csv_row in csv_reader:
            row = {column: csv_row[column_names[column]] for column in POSITION_CSV_COLUMNS}
            if not self._is_position_row(row):
                continue
            position = self._position_from_row(row)
            account_positions.setdefault(position.account_number, []).append(position)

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
            raise AccountError("CSV has no fieldnames", operation="parse_positions_csv")

        logger.debug("_parse_positions_csv: CSV fieldnames found = %s", list(fieldnames))

        actual_fields_lower = {f.lower(): f for f in fieldnames}
        column_names: dict[str, str] = {}
        missing_fields: list[str] = []
        for column in POSITION_CSV_COLUMNS:
            if column in fieldnames:
                column_names[column] = column
            elif column.lower() in actual_fields_lower:
                column_names[column] = actual_fields_lower[column.lower()]
                logger.debug(
                    "_parse_positions_csv: Mapped '%s' -> '%s' (case mismatch)",
                    column,
                    column_names[column],
                )
            else:
                missing_fields.append(column)

        if missing_fields:
            logger.debug("_parse_positions_csv: Missing fields = %s", missing_fields)
            raise AccountPageChangedError(
                f"CSV missing required fields: {', '.join(missing_fields)}",
                operation="parse_positions_csv",
                context={"missing_fields": missing_fields},
            )
        return column_names

    def _is_position_row(self, row: dict[str, str]) -> bool:
        """Whether a positions CSV row holds a position of an unmanaged account.

        Args:
            row: The row's cells, keyed by the names in POSITION_CSV_COLUMNS.

        Returns:
            False for blank, disclaimer and pending-activity rows, and for managed
            accounts (their numbers start with "Y"); True otherwise.
        """
        account_number = row["Account Number"]
        if not account_number:
            return False
        if any(phrase in account_number for phrase in POSITION_CSV_DISCLAIMERS):
            return False
        if row["Symbol"] == "Pending activity":
            return False
        return not account_number.startswith("Y")

    def _position_from_row(self, row: dict[str, str]) -> Position:
        """Build a Position from a positions CSV row.

        Args:
            row: The row's cells, keyed by the names in POSITION_CSV_COLUMNS.

        Returns:
            The position. An amount or percent cell left blank stays None; one that
            does not parse reads as 0.
        """

        def amount(column: str) -> Decimal | None:
            return self._clean_currency_value(row[column]) if row[column] else None

        def percent(column: str) -> Decimal | None:
            return self._clean_percent_value(row[column]) if row[column] else None

        symbol = row["Symbol"].strip().upper()
        return Position(
            account_number=row["Account Number"].strip().upper(),
            account_name=row["Account Name"].strip().upper(),
            symbol=symbol,
            type=(
                PositionType.CASH
                if symbol.removesuffix("**") in CASH_SYMBOLS
                else PositionType.LONG
            ),
            description=row["Description"].strip(),
            quantity=amount("Quantity"),
            last_price=amount("Last Price"),
            last_price_change=amount("Last Price Change"),
            current_value=amount("Current Value"),
            todays_gainloss_dollar=amount("Today's Gain/Loss Dollar"),
            todays_gainloss_percent=percent("Today's Gain/Loss Percent"),
            total_gainloss_dollar=amount("Total Gain/Loss Dollar"),
            total_gainloss_percent=percent("Total Gain/Loss Percent"),
            percent_of_account=percent("Percent Of Account"),
            cost_basis_total=amount("Cost Basis Total"),
            average_cost_basis=amount("Average Cost Basis"),
            # TODO convert to using the timestamp provided by CSV. Use datetime as fallback.
            last_updated=datetime.now(UTC),
        )

    @account_operation("get_positions")
    async def get_positions(self) -> dict[str, list[Position]]:
        """Get positions/holdings for all unmanaged accounts.

        Downloads and parses position data for all accounts, excluding
        managed accounts. Provides complete position information including
        quantities, values, gains/losses, and cost basis data.

        Returns:
            Dictionary mapping account numbers to lists of Position objects
            containing complete position data for each account.

        Raises:
            SessionExpiredError: If Fidelity sends the browser to its login page
                during the download.
            AccountPageChangedError: If the positions file lacks a column
                pyfidelity reads.
            AccountError: If position data cannot be retrieved, downloaded, or parsed.
            BrowserError: If browser operations fail during download;
                BrowserTimeoutError when one times out.
        """
        # Download positions CSV
        positions_data = await self.download_positions_csv()

        # Parse positions from CSV data
        return self._parse_positions_csv(positions_data)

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

        Retrieves account list with account numbers, names, types, total values,
        and available cash, but without detailed position information. More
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
            in no guaranteed order.
            A balance is None when Fidelity reports no amount for it; the
            account is still listed and its balance_errors does not name the
            field.

        Raises:
            SessionExpiredError: If Fidelity sends the request to its login page.
            AccountPageChangedError: If the page or its account response no
                longer has the shape pyfidelity reads: among others, when no
                account has a balance field, or, unless
                allow_unreadable_balances is True, when any account's total
                value or available cash is something other than a finite amount.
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
                    available_cash=balances.available_cash,
                    last_updated=datetime.now(UTC),
                    balance_errors=balance_errors,
                )
            )

        return accounts

    @account_operation("get_accounts")
    async def get_accounts(self, *, allow_unreadable_balances: bool = False) -> list[Account]:
        """Get comprehensive list of all accounts with complete position data.

        Combines basic account information with detailed position data to
        provide complete account overview including holdings, balances,
        and position details for each account.

        Args:
            allow_unreadable_balances: As get_simple_accounts() takes it.

        Returns:
            List of Account objects with complete account and position information,
            in no guaranteed order.
            Balances are as get_simple_accounts() reports them.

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
        # Use get_simple_accounts to get initial account objects
        accounts = await self.get_simple_accounts(
            allow_unreadable_balances=allow_unreadable_balances
        )

        # Use get_positions to get positions objects
        positions = await self.get_positions()

        # Merge position objects into account objects
        for account in accounts:
            if account.account_number in positions:  # Handles accounts with no positions
                account.positions = positions[account.account_number]

        return accounts
