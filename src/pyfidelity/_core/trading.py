"""Trading module for Fidelity API.

Handles order placement, order management, and trading operations.
"""

import dataclasses
import json
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import cast

from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from pyfidelity._core import _page_fetch
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._pages import preview, session, ticket
from pyfidelity._redaction import dialog_text_without_numbers, mask_account
from pyfidelity._settings import DEFAULT_ELEMENT_TIMEOUT_MS, DEFAULT_PAGE_LOAD_TIMEOUT_MS
from pyfidelity._utils._json_values import at_least_two_places, object_or_empty
from pyfidelity._utils.exception_handlers import browser_operation, trading_operation
from pyfidelity._utils.logging import get_logger
from pyfidelity._utils.validators import (
    validate_account_number,
    validate_price,
    validate_quantity,
    validate_symbol,
)
from pyfidelity.exceptions import (
    OrderRejectedError,
    OrderRejection,
    TicketMismatchError,
    TradingError,
    TradingPageChangedError,
    ValidationError,
)
from pyfidelity.models.order import Order, OrderAction, OrderOutcome, OrderResult, OrderType

logger = get_logger(__name__)

# A limit price above this is entered with 2 decimals; at or below it, with 4.
MIN_TWO_DECIMAL_PRICE = 0.1

_CONFIRMATION_TIMEOUT_MS = 45000

_GET_CURRENT_PRICE = "get_current_price"

# The token as the trade ticket's container fragment sets it: CSURF_TOKEN: '<token>'
_CSURF_TOKEN = re.compile(r"CSURF_TOKEN\s*:\s*['\"]([^'\"]+)['\"]")


def _parse_price(text: str) -> Decimal:
    """Parse a price as Fidelity writes it, with or without "$" and ",".

    >>> _parse_price("$1,234.5678")
    Decimal('1234.5678')

    Raises:
        InvalidOperation: If what remains is not a number.
    """
    return Decimal(text.replace("$", "").replace(",", "").strip())


def _quote_data(quote: dict[str, object], symbol: str) -> dict[str, object]:
    """Return the quote's QUOTE_DATA, if Fidelity's quote response is a quote for `symbol`.

    Args:
        quote: The parsed response.
        symbol: The symbol requested.

    Returns:
        QUOTE_DATA.

    Raises:
        TradingPageChangedError: If the response has no STATUS.ERROR_CODE,
            SYMBOL or QUOTE_DATA.
        TradingError: If Fidelity returned an error instead of a quote, or the
            quote is for another symbol.
    """
    status = object_or_empty(quote.get("STATUS"))
    error_code = status.get("ERROR_CODE")
    if error_code is None:
        raise TradingPageChangedError(
            "Fidelity's quote response has no STATUS.ERROR_CODE",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol},
        )
    if error_code != "0":
        error_text = status.get("ERROR_TEXT")
        raise TradingError(
            f"Fidelity returned no quote: {error_text}",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol, "error_code": error_code, "error_text": error_text},
        )

    quoted_symbol = quote.get("SYMBOL")
    if quoted_symbol is None:
        raise TradingPageChangedError(
            "Fidelity's quote response has no SYMBOL",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol},
        )
    if quoted_symbol != symbol:
        raise TradingError(
            f"Fidelity returned a quote for {quoted_symbol!r}",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol, "quoted_symbol": quoted_symbol},
        )
    quote_data = quote.get("QUOTE_DATA")
    if not isinstance(quote_data, dict):
        raise TradingPageChangedError(
            "Fidelity's quote response has no QUOTE_DATA",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol},
        )
    return cast("dict[str, object]", quote_data)


def _last_price(quote_data: dict[str, object], symbol: str) -> Decimal:
    """Read the last price from the QUOTE_DATA _quote_data() returns.

    Args:
        quote_data: The quote's QUOTE_DATA.
        symbol: The symbol requested, for the error.

    Returns:
        The last price as a finite Decimal with at least two decimal places.

    Raises:
        TradingPageChangedError: If the quote has no LAST_PRICE.
        TradingError: If LAST_PRICE is not a finite price. Fidelity may have none
            for the symbol.
    """
    if "LAST_PRICE" not in quote_data:
        raise TradingPageChangedError(
            "Fidelity's quote has no LAST_PRICE",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol},
        )
    last_price = quote_data["LAST_PRICE"]
    if isinstance(last_price, str):
        try:
            price = _parse_price(last_price)
        except InvalidOperation:
            pass
        else:
            if price.is_finite():
                return at_least_two_places(price)
    raise TradingError(
        f"Fidelity's quote has no last price: {last_price!r}",
        operation=_GET_CURRENT_PRICE,
        context={"symbol": symbol, "last_price": last_price},
    )


class AsyncTradingModule:
    """Async trading module for Fidelity trading operations.

    Handles order placement, order validation, price quotes, and trading
    execution, for market and limit orders.

    Args:
        browser_manager: AsyncBrowserManager instance for browser operations.

    Attributes:
        browser: Browser manager for trading page interactions

    Example:
        ::

            trading = AsyncTradingModule(browser_manager)
            order = Order(
                account_number="Z12345678",
                symbol="AAPL",
                quantity=Decimal(10),
                action=OrderAction.BUY,
                order_type=OrderType.MARKET,
            )
            result = await trading.place_order(order)
    """

    def __init__(self, browser_manager: AsyncBrowserManager):
        """Initialize the trading module.

        Args:
            browser_manager: AsyncBrowserManager instance for browser operations.
        """
        self.browser = browser_manager

    @trading_operation("place_order")
    async def place_order(self, order: Order) -> OrderResult:
        """Place a trading order with comprehensive validation and execution.

        Handles complete order placement flow including validation, account selection,
        symbol lookup, order type configuration, preview validation, and execution.
        A dry order stops after the preview. `order` is never changed.

        Args:
            order: Order object containing all order parameters including account,
                  symbol, quantity, action, type, and optional configurations.

        Returns:
            What was done, with `order` as its `request` and apart from it what went on
            the trade ticket.

        Raises:
            ValidationError: If an order parameter is invalid, a limit order has no
                limit price, a market order has a `limit_price`, or a market order is
                for a stock under $1.00.
            SessionExpiredError: If Fidelity ended the session before the order was
                submitted; nothing was placed.
            OrderRejectedError: If Fidelity's preview refuses the order or shows a
                foreign settlement fee.
            TicketMismatchError: If the trade ticket doesn't list the account, or
                the preview doesn't match the order or can't be read to check.
            TradingError: If placing the order fails in another way.
            BrowserError: If browser operations fail; BrowserTimeoutError when one
                times out. With `dry=False` the order may have been placed.
        """
        checked = self._validate_order_request(order)

        # Ends before the Place Order click: see reports_expired_session()
        with _page_fetch.reports_expired_session(self.browser, operation="place_order"):
            # Navigate to summary page
            await self.browser.goto(session.SUMMARY_URL)
            _page_fetch.check_signed_in(self.browser.url, operation="place_order")

            # Navigate to trading page
            await self.browser.goto(ticket.TRADE_URL)
            _page_fetch.check_signed_in(self.browser.url, operation="place_order")

            # Select account
            await self._select_account(checked.account_number)

            # Enter symbol and get quote
            last_price = await self._enter_symbol_and_get_quote(checked.symbol)

            if last_price < Decimal("1.00") and checked.order_type != OrderType.LIMIT:
                raise ValidationError(
                    "A stock under $1.00 can't be traded with a market order; use a limit order",
                    operation="place_order",
                    context={"symbol": checked.symbol, "last_price": str(last_price)},
                )

            # Detect which UI version Fidelity is serving and use appropriate methods
            if await self._is_new_ui():
                await self._set_order_action(checked.action)
                await self._set_quantity(checked.quantity)
                entered_limit_price = await self._set_order_type_and_price(
                    checked.order_type,
                    checked.limit_price if checked.order_type == OrderType.LIMIT else None,
                )
            else:
                await self._old_set_order_action(checked.action)
                await self._old_set_quantity(checked.quantity)
                entered_limit_price = await self._old_set_order_type_and_price(
                    checked.order_type,
                    checked.limit_price if checked.order_type == OrderType.LIMIT else None,
                )

            # Preview the order
            await self._preview_order()

            # Validate the preview
            await self._validate_order_preview(checked)

        placed_at = None if checked.dry else await self._execute_order()

        return OrderResult(
            request=order,
            outcome=OrderOutcome.PREVIEWED if placed_at is None else OrderOutcome.PLACED,
            entered_order_type=checked.order_type,
            entered_limit_price=entered_limit_price,
            placed_at=placed_at,
            confirmation_number=None,
        )

    def _validate_order_request(self, order: Order) -> Order:
        """Check an order's values and put them in the form the trade ticket takes.

        Args:
            order: The order as asked. It isn't changed.

        Returns:
            A copy with the account number, symbol, quantity and, for a limit order, limit
            price normalized.

        Raises:
            ValidationError: If a value is invalid, a limit order has no price, or a
                market order has one.
        """
        account_number = validate_account_number(order.account_number)
        symbol = validate_symbol(order.symbol)
        quantity = validate_quantity(order.quantity)

        # Validate dry at runtime too: a truthy non-bool (e.g. "false") must not
        # reach a live order.
        if not isinstance(order.dry, bool):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(f"Invalid dry: {order.dry}")

        limit_price = order.limit_price
        if order.order_type == OrderType.LIMIT:
            # is_zero(), as comparing a signaling NaN with 0 raises InvalidOperation.
            if limit_price is None or limit_price.is_zero():
                raise ValidationError(
                    "Invalid order: limit_price must be set for limit orders",
                    operation="validate_order_request",
                )
            limit_price = validate_price(limit_price)
        elif limit_price is not None:
            raise ValidationError(
                "Invalid order: a market order takes no limit_price; "
                "use a limit order or leave the price out",
                operation="validate_order_request",
            )

        return dataclasses.replace(
            order,
            account_number=account_number,
            symbol=symbol,
            quantity=quantity,
            limit_price=limit_price,
        )

    async def _select_account(self, account_number: str) -> None:
        """Select the trading account from the trade ticket's account dropdown.

        Opens the dropdown and clicks the first visible option whose text contains
        the account number. If that option isn't showing, reloads the page, reopens
        the dropdown and waits for it once.

        Args:
            account_number: Account number to select for trading.

        Raises:
            SessionExpiredError: If the reload lands on Fidelity's login page.
            TicketMismatchError: If the account's option doesn't appear after the reload.
            BrowserError: If browser operations fail.
        """
        options = ticket.ACCOUNT_OPTIONS

        for reloaded in (False, True):
            if reloaded:
                await self.browser.reload_page()
                _page_fetch.check_signed_in(self.browser.url, operation="select_account")
            await self.browser.click(ticket.ACCOUNT_DROPDOWN)
            if await self._click_account_option(options, account_number, wait=reloaded):
                return

        raise TicketMismatchError(
            f"Account {mask_account(account_number)} is not in the trade ticket's account list",
            operation="select_account",
            context={"account_number": account_number, "account_not_found": True},
        )

    @browser_operation("click_account_option")
    async def _click_account_option(self, options: str, account_number: str, *, wait: bool) -> bool:
        """Click the first of the options whose text contains the account number.

        The account number goes in a locator filter, never in `options`:
        browser_operation reports and logs the first argument as the selector,
        and a failed click must not show the whole account number. Playwright
        resolves the filtered locator when it clicks, so a list that changes after
        the visibility check still gets the account's own option clicked.

        Args:
            options: Selector for the account options.
            account_number: Account number the option's text contains, in any case.
            wait: Wait up to the settings' element timeout for the option to show; otherwise
                return False at once if it isn't showing.

        Returns:
            True if the option was clicked, False if it didn't show.

        Raises:
            BrowserError: If checking for the option or clicking it fails.
        """
        option = (await self.browser.locator(options)).filter(has_text=account_number).first
        if wait:
            try:
                await option.wait_for(timeout=self.browser.settings.element_timeout_ms)
            except PlaywrightTimeoutError:
                return False
        elif not await option.is_visible():
            return False

        await option.click(timeout=self.browser.settings.element_timeout_ms)
        return True

    async def _enter_symbol_and_get_quote(self, symbol: str) -> Decimal:
        """Enter stock symbol and retrieve current market quote.

        Fills symbol input field, triggers quote lookup, and extracts
        the current last price from the quote panel.

        Args:
            symbol: Stock ticker symbol to quote.

        Returns:
            Current last price as Decimal.

        Raises:
            TradingError: If symbol is not found or quote cannot be retrieved.
            BrowserError: If browser operations fail or timeout.
        """
        # Enter symbol
        await self.browser.click(ticket.SYMBOL_INPUT)
        await self.browser.fill(ticket.SYMBOL_INPUT, symbol)

        # Wait for autosuggest dropdown and click the exact symbol match
        await self.browser.wait_for_selector(ticket.SYMBOL_AUTOSUGGEST)
        await self.browser.click(ticket.symbol_suggestion(symbol))

        # Wait for quote panel
        await self.browser.wait_for_selector(
            ticket.QUOTE_PANEL
        )  # Sometimes shows Symbol not found even when symbol is real. retry process a second time if so. TODO

        # Get last price
        price_text = await self.browser.get_text(ticket.LAST_PRICE)
        return _parse_price(price_text)

    async def _is_new_ui(self) -> bool:
        """Detect whether Fidelity is serving the new segmented control UI or the old dropdown UI.

        Checks for the presence of the new segmented buy button to determine
        which UI version is active. Fidelity serves different UI versions to
        different users.

        Returns:
            True if the new segmented control UI is detected, False for old dropdown UI.
        """
        return await self.browser.is_visible(ticket.ACTION_BUY)

    async def _set_order_action(self, action: OrderAction) -> None:
        """Set the order action (buy/sell) in the trading interface.

        Clicks the appropriate action segment (buy or sell radio button).

        Args:
            action: OrderAction enum value (BUY or SELL).
        """
        if action == OrderAction.BUY:
            await self.browser.click(ticket.ACTION_BUY)
        else:
            await self.browser.click(ticket.ACTION_SELL)

    async def _old_set_order_action(self, action: OrderAction) -> None:
        """Set the order action (buy/sell) in the trading interface (old UI).

        Clicks action dropdown to open it, waits for option to appear,
        then selects the specified buy or sell action.

        Args:
            action: OrderAction enum value (BUY or SELL).
        """
        # Click action dropdown to open it
        await self.browser.click(ticket.OLD_ACTION_DROPDOWN)

        # Get the appropriate option selector
        if action == OrderAction.BUY:
            action_option = ticket.OLD_ACTION_BUY
        else:
            action_option = ticket.OLD_ACTION_SELL

        # Wait for option to appear
        await self.browser.wait_for_selector(action_option)

        # Click the option
        await self.browser.click(action_option)

    async def _set_quantity(self, quantity: Decimal) -> None:
        """Set the order quantity in the trading interface.

        Clicks quantity container to focus, then fills the input field.

        Args:
            quantity: Number of shares to trade.
        """
        quantity_str = str(int(quantity)) if quantity % 1 == 0 else str(quantity)
        await self.browser.click(ticket.QUANTITY_CONTAINER)
        await self.browser.fill(ticket.QUANTITY_INPUT, quantity_str)

    async def _old_set_quantity(self, quantity: Decimal) -> None:
        """Set the order quantity in the trading interface (old UI).

        Clicks the quantity wrapper element to focus, then fills the input.

        Args:
            quantity: Number of shares to trade.
        """
        quantity_str = str(int(quantity)) if quantity % 1 == 0 else str(quantity)
        await self.browser.click(ticket.OLD_QUANTITY_CONTAINER)
        await self.browser.fill(ticket.QUANTITY_INPUT, quantity_str)

    async def _set_order_type_and_price(
        self, order_type: OrderType, price: Decimal | None
    ) -> Decimal | None:
        """Set the order type and limit price if applicable.

        Configures order type (market or limit) and sets limit price
        for limit orders with appropriate decimal formatting.

        Args:
            order_type: OrderType enum value (MARKET or LIMIT).
            price: Limit price for limit orders, None for market orders.

        Returns:
            The limit price as typed, or None for a market order.

        Raises:
            ValidationError: If the order type is unknown, or a limit order has no price.
        """
        if order_type == OrderType.LIMIT and price is not None:
            # Set limit order
            await self.browser.click(ticket.ORDER_TYPE_LIMIT)

            # Set limit price
            formatted_price = f"{price:.2f}" if price > MIN_TWO_DECIMAL_PRICE else f"{price:.4f}"
            await self.browser.click(ticket.LIMIT_PRICE_CONTAINER)
            await self.browser.fill(ticket.LIMIT_PRICE_INPUT, formatted_price)
            return Decimal(formatted_price)

        if order_type == OrderType.MARKET:
            # Set market order
            await self.browser.click(ticket.ORDER_TYPE_MARKET)
            return None

        raise ValidationError(
            f"Unknown order type: {order_type}",
            operation="_set_order_type_and_price",
            context={"order_type": str(order_type)},
        )

    async def _old_set_order_type_and_price(
        self, order_type: OrderType, price: Decimal | None
    ) -> Decimal | None:
        """Set the order type and limit price if applicable.

        Configures order type (market or limit) and sets limit price
        for limit orders with appropriate decimal formatting.

        Args:
            order_type: OrderType enum value (MARKET or LIMIT).
            price: Limit price for limit orders, None for market orders.

        Returns:
            The limit price as typed, or None for a market order.

        Raises:
            ValidationError: If the order type is unknown, or a limit order has no price.
        """
        if order_type == OrderType.LIMIT and price is not None:
            # Set limit order
            await self.browser.click(ticket.OLD_ORDER_TYPE_DROPDOWN)
            await self.browser.click(ticket.OLD_LIMIT_ORDER_OPTION)

            # Set limit price
            limit_price_box = self.browser.get_by_text(ticket.OLD_LIMIT_PRICE_TEXT)
            await limit_price_box.click()

            formatted_price = f"{price:.2f}" if price > MIN_TWO_DECIMAL_PRICE else f"{price:.4f}"

            await self.browser.fill(ticket.OLD_LIMIT_PRICE_INPUT, formatted_price)
            return Decimal(formatted_price)

        if order_type == OrderType.MARKET:
            # Set market order
            await self.browser.click(ticket.OLD_ORDER_TYPE_DROPDOWN)
            await self.browser.click(ticket.OLD_MARKET_ORDER_OPTION)
            return None

        raise ValidationError(
            f"Unknown order type: {order_type}",
            operation="_old_set_order_type_and_price",
            context={"order_type": str(order_type)},
        )

    async def _preview_order(self) -> None:
        """Preview the order before execution.

        Clicks preview button and waits for order preview page to load
        with order details and validation results.
        """
        await self.browser.click(preview.PREVIEW_BUTTON)
        await self.browser.wait_for_loading()

    async def _validate_order_preview(self, order: Order) -> None:
        """Validate the order preview matches the request and check for errors.

        Verifies that the preview page shows correct order details and
        checks for various error conditions that would prevent execution.

        Args:
            order: The order as _validate_order_request() returns it.

        Raises:
            OrderRejectedError: If the preview refuses the order or shows a foreign
                settlement fee.
            TicketMismatchError: If the preview has no Place Order button and no
                error dialog, or doesn't match the order.
        """
        account = mask_account(order.account_number)

        # Check for foreign settlement fee
        if await self.browser.is_visible(preview.FOREIGN_SETTLEMENT_FEE):
            raise OrderRejectedError(
                "Order aborted: foreign settlement fee detected",
                reason=OrderRejection.FOREIGN_SETTLEMENT_FEE,
                operation="place_order",
                context={"symbol": order.symbol, "account_number": order.account_number},
            )

        # Check for restricted account
        if await self.browser.is_visible(preview.ACCOUNT_RESTRICTED_ERROR):
            raise OrderRejectedError(
                f"Order preview validation failed: account {account} is restricted",
                reason=OrderRejection.ACCOUNT_RESTRICTED,
                operation="validate_order_preview",
                context={"account_number": order.account_number},
            )

        if await self.browser.is_visible(preview.INSUFFICIENT_FUNDS_ERROR):
            raise OrderRejectedError(
                f"Order preview validation failed: account {account} has insufficient funds",
                reason=OrderRejection.INSUFFICIENT_FUNDS,
                operation="validate_order_preview",
                context={"account_number": order.account_number},
            )

        if await self.browser.is_visible(preview.POSITION_NOT_OWNED_ERROR):
            raise OrderRejectedError(
                f"Order preview validation failed: account {account} does not own position",
                reason=OrderRejection.POSITION_NOT_OWNED,
                operation="validate_order_preview",
                context={"account_number": order.account_number, "symbol": order.symbol},
            )

        if await self.browser.is_visible(preview.CONFLICTING_ORDER_ERROR):
            raise OrderRejectedError(
                f"Order preview validation failed: account {account} has a conflicting order",
                reason=OrderRejection.CONFLICTING_ORDER,
                operation="validate_order_preview",
                context={"account_number": order.account_number},
            )

        # Check for place order button (indicates successful preview)
        place_order_button = preview.PLACE_ORDER_BUTTON

        try:
            await self.browser.wait_for_selector(place_order_button)
        except Exception as e:
            # Check for error messages
            await self._check_for_order_errors()
            raise TicketMismatchError(
                "Order preview failed - no place order button found",
                operation="validate_order_preview",
            ) from e

        # Validate preview content TODO make this more rigid
        preview_text = await self.browser.get_page_content()

        if not (
            order.account_number.upper() in preview_text
            and order.symbol.upper() in preview_text
            and order.action.value.title() in preview_text
        ):
            raise TicketMismatchError(
                "Order preview does not match request",
                operation="validate_order_preview",
                context={"account_number": order.account_number, "symbol": order.symbol},
            )

    async def _check_for_order_errors(self) -> None:
        """Check for and handle order error dialogs.

        Looks for error dialog boxes and extracts error messages
        to provide specific error information.

        Raises:
            OrderRejectedError: If an order error dialog is found.
        """
        # Check for error dialog
        if await self.browser.is_visible(preview.ERROR_DIALOG):
            error_text = dialog_text_without_numbers(
                await self.browser.get_text(preview.ERROR_MESSAGE)
            )

            raise OrderRejectedError(
                f"Order error: {error_text}",
                reason=OrderRejection.OTHER,
                fidelity_message=error_text,
                operation="check_for_order_errors",
            )

    async def _execute_order(self) -> datetime:
        """Click Place Order and wait for Fidelity's confirmation.

        Returns:
            When the confirmation showed, in UTC.

        Raises:
            BrowserError: If browser operations fail.
        """
        # A wait cut short from here on would report an order Fidelity received as
        # failed, so the caller's timeouts can lengthen these waits but not shorten them.
        settings = self.browser.settings
        page_load_timeout_ms = max(settings.page_load_timeout_ms, DEFAULT_PAGE_LOAD_TIMEOUT_MS)
        element_timeout_ms = max(settings.element_timeout_ms, DEFAULT_ELEMENT_TIMEOUT_MS)

        # Click place order button
        await self.browser.click(preview.PLACE_ORDER_BUTTON, timeout_ms=element_timeout_ms)
        await self.browser.wait_for_loading(
            timeout_ms=page_load_timeout_ms, spinner_timeout_ms=element_timeout_ms
        )

        # Wait for order confirmation
        await self.browser.wait_for_selector(
            preview.SUCCESS_MESSAGE,
            timeout_ms=_CONFIRMATION_TIMEOUT_MS,
        )

        return datetime.now(UTC)

    async def _quote_token(self, symbol: str) -> str:
        """Fetch the CSRF token the trade ticket's quote request needs.

        Args:
            symbol: Symbol being quoted, for the error.

        Returns:
            The token from the trade ticket's container fragment.

        Raises:
            SessionExpiredError: If Fidelity sends the request to its login page.
            TradingPageChangedError: If the fragment holds no token.
            TradingError: If Fidelity answers with an HTTP error.
            BrowserError: If the request fails in the browser;
                BrowserTimeoutError when it times out.
        """
        response = await _page_fetch.fetch(
            self.browser, ticket.TRADE_CONTAINER_URL, headers={"accept": "*/*"}
        )
        _page_fetch.check_ok(response, error_class=TradingError, operation=_GET_CURRENT_PRICE)
        match = _CSURF_TOKEN.search(response.text)
        if not match:
            raise TradingPageChangedError(
                "The trade ticket's container has no CSURF_TOKEN",
                operation=_GET_CURRENT_PRICE,
                context={"symbol": symbol, "url": response.url, "csrf_token_missing": True},
            )
        return match.group(1)

    @trading_operation(_GET_CURRENT_PRICE)
    async def get_current_price(self, symbol: str) -> Decimal:
        """Get current stock price for given symbol.

        Asks Fidelity's quote service, as the trade ticket does, without
        opening the ticket or selecting an account.

        Args:
            symbol: Stock ticker symbol to quote.

        Returns:
            Current stock price as Decimal, with at least two decimal places.

        Raises:
            ValidationError: If the symbol is invalid.
            SessionExpiredError: If Fidelity sends the summary page it opens,
                or a request for the quote, to its login page.
            TradingPageChangedError: If the trade ticket holds no CSRF token, or
                the quote lacks a field pyfidelity reads.
            TradingError: If Fidelity returns an error, a quote for another
                symbol or no last price, or answers with an HTTP error or a body
                that is not JSON.
            BrowserError: If browser operations fail; BrowserTimeoutError when
                one times out.
        """
        symbol = validate_symbol(symbol)

        if not _page_fetch.same_origin(self.browser.url, ticket.TRADE_QUOTE_URL):
            await self.browser.goto(session.SUMMARY_URL)
            _page_fetch.check_signed_in(self.browser.url, operation=_GET_CURRENT_PRICE)

        token = await self._quote_token(symbol)
        response = await _page_fetch.fetch(
            self.browser,
            ticket.TRADE_QUOTE_URL,
            headers={
                "accept": "application/json",
                "content-type": "application/json",
                "x-csrf-token": token,
            },
            body=json.dumps({"symbols": symbol}),
        )
        quote = object_or_empty(
            _page_fetch.read_json(response, error_class=TradingError, operation=_GET_CURRENT_PRICE)
        )
        return _last_price(_quote_data(quote, symbol), symbol)
