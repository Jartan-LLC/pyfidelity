"""
Account management module for Fidelity API.

Handles account listing, details, holdings, and balance information.
"""

import asyncio
import csv
import os
import re
import tempfile
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Dict, List, NamedTuple, Optional, Tuple

from playwright.async_api import Locator

from ..config import config
from ..exceptions import AccountError, BrowserError
from ..models.account import Account, AccountType
from ..models.position import Position, PositionType
from ..utils.exception_handlers import account_operation
from ..utils.logging import get_logger
from .browser import AsyncBrowserManager

logger = get_logger(__name__)

# How often, and how long apart in seconds, _read_balance re-reads a balance
# cell that does not show an amount yet: about 2 s in all.
BALANCE_READ_ATTEMPTS = 10
BALANCE_READ_INTERVAL = 0.2


class _ListedAccount(NamedTuple):
    """An account as the transfer page's "From" dropdown lists it."""

    number: str
    name: str
    option_value: str  # the option's value attribute, which selects it


class AsyncAccountModule:
    """
    Async account management module for Fidelity account operations.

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
        """
        Initialize the account management module.

        Args:
            browser_manager: AsyncBrowserManager instance for browser operations.
        """
        self.browser = browser_manager

    def _parse_account_number_and_nickname(
        self, text: str
    ) -> Optional[tuple]:  # TODO refactor
        """
        Parse account number and nickname from dropdown option text.

        Extracts account number (in parentheses) and nickname (before parentheses)
        from dropdown option text using regex patterns.

        Args:
            text: Raw dropdown option text containing account info.

        Returns:
            Tuple of (account_number, nickname) if parsing successful, None otherwise.

        Raises:
            re.error: If regex pattern compilation or matching fails.
            AttributeError: If string methods fail on invalid input.
        """
        if not text:
            return None

        # Collapse the newlines and indentation the pvd-select shadow DOM emits
        # around option text. The nickname regex is anchored with ^ and '.' does
        # not match newlines, so leading whitespace would make every option fail.
        text = " ".join(text.split())

        # Regex to match account number in parentheses
        account_match = re.search(r"(?<=\()(Z|\d)\d{6,}(?=\))", text)
        # Regex to match nickname before parentheses
        nickname_match = re.search(r"^.+?(?=\()", text)

        if account_match and nickname_match:
            return account_match.group(0), nickname_match.group(0).strip()
        return None

    def _determine_account_type(self, nickname: str) -> AccountType:  # TODO refactor
        """
        Determine account type from account nickname.

        Analyzes account nickname text to classify account type based on
        common keywords (roth, traditional, joint, etc.).

        Args:
            nickname: Account nickname/description text.

        Returns:
            AccountType enum value based on nickname analysis.

        Raises:
            AttributeError: If string methods fail on invalid input.
        """
        nickname_lower = nickname.lower()

        if "roth" in nickname_lower:
            return AccountType.ROTH_IRA
        elif "rollover" in nickname_lower:
            return AccountType.ROLLOVER_IRA
        elif "sep" in nickname_lower:
            return AccountType.SEP_IRA
        elif "simple" in nickname_lower:
            return AccountType.SIMPLE_IRA
        elif "traditional" in nickname_lower or "ira" in nickname_lower:
            return AccountType.TRADITIONAL_IRA
        elif "joint" in nickname_lower:
            return AccountType.JOINT
        elif "trust" in nickname_lower:
            return AccountType.TRUST
        elif "hsa" in nickname_lower:
            return AccountType.HSA
        elif "individual" in nickname_lower or "brokerage" in nickname_lower:
            return AccountType.INDIVIDUAL
        else:
            return AccountType.OTHER

    def _parse_currency_value(self, value: str) -> Optional[Decimal]:  # TODO refactor
        """
        Convert a currency string to Decimal, or None if it cannot be read.

        Removes currency symbols, commas, and handles negative values
        in parentheses format. Converts to Decimal for precise calculations.

        Args:
            value: Raw currency string (e.g., "$1,234.56", "($500.00)").

        Returns:
            Decimal representation of the currency value, or None if the text
            is empty or does not parse (e.g. "--", "n/a"). Text such as "NaN"
            parses to a non-finite Decimal; callers that need a finite amount
            check for it.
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
        """
        Convert a currency string to Decimal, reading unreadable text as 0.

        Positions CSV parsing relies on this 0 for fields that do not parse.
        Do not use it for balances, where 0 reads as a real amount.

        Args:
            value: Raw currency string (e.g., "$1,234.56", "($500.00)").

        Returns:
            Decimal representation of the currency value, or Decimal("0") if invalid.
        """
        parsed = self._parse_currency_value(value)
        return Decimal("0") if parsed is None else parsed

    def _clean_percent_value(self, value: str) -> Decimal:  # TODO refactor
        """
        Clean and convert percentage string to Decimal.

        Removes percentage symbols and converts to Decimal for calculations.

        Args:
            value: Raw percentage string (e.g., "5.25%", "-2.1%").

        Returns:
            Decimal representation of the percentage value, or Decimal("0") if invalid.
        """
        if not value:
            return Decimal("0")

        # Remove percentage symbols
        clean_value = value.replace("%", "").strip()

        try:
            return Decimal(clean_value)
        except Exception:
            return Decimal("0")

    @account_operation("download_positions_csv")
    async def download_positions_csv(self) -> str:
        """
        Download positions CSV data from Fidelity and return content.

        Navigates to positions page, triggers CSV download, saves to temporary
        file, reads content, and cleans up the file.

        Returns:
            CSV content as string containing all position data.

        Raises:
            AccountError: If download fails, CSV is inaccessible, or file operations fail.
            BrowserError: If browser operations fail.
        """

        # Navigate to summary page
        logger.debug("download_positions_csv: Navigating to summary page")
        await self.browser.goto(config.SUMMARY_URL)
        await self.browser.wait_for_loading()

        # Navigate to positions page
        logger.debug("download_positions_csv: Navigating to positions page")
        await self.browser.goto(config.POSITIONS_URL)
        await self.browser.wait_for_loading()
        logger.debug(
            f"download_positions_csv: Current URL after navigation: {self.browser.url}"
        )

        # Check which UI elements are present (wrapped in try/except for safety)
        try:
            has_available_actions = await self.browser.is_visible(
                config.SELECTORS["available_actions_button"]
            )
            has_kebab_download = await self.browser.is_visible(
                "#kebabmenuitem-download"
            )
            has_kebab_trigger = await self.browser.is_visible(
                "#posweb-grid_top-kebab_popover-button"
            )
            logger.debug(
                f"download_positions_csv: UI detection - "
                f"available_actions_button={has_available_actions}, "
                f"kebab_download={has_kebab_download}, "
                f"kebab_trigger={has_kebab_trigger}"
            )
        except Exception as e:
            logger.debug(
                f"download_positions_csv: UI detection check failed (non-fatal): {e}"
            )

        await self.browser.wait_for_selector(
            config.SELECTORS["available_actions_button"]
        )
        logger.debug("download_positions_csv: available_actions_button selector found")

        # Try normal click, fallback to force click on timeout
        try:
            await self.browser.click(config.SELECTORS["available_actions_button"])
            logger.debug(
                "download_positions_csv: Normal click on available_actions_button succeeded"
            )
        except BrowserError as e:
            logger.debug(
                f"download_positions_csv: Normal click failed - "
                f"playwright_error={e.context.get('playwright_error')}, "
                f"selector={e.context.get('selector')}"
            )
            # Only retry with force click for timeout errors
            if e.context.get("playwright_error") == "TimeoutError":
                # Force click bypasses actionability checks
                await self.browser.click(
                    config.SELECTORS["available_actions_button"], force=True
                )
                logger.debug(
                    "download_positions_csv: Force click on available_actions_button succeeded"
                )
            else:
                # Re-raise non-timeout browser errors
                raise

        # Check download_menuitem visibility after clicking actions button
        download_visible = await self.browser.is_visible(
            config.SELECTORS["download_menuitem"]
        )
        logger.debug(
            f"download_positions_csv: download_menuitem visible after click = {download_visible}"
        )

        async def download_callback():
            logger.debug(
                "download_positions_csv: download_callback - waiting for download_menuitem selector"
            )
            await self.browser.wait_for_selector(config.SELECTORS["download_menuitem"])
            logger.debug(
                "download_positions_csv: download_callback - download_menuitem found, clicking"
            )
            await self.browser.click(config.SELECTORS["download_menuitem"])
            logger.debug("download_positions_csv: download_callback - click completed")

        download = await self.browser.expect_download(download_callback)
        logger.debug(
            f"download_positions_csv: Download received - "
            f"suggested_filename={download.suggested_filename}, "
            f"url={download.url}"
        )

        # Save to temp file (use tempfile.gettempdir() for cross-platform compatibility)
        current = tempfile.gettempdir()
        positions_csv = os.path.join(current, download.suggested_filename)
        await download.save_as(positions_csv)
        logger.debug(f"download_positions_csv: File saved to {positions_csv}")

        try:
            # Read CSV file content
            with open(positions_csv, "r", encoding="utf-8-sig") as f:
                csv_content = f.read()

            # Log CSV details for debugging
            csv_lines = csv_content.splitlines()
            logger.debug(
                f"download_positions_csv: CSV content - "
                f"total_length={len(csv_content)}, "
                f"total_lines={len(csv_lines)}, "
                f"first_line={csv_lines[0][:200] if csv_lines else 'EMPTY'}"
            )
            if len(csv_lines) > 1:
                logger.debug(
                    f"download_positions_csv: CSV second line (first 200 chars): {csv_lines[1][:200]}"
                )
        finally:
            # Clean up the downloaded file
            if os.path.exists(positions_csv):
                os.remove(positions_csv)

        return csv_content

        """ OLD UI DETAILS:
        
        # Fall back to old UI
                async with self.browser.page.expect_download() as download_info:
                    await self.browser.click(
                        'button[aria-label="Download Positions"]', timeout=8000
                    )
                download = await download_info.value"""

    def _parse_positions_csv(self, csv_content: str) -> Dict[str, List[Position]]:
        """
        Parse positions data from CSV content into structured objects.

        Processes CSV data to create Position objects with complete financial
        data including quantities, prices, gains/losses, and cost basis information.
        Groups positions by account number.

        Args:
            csv_content: Raw CSV content string from Fidelity download.

        Returns:
            Dictionary mapping account numbers to lists of Position objects.

        Raises:
            AccountError: If CSV format is invalid, required fields are missing, or parsing fails.
        """

        account_positions = {}

        # Handle empty CSV content
        if not csv_content or not csv_content.strip():
            return account_positions

        # Parse CSV
        csv_reader = csv.DictReader(csv_content.splitlines())

        # Verify required fields
        required_fields = [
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
        ]

        # Base symbols: the CSV marks a core position with a trailing "**"
        # (FCASH**, SPAXX**), which is stripped before comparing.
        CASH_SYMBOLS = ["FCASH", "SPAXX", "FDRXX", "FDVXX"]

        # Check if fieldnames exist
        if not csv_reader.fieldnames:
            logger.debug("_parse_positions_csv: CSV has no fieldnames at all")
            raise AccountError("CSV has no fieldnames", operation="parse_positions_csv")

        # Log actual fieldnames for debugging
        logger.debug(
            f"_parse_positions_csv: CSV fieldnames found = {list(csv_reader.fieldnames)}"
        )

        # Build case-insensitive field name mapping (handles Fidelity changing casing)
        actual_fields_lower = {f.lower(): f for f in csv_reader.fieldnames}
        field_map = {}
        missing_fields = []
        for required in required_fields:
            if required in csv_reader.fieldnames:
                field_map[required] = required
            elif required.lower() in actual_fields_lower:
                field_map[required] = actual_fields_lower[required.lower()]
                logger.debug(
                    f"_parse_positions_csv: Mapped '{required}' -> '{field_map[required]}' (case mismatch)"
                )
            else:
                missing_fields.append(required)

        if missing_fields:
            logger.debug(f"_parse_positions_csv: Missing fields = {missing_fields}")
            raise AccountError(
                f"CSV missing required fields: {', '.join(missing_fields)}",
                operation="parse_positions_csv",
                context={"missing_fields": missing_fields},
            )

        # Helper to access row fields using the case-insensitive mapping
        def f(name):
            return row[field_map[name]]

        # Gather row data
        for row in csv_reader:
            # Skip blank rows
            if not f("Account Number"):
                continue

            # Skip disclaimer rows
            if any(
                phrase in f("Account Number")
                for phrase in (
                    "The data",
                    "Brokerage services",
                    "Date downloaded",
                    "Fidelity Crypto",
                )
            ):
                continue

            # Skip pending activity rows
            if f("Symbol") == "Pending activity":
                continue

            # Skip managed accounts (start with "Y")
            if f("Account Number").startswith("Y"):
                continue

            # Setup position
            symbol = f("Symbol").strip().upper()
            position = Position(
                account_number=f("Account Number").strip().upper(),
                account_name=f("Account Name").strip().upper(),
                symbol=symbol,
                type=(
                    PositionType.CASH
                    if symbol.removesuffix("**") in CASH_SYMBOLS
                    else PositionType.LONG
                ),
                margin=(
                    False if f("Type").strip().upper() == "CASH" else True
                ),  # TODO check if this actually works for margin positions
            )

            # Add remaining details as available

            position.description = f("Description").strip()
            if f("Quantity"):
                position.quantity = self._clean_currency_value(f("Quantity"))
            if f("Last Price"):
                position.last_price = self._clean_currency_value(f("Last Price"))
            if f("Last Price Change"):
                position.last_price_change = self._clean_currency_value(
                    f("Last Price Change")
                )
            if f("Current Value"):
                position.current_value = self._clean_currency_value(f("Current Value"))
            if f("Today's Gain/Loss Dollar"):
                position.todays_gainloss_dollar = self._clean_currency_value(
                    f("Today's Gain/Loss Dollar")
                )
            if f("Today's Gain/Loss Percent"):
                position.todays_gainloss_percent = self._clean_percent_value(
                    f("Today's Gain/Loss Percent")
                )
            if f("Total Gain/Loss Dollar"):
                position.total_gainloss_dollar = self._clean_currency_value(
                    f("Total Gain/Loss Dollar")
                )
            if f("Total Gain/Loss Percent"):
                position.total_gainloss_percent = self._clean_percent_value(
                    f("Total Gain/Loss Percent")
                )
            if f("Percent Of Account"):
                position.percent_of_account = self._clean_percent_value(
                    f("Percent Of Account")
                )
            if f("Cost Basis Total"):
                position.cost_basis_total = self._clean_currency_value(
                    f("Cost Basis Total")
                )
            if f("Average Cost Basis"):
                position.average_cost_basis = self._clean_currency_value(
                    f("Average Cost Basis")
                )

            # Add timestamp
            position.last_updated = datetime.now(
                timezone.utc
            )  # TODO convert to using the timestamp provided by CSV. Use datetime as fallback.

            # Add account to accounts if not exist
            if position.account_number not in account_positions.keys():
                account_positions[position.account_number] = []

            # Acc position to account's positions list
            account_positions[position.account_number].append(position)

        return account_positions

    @account_operation("get_positions")
    async def get_positions(self) -> Dict[str, List[Position]]:
        """
        Get positions/holdings for all unmanaged accounts.

        Downloads and parses position data for all accounts, excluding
        managed accounts. Provides complete position information including
        quantities, values, gains/losses, and cost basis data.

        Returns:
            Dictionary mapping account numbers to lists of Position objects
            containing complete position data for each account.

        Raises:
            AccountError: If position data cannot be retrieved, downloaded, or parsed.
            BrowserError: If browser operations fail during download.
        """

        # Download positions CSV
        positions_data = await self.download_positions_csv()

        # Parse positions from CSV data
        return self._parse_positions_csv(positions_data)

    async def _detect_balance_selectors(self) -> tuple:
        """
        Determine which transfer-page balance markup the current UI renders.

        Must be called with an account already selected in the "From" dropdown,
        since the balances only render after a selection. The current "Move
        money" UI uses a pvd description list inside the tc-source shadow DOM;
        the legacy UI used a pvd table.

        Waits once on a selector list covering every variant, then checks which
        one rendered. A sequential wait per variant would make each non-current
        layout an expected timeout, logged as an error by @browser_operation.

        Returns:
            Tuple of (total_value_selector, available_cash_selector).

        Raises:
            AccountError: If neither markup variant appears.
        """
        variants = (
            ("description-list", "total_account_value", "cash_available_withdraw"),
            (
                "table",
                "total_account_value_legacy",
                "cash_available_withdraw_legacy",
            ),
        )
        total_selectors = [config.SELECTORS[total_key] for _, total_key, _ in variants]

        def not_found() -> AccountError:
            return AccountError(
                "Could not find account balances on the transfer page in any known "
                "layout. Fidelity likely changed the balance markup.",
                operation="get_simple_accounts",
                context={
                    "url": self.browser.url,
                    "tried_selectors": total_selectors,
                },
            )

        try:
            await self.browser.wait_for_selector(", ".join(total_selectors))
        except BrowserError as e:
            raise not_found() from e

        for variant, total_key, cash_key in variants:
            if await self.browser.is_visible(config.SELECTORS[total_key]):
                logger.debug(f"_detect_balance_selectors: using {variant} markup")
                return config.SELECTORS[total_key], config.SELECTORS[cash_key]

        # Matched during the wait, then re-rendered away before the check.
        raise not_found()

    async def _read_balance(
        self, selector: str, *, field: str, account_number: str, operation: str
    ) -> Optional[Decimal]:
        """
        Read one balance of the selected account from the transfer page.

        Re-reads the cell for up to BALANCE_READ_ATTEMPTS tries until it shows
        an amount, since it may still be filling in after the selection.

        Args:
            selector: Selector of the balance cell.
            field: Name of the balance, for the error ("total_value" or
                "available_cash").
            account_number: Account the balance belongs to, for the error.
            operation: Name of the calling operation, for logs and errors.

        Returns:
            The balance as a finite Decimal, or None if the cell keeps showing
            text that is not an amount (e.g. "--", "n/a"): Fidelity shows no
            amount for this account. Reporting 0 instead would be
            indistinguishable from an empty account.

        Raises:
            AccountError: If the cell stays empty (it never loaded) or shows a
                non-finite amount (e.g. "$NaN", a rendering fault).
        """
        for attempt in range(BALANCE_READ_ATTEMPTS):
            if attempt:
                await asyncio.sleep(BALANCE_READ_INTERVAL)
            text = await self.browser.get_text(selector)
            value = self._parse_currency_value(text)
            if value is not None and value.is_finite():
                return value

        # The last read decides. BALANCE_READ_ATTEMPTS >= 1, so the loop always
        # binds text and value; empty text or a non-finite amount raises below.
        shows_placeholder = value is None and bool(text.strip())
        if shows_placeholder:
            logger.warning(
                f"{operation}: Fidelity shows no {field} for an account "
                f"({text!r}); reporting it as None"
            )
            return None

        raise AccountError(
            f"Could not read {field} from the transfer page: {text!r}",
            operation=operation,
            context={
                "account_number": account_number,
                "field": field,
                "text": text,
                "selector": selector,
                "url": self.browser.url,
            },
        )

    async def _list_transfer_accounts(
        self, operation: str
    ) -> Tuple[Locator, List[_ListedAccount]]:
        """
        List the accounts in the transfer page's "From" dropdown.

        Navigates to the transfer page and reads the dropdown's options without
        selecting any, so no balance is read.

        Args:
            operation: Name of the calling operation, for logs and errors.

        Returns:
            Tuple of (dropdown locator, listed accounts in dropdown order).

        Raises:
            AccountError: If the dropdown has no options, or none of them is
                an account.
        """

        # Navigate to summary page
        await self.browser.goto(config.SUMMARY_URL)
        await self.browser.wait_for_loading()

        # Navigate to internal transfers page
        await self.browser.goto(config.TRANSFER_URL)
        await self.browser.wait_for_loading()
        logger.debug(
            f"{operation}: Current URL after transfer page navigation: "
            f"{self.browser.url}"
        )

        # Get account dropdown options
        account_dropdown = self.browser.get_by_label("From")

        # Get all options from the dropdown
        options = account_dropdown.locator("option")
        options = await options.all()
        logger.debug(f"{operation}: Found {len(options)} options in 'From' dropdown")

        # An empty dropdown means the transfer page changed shape (renamed label,
        # replaced control, or a redirect). Fail loudly instead of returning [].
        if not options:
            raise AccountError(
                "No options found in the transfer page 'From' dropdown",
                operation=operation,
                context={
                    "url": self.browser.url,
                    "expected_url": config.TRANSFER_URL,
                    "label": "From",
                },
            )

        listed = []
        skipped = []  # (reason, option_text) for options we could not list
        for option in options:
            option_text = await option.inner_text()
            logger.debug(f"{operation}: Option text: {option_text!r}")
            parsed = self._parse_account_number_and_nickname(option_text)

            if (
                not parsed
            ):  # Failed to parse account. Likely a placeholder/"More options"
                skipped.append(("unparsed", " ".join(option_text.split())))
                logger.debug(
                    f"{operation}: Could not parse account from: {option_text!r}"
                )
                continue

            account_number, account_name = parsed

            option_value = await option.get_attribute("value")

            if (
                not option_value
            ):  # If option has no value. Not 100% sure what this does.
                skipped.append(("no-value", " ".join(option_text.split())))
                logger.debug(
                    f"{operation}: Option has no value attribute: {option_text!r}"
                )
                continue

            listed.append(_ListedAccount(account_number, account_name, option_value))

        # Every option was skipped: the option text format changed, not the page
        # itself. Surface the samples that failed so the cause is visible.
        if not listed:
            raise AccountError(
                f"Parsed 0 accounts from {len(options)} 'From' dropdown options",
                operation=operation,
                context={
                    "url": self.browser.url,
                    "option_count": len(options),
                    "skipped_count": len(skipped),
                    "skipped_samples": skipped[:10],
                },
            )

        logger.debug(
            f"{operation}: Listed {len(listed)} accounts, "
            f"skipped {len(skipped)} options"
        )
        return account_dropdown, listed

    @account_operation("get_account_numbers")
    async def get_account_numbers(self) -> List[str]:
        """
        Get the number of every account, without reading any balance.

        Returns:
            Account numbers in the transfer page's dropdown order, the same
            order get_simple_accounts() returns accounts in.

        Raises:
            AccountError: If the account list cannot be retrieved or parsed.
            BrowserError: If browser operations fail.
        """
        _, listed = await self._list_transfer_accounts("get_account_numbers")
        return [account.number for account in listed]

    @account_operation("get_simple_accounts")
    async def get_simple_accounts(
        self, *, allow_unreadable_balances: bool = False
    ) -> List[Account]:
        """
        Get list of all accounts with basic information only.

        Retrieves account list with account numbers, names, types, total values,
        and available cash, but without detailed position information. More
        efficient than get_accounts() when position data is not needed.

        Args:
            allow_unreadable_balances: If True, a balance that stays empty or is
                not a finite amount does not raise: it is None, and the
                account's balance_errors maps its field name to the AccountError
                that would have been raised. Every account is returned.

        Returns:
            List of Account objects with basic account information and balances.
            A balance is None when Fidelity shows no amount for it (e.g. "--");
            the account is still listed and its balance_errors does not name
            the field. A balance that shows no amount is re-read first, up to
            BALANCE_READ_ATTEMPTS times, BALANCE_READ_INTERVAL seconds apart.

        Raises:
            AccountError: If account data cannot be retrieved or parsed,
                including, unless allow_unreadable_balances is True, when any
                account's total value or available cash stays empty or is not a
                finite amount (context: account_number, field, text).
            BrowserError: If browser operations fail.
        """
        account_dropdown, listed = await self._list_transfer_accounts(
            "get_simple_accounts"
        )

        accounts = []
        balance_selectors = None  # resolved lazily, see _detect_balance_selectors
        for listed_account in listed:
            account_number = listed_account.number
            account_type = self._determine_account_type(listed_account.name)

            await account_dropdown.select_option(listed_account.option_value)
            # await self.browser.select_option(from_selector, option_value)
            await asyncio.sleep(0.1)  # Wait for balance to update

            # Detect the balance markup once, on the first selected account. The
            # balances only render after a selection, so this cannot be done
            # before the loop, and probing every option would cost one timeout
            # per account.
            if balance_selectors is None:
                balance_selectors = await self._detect_balance_selectors()
            total_selector, cash_selector = balance_selectors

            balances = {}
            balance_errors = {}
            for field, selector in (
                ("total_value", total_selector),
                ("available_cash", cash_selector),
            ):
                try:
                    balances[field] = await self._read_balance(
                        selector,
                        field=field,
                        account_number=account_number,
                        operation="get_simple_accounts",
                    )
                except AccountError as e:
                    if not allow_unreadable_balances:
                        raise
                    logger.warning(
                        f"get_simple_accounts: could not read {field} for an "
                        f"account ({e.context['text']!r}); reporting it as None"
                    )
                    balances[field] = None
                    balance_errors[field] = e

            # Construct Account object
            account = Account(
                account_number,
                listed_account.name,
                account_type,
                balances["total_value"],
                balances["available_cash"],
                last_updated=datetime.now(timezone.utc),
                balance_errors=balance_errors,
            )

            # Add to accounts list
            accounts.append(account)

        # Return accounts
        return accounts

    @account_operation("get_accounts")
    async def get_accounts(
        self, *, allow_unreadable_balances: bool = False
    ) -> List[Account]:
        """
        Get comprehensive list of all accounts with complete position data.

        Combines basic account information with detailed position data to
        provide complete account overview including holdings, balances,
        and position details for each account.

        Args:
            allow_unreadable_balances: As get_simple_accounts() takes it.

        Returns:
            List of Account objects with complete account and position information.
            Balances are as get_simple_accounts() reports them.

        Raises:
            AccountError: If account or position data cannot be retrieved or
                parsed, as get_simple_accounts() and get_positions() raise it.
            BrowserError: If browser operations fail.
        """

        # Use get_simple_accounts to get initial account objects
        accounts = await self.get_simple_accounts(
            allow_unreadable_balances=allow_unreadable_balances
        )

        # Use get_positions to get positions objects
        positions = await self.get_positions()

        # Merge position objects into account objects
        for account in accounts:
            if (
                account.account_number in positions.keys()
            ):  # Handles accounts with no positions
                account.positions = positions[account.account_number]

        return accounts
