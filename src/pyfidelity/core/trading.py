"""Trading module for Fidelity API.

Handles order placement, order management, and trading operations.
"""

import json
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from pyfidelity.config import config
from pyfidelity.core import _page_fetch
from pyfidelity.core.browser import AsyncBrowserManager
from pyfidelity.exceptions import TradingError, ValidationError, mask_account
from pyfidelity.models.order import Order, OrderAction, OrderType
from pyfidelity.utils._json_values import at_least_two_places, object_or_empty
from pyfidelity.utils.exception_handlers import browser_operation, trading_operation
from pyfidelity.utils.logging import get_logger
from pyfidelity.utils.validators import (
    validate_account_number,
    validate_order_action,
    validate_order_type,
    validate_price,
    validate_quantity,
    validate_symbol,
)

logger = get_logger(__name__)

# A limit price above this is entered with 2 decimals; at or below it, with 4.
MIN_TWO_DECIMAL_PRICE = 0.1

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
        QUOTE_DATA, or an empty object if the response has none.

    Raises:
        TradingError: If the response has no STATUS.ERROR_CODE (context:
            symbol); if Fidelity returned an error instead of a quote
            (context: error_code, error_text); or if the quote is for
            another symbol (context: quoted_symbol).
    """
    status = object_or_empty(quote.get("STATUS"))
    error_code = status.get("ERROR_CODE")
    if error_code is None:
        raise TradingError(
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
    if quoted_symbol != symbol:
        raise TradingError(
            f"Fidelity returned a quote for {quoted_symbol!r}",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol, "quoted_symbol": quoted_symbol},
        )
    return object_or_empty(quote.get("QUOTE_DATA"))


def _last_price(quote_data: dict[str, object], symbol: str) -> Decimal:
    """Read the last price from the QUOTE_DATA _quote_data() returns.

    Args:
        quote_data: The quote's QUOTE_DATA.
        symbol: The symbol requested, for the error.

    Returns:
        The last price as a finite Decimal with at least two decimal places.

    Raises:
        TradingError: If the quote has no finite last price (context:
            symbol, last_price).
    """
    last_price = quote_data.get("LAST_PRICE")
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
    execution. Provides comprehensive trading functionality including
    market and limit orders, extended hours trading, and penny stock handling.

    Args:
        browser_manager: AsyncBrowserManager instance for browser operations.

    Attributes:
        browser: Browser manager for trading page interactions

    Example:
        trading = AsyncTradingModule(browser_manager)
        order = Order(account_number="123456", symbol="AAPL", quantity=10, action=OrderAction.BUY)
        executed_order = await trading.place_order(order)
    """

    def __init__(self, browser_manager: AsyncBrowserManager):
        """Initialize the trading module.

        Args:
            browser_manager: AsyncBrowserManager instance for browser operations.
        """
        self.browser = browser_manager

    @trading_operation("place_order")
    async def place_order(self, order: Order) -> Order:
        """Place a trading order with comprehensive validation and execution.

        Handles complete order placement flow including validation, account selection,
        symbol lookup, order type configuration, preview validation, and execution.
        Automatically handles penny stocks, extended hours trading, and dry run simulation.

        Args:
            order: Order object containing all order parameters including account,
                  symbol, quantity, action, type, and optional configurations.

        Returns:
            Order object updated with execution details and timestamps.

        Raises:
            TradingError: If trading operation fails (invalid order, insufficient funds,
                restricted account, execution failure, etc), or the trade ticket doesn't
                list the account (`context["account_not_found"]`).
            ValidationError: If order parameters are invalid.
            BrowserError: If browser operations fail.
        """
        # Validate the order request
        self._validate_order_request(order)

        # Navigate to summary page
        await self.browser.goto(config.SUMMARY_URL)

        # Navigate to trading page
        await self.browser.goto(config.TRADE_URL)

        # Select account
        await self._select_account(order.account_number)

        # Enter symbol and get quote
        last_price = await self._enter_symbol_and_get_quote(order.symbol)

        # Check for penny stocks
        if last_price < Decimal("1.00") and order.order_type != OrderType.LIMIT:
            if not order.push_penny:
                raise TradingError(
                    "Order type cannot be MARKET for penny stocks. Set push_penny to True to automatically convert to LIMIT order.",
                    operation="place_order",
                    context={"symbol": order.symbol, "last_price": str(last_price)},
                )
            order.order_type = OrderType.LIMIT

            # Use different increments based on price level
            difference_price = Decimal("0.01") if last_price > Decimal("0.1") else Decimal("0.0001")

            if order.action == OrderAction.BUY:
                order.limit_price = last_price + difference_price
            else:
                # Ensure we don't go below minimum price
                order.limit_price = max(Decimal("0.0001"), last_price - difference_price)

        # Enable extended hours if requested
        if order.extended_hours:
            if order.order_type != OrderType.LIMIT:
                order.order_type = OrderType.LIMIT
                if order.action == OrderAction.BUY:
                    order.limit_price = last_price + Decimal("0.0001")
                else:
                    order.limit_price = last_price - Decimal("0.0001")
            await self._enable_extended_hours()

        # Detect which UI version Fidelity is serving and use appropriate methods
        if await self._is_new_ui():
            await self._set_order_action(order.action)
            await self._set_quantity(order.quantity)
            await self._set_order_type_and_price(
                order.order_type,
                order.limit_price if order.order_type == OrderType.LIMIT else None,
            )
        else:
            await self._old_set_order_action(order.action)
            await self._old_set_quantity(order.quantity)
            await self._old_set_order_type_and_price(
                order.order_type,
                order.limit_price if order.order_type == OrderType.LIMIT else None,
            )

        # Preview the order
        await self._preview_order()

        # Validate the preview
        await self._validate_order_preview(order)

        # Execute or simulate the order
        if not order.dry:
            await self._execute_order(order)
        else:
            # Simulate successful execution
            order.executed = True
            order.executed_at = datetime.now(UTC)

        return order

    def _validate_order_request(self, order: Order) -> None:
        """Validate order request parameters comprehensively.

        Performs complete validation of order parameters including account number,
        symbol format, quantity, action, order type, and limit price requirements.

        Args:
            order: Order object to validate.

        Raises:
            TradingError: If order configuration is invalid (e.g., limit order without price).
            ValidationError: If any order parameter is invalid (symbol format, quantity, etc).
        """
        # Validate not already executed
        if order.executed:
            raise ValidationError("Order already executed")

        # Validate account number
        order.account_number = validate_account_number(order.account_number)

        # Validate symbol
        order.symbol = validate_symbol(order.symbol)

        # Validate quantity
        order.quantity = validate_quantity(order.quantity)

        # Validate action
        order.action = validate_order_action(order.action)

        # Validate type
        order.order_type = validate_order_type(order.order_type)

        # Validate dry at runtime too: a truthy non-bool (e.g. "false") must not
        # reach a live order.
        if not isinstance(order.dry, bool):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(f"Invalid dry: {order.dry}")

        # Check limit price provided if type is limit order
        if order.order_type == OrderType.LIMIT:
            if order.limit_price is None or order.limit_price == 0:
                raise TradingError(
                    "Invalid order: limit_price must be set for limit orders",
                    operation="validate_order_request",
                    context={"invalid_order": True, "reason": "missing_limit_price"},
                )
            order.limit_price = validate_price(order.limit_price)

    async def _select_account(self, account_number: str) -> None:
        """Select the trading account from the trade ticket's account dropdown.

        Opens the dropdown and clicks the first visible option whose text contains
        the account number. If that option isn't showing, reloads the page, reopens
        the dropdown and waits for it once.

        Args:
            account_number: Account number to select for trading.

        Raises:
            TradingError: If the account's option doesn't appear after the reload.
            BrowserError: If browser operations fail.
        """
        options = config.SELECTORS["account_options"]

        for reloaded in (False, True):
            if reloaded:
                await self.browser.reload_page()
            await self.browser.click(config.SELECTORS["account_dropdown"])
            if await self._click_account_option(options, account_number, wait=reloaded):
                return

        raise TradingError(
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
            wait: Wait up to the element wait for the option to show; otherwise
                return False at once if it isn't showing.

        Returns:
            True if the option was clicked, False if it didn't show.

        Raises:
            BrowserError: If checking for the option or clicking it fails.
        """
        option = (await self.browser.locator(options)).filter(has_text=account_number).first
        if wait:
            try:
                await option.wait_for(timeout=config.timeouts.element_wait)
            except PlaywrightTimeoutError:
                return False
        elif not await option.is_visible():
            return False

        await option.click(timeout=config.timeouts.element_wait)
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
        await self.browser.click(config.SELECTORS["symbol_input"])
        await self.browser.fill(config.SELECTORS["symbol_input"], symbol)

        # Wait for autosuggest dropdown and click the exact symbol match
        await self.browser.wait_for_selector(config.SELECTORS["symbol_autosuggest"])
        exact_match_selector = f'.eq-ticket__type-ahead--result:has(.eq-ticket__type-ahead--symbol:text-is("{symbol.upper()}"))'
        await self.browser.click(exact_match_selector)

        # Wait for quote panel
        await self.browser.wait_for_selector(
            config.XPATH_SELECTORS["quote_panel"]
        )  # Sometimes shows Symbol not found even when symbol is real. retry process a second time if so. TODO

        # Get last price
        price_text = await self.browser.get_text(config.XPATH_SELECTORS["last_price"])
        return _parse_price(price_text)

    async def _enable_extended_hours(
        self,
    ) -> None:  # TODO fix this. not currently working. it doesn't detect it even when visible.
        """Enable extended hours trading if available.

        Checks for extended hours trading toggle and enables it if currently off.
        Extended hours trading allows orders outside normal market hours.
        """
        # Present, and currently off
        if await self.browser.is_visible(
            config.SELECTORS["extended_hours_trading"]
        ) and await self.browser.is_visible(config.SELECTORS["extended_hours_off"]):
            await self.browser.click(config.SELECTORS["extended_hours_off"])

    async def _is_new_ui(self) -> bool:
        """Detect whether Fidelity is serving the new segmented control UI or the old dropdown UI.

        Checks for the presence of the new segmented buy button to determine
        which UI version is active. Fidelity serves different UI versions to
        different users.

        Returns:
            True if the new segmented control UI is detected, False for old dropdown UI.
        """
        return await self.browser.is_visible(config.SELECTORS["action_buy"])

    async def _set_order_action(self, action: OrderAction) -> None:
        """Set the order action (buy/sell) in the trading interface.

        Clicks the appropriate action segment (buy or sell radio button).

        Args:
            action: OrderAction enum value (BUY or SELL).
        """
        if action == OrderAction.BUY:
            await self.browser.click(config.SELECTORS["action_buy"])
        else:
            await self.browser.click(config.SELECTORS["action_sell"])

    async def _old_set_order_action(self, action: OrderAction) -> None:
        """Set the order action (buy/sell) in the trading interface (old UI).

        Clicks action dropdown to open it, waits for option to appear,
        then selects the specified buy or sell action.

        Args:
            action: OrderAction enum value (BUY or SELL).
        """
        # Click action dropdown to open it
        await self.browser.click(config.SELECTORS["old_action_dropdown"])

        # Get the appropriate option selector
        if action == OrderAction.BUY:
            action_option = config.SELECTORS["old_action_buy"]
        else:
            action_option = config.SELECTORS["old_action_sell"]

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
        await self.browser.click(config.SELECTORS["quantity_container"])
        await self.browser.fill(config.SELECTORS["quantity_input"], quantity_str)

    async def _old_set_quantity(self, quantity: Decimal) -> None:
        """Set the order quantity in the trading interface (old UI).

        Clicks the quantity wrapper element to focus, then fills the input.

        Args:
            quantity: Number of shares to trade.
        """
        quantity_str = str(int(quantity)) if quantity % 1 == 0 else str(quantity)
        await self.browser.click(config.SELECTORS["old_quantity_container"])
        await self.browser.fill(config.SELECTORS["quantity_input"], quantity_str)

    async def _set_order_type_and_price(self, order_type: OrderType, price: Decimal | None) -> None:
        """Set the order type and limit price if applicable.

        Configures order type (market or limit) and sets limit price
        for limit orders with appropriate decimal formatting.

        Args:
            order_type: OrderType enum value (MARKET or LIMIT).
            price: Limit price for limit orders, None for market orders.

        Raises:
            TradingError: If order type is unknown or configuration is invalid.
        """
        if order_type == OrderType.LIMIT and price is not None:
            # Set limit order
            await self.browser.click(config.SELECTORS["order_type_limit"])

            # Set limit price
            formatted_price = f"{price:.2f}" if price > MIN_TWO_DECIMAL_PRICE else f"{price:.4f}"
            await self.browser.click(config.SELECTORS["limit_price_container"])
            await self.browser.fill(config.SELECTORS["limit_price_input"], formatted_price)

        elif order_type == OrderType.MARKET:
            # Set market order
            await self.browser.click(config.SELECTORS["order_type_market"])

        else:
            # Unknown order type
            raise TradingError(
                f"Unknown order type: {order_type}",
                operation="_set_order_type_and_price",
                context={"invalid_order": True, "order_type": str(order_type)},
            )

    async def _old_set_order_type_and_price(
        self, order_type: OrderType, price: Decimal | None
    ) -> None:
        """Set the order type and limit price if applicable.

        Configures order type (market or limit) and sets limit price
        for limit orders with appropriate decimal formatting.

        Args:
            order_type: OrderType enum value (MARKET or LIMIT).
            price: Limit price for limit orders, None for market orders.

        Raises:
            TradingError: If order type is unknown or configuration is invalid.
        """
        if order_type == OrderType.LIMIT and price is not None:
            # Set limit order
            await self.browser.click(config.SELECTORS["old_order_type_dropdown"])
            await self.browser.click(config.SELECTORS["old_limit_order_option"])

            # Set limit price
            limit_price_box = self.browser.get_by_text(config.SELECTORS["old_limit_price_text"])
            await limit_price_box.click()

            formatted_price = f"{price:.2f}" if price > MIN_TWO_DECIMAL_PRICE else f"{price:.4f}"

            await self.browser.fill(config.SELECTORS["old_limit_price_input"], formatted_price)

        elif order_type == OrderType.MARKET:
            # Set market order
            await self.browser.click(config.SELECTORS["old_order_type_dropdown"])
            await self.browser.click(config.SELECTORS["old_market_order_option"])

        else:
            # Unknown order type
            raise TradingError(
                f"Unknown order type: {order_type}",
                operation="_old_set_order_type_and_price",
                context={"invalid_order": True, "order_type": str(order_type)},
            )

    async def _preview_order(self) -> None:
        """Preview the order before execution.

        Clicks preview button and waits for order preview page to load
        with order details and validation results.
        """
        await self.browser.click(config.SELECTORS["preview_button"])
        await self.browser.wait_for_loading()

    async def _validate_order_preview(self, order: Order) -> None:
        """Validate the order preview matches the request and check for errors.

        Verifies that the preview page shows correct order details and
        checks for various error conditions that would prevent execution.

        Args:
            order: Original order object to validate against preview.

        Raises:
            TradingError: If account is restricted, has insufficient funds, preview validation fails, etc.
        """
        account = mask_account(order.account_number)

        # Check for foreign settlement fee
        if await self.browser.is_visible(config.SELECTORS["foreign_settlement_fee"]):
            raise TradingError(
                "Order aborted: foreign settlement fee detected",
                operation="place_order",
                context={
                    "foreign_settlement_fee": True,
                    "symbol": order.symbol,
                    "account_number": order.account_number,
                },
            )

        # Check for restricted account
        if await self.browser.is_visible(config.SELECTORS["account_restricted_error"]):
            raise TradingError(
                f"Order preview validation failed: account {account} is restricted",
                operation="validate_order_preview",
                context={
                    "account_restricted": True,
                    "account_number": order.account_number,
                },
            )

        if await self.browser.is_visible(config.SELECTORS["insufficient_funds_error"]):
            raise TradingError(
                f"Order preview validation failed: account {account} has insufficient funds",
                operation="validate_order_preview",
                context={
                    "insufficient_funds": True,
                    "account_number": order.account_number,
                },
            )

        if await self.browser.is_visible(config.SELECTORS["position_not_owned_error"]):
            raise TradingError(
                f"Order preview validation failed: account {account} does not own position",
                operation="validate_order_preview",
                context={
                    "position_not_owned": True,
                    "account_number": order.account_number,
                    "symbol": order.symbol,
                },
            )

        if await self.browser.is_visible(config.SELECTORS["conflicting_order_error"]):
            raise TradingError(
                f"Order preview validation failed: account {account} has a conflicting order",
                operation="validate_order_preview",
                context={
                    "conflicting_order": True,
                    "account_number": order.account_number,
                },
            )

        # Check for place order button (indicates successful preview)
        place_order_button = config.SELECTORS["place_order_button"]

        try:
            await self.browser.wait_for_selector(place_order_button)
        except Exception as e:
            # Check for error messages
            await self._check_for_order_errors()
            raise TradingError(
                "Order preview failed - no place order button found",
                operation="validate_order_preview",
                context={"order_execution_error": True},
            ) from e

        # Validate preview content TODO make this more rigid
        preview_text = await self.browser.get_page_content()

        if not (
            order.account_number.upper() in preview_text
            and order.symbol.upper() in preview_text
            and order.action.value.title() in preview_text
        ):
            raise TradingError(
                "Order preview does not match request",
                operation="validate_order_preview",
                context={
                    "order_execution_error": True,
                    "account_number": order.account_number,
                    "symbol": order.symbol,
                },
            )

    async def _check_for_order_errors(self) -> None:
        """Check for and handle order error dialogs.

        Looks for error dialog boxes and extracts error messages
        to provide specific error information.

        Raises:
            TradingError: If order error dialog is found with error details.
        """
        # Check for error dialog
        if await self.browser.is_visible(config.SELECTORS["error_dialog"]):
            error_text = await self.browser.get_text(config.SELECTORS["error_message"])

            raise TradingError(
                f"Order error: {error_text}",
                operation="check_for_order_errors",
                context={"invalid_order": True, "error_text": error_text},
            )

    async def _execute_order(self, order: Order) -> None:
        """Execute the order and update order status.

        Clicks place order button, waits for execution confirmation,
        and updates the order object with execution timestamp.

        Args:
            order: Order object to update with execution details.

        Raises:
            BrowserError: If browser operations fail.
        """
        # Click place order button
        await self.browser.click(config.SELECTORS["place_order_button"])
        await self.browser.wait_for_loading()

        # Wait for order confirmation
        await self.browser.wait_for_selector(
            config.SELECTORS["success_message"],
            timeout_ms=config.timeouts.trade_execution,
        )

        order.executed = True
        order.executed_at = datetime.now(UTC)

    async def _quote_token(self, symbol: str) -> str:
        """Fetch the CSRF token the trade ticket's quote request needs.

        Args:
            symbol: Symbol being quoted, for the error.

        Returns:
            The token from the trade ticket's container fragment.

        Raises:
            AuthenticationError: If Fidelity sends the request to its login page.
            TradingError: If Fidelity answers with an HTTP error (context:
                status_code, url) or the fragment holds no token (context:
                csurf_token_missing).
            BrowserError: If the request fails or times out in the browser.
        """
        response = await _page_fetch.fetch(
            self.browser, config.TRADE_CONTAINER_URL, headers={"accept": "*/*"}
        )
        _page_fetch.check_ok(response, error_class=TradingError, operation=_GET_CURRENT_PRICE)
        match = _CSURF_TOKEN.search(response.text)
        if not match:
            raise TradingError(
                "The trade ticket's container has no CSURF_TOKEN",
                operation=_GET_CURRENT_PRICE,
                context={"symbol": symbol, "url": response.url, "csurf_token_missing": True},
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
            AuthenticationError: If Fidelity sends the summary page it opens,
                or a request for the quote, to its login page (context:
                session_validation_error).
            TradingError: If unable to get a quote for the symbol (context:
                symbol, with error_code and error_text when Fidelity returns
                an error, quoted_symbol when the quote is for another symbol,
                last_price when it has no last price, or csurf_token_missing
                when the trade ticket holds no token), or if Fidelity answers
                with an HTTP error or a body that is not JSON (context:
                status_code, url, and content_type for a body that is not
                JSON).
            BrowserError: If browser operations fail, including when a request
                times out.
        """
        symbol = validate_symbol(symbol)

        if not _page_fetch.same_origin(self.browser.url, config.TRADE_QUOTE_URL):
            await self.browser.goto(config.SUMMARY_URL)
            _page_fetch.check_signed_in(self.browser.url, operation=_GET_CURRENT_PRICE)

        token = await self._quote_token(symbol)
        response = await _page_fetch.fetch(
            self.browser,
            config.TRADE_QUOTE_URL,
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
