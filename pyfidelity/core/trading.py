"""
Trading module for Fidelity API.

Handles order placement, order management, and trading operations.
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from .browser import AsyncBrowserManager
from ..config import config
from ..exceptions import (
    AccountRestrictedError,
    ConflictingOrderError,
    InsufficientFundsError,
    InvalidOrderError,
    OrderExecutionError,
    PositionNotOwnedError,
    TradingError,
    ValidationError,
)
from ..models.order import Order, OrderAction, OrderType
from ..utils.logging import get_logger
from ..utils.validators import (
    validate_account_number,
    validate_order_action,
    validate_order_type,
    validate_price,
    validate_quantity,
    validate_symbol,
)

logger = get_logger(__name__)


class AsyncTradingModule:
    """
    Async trading module for Fidelity trading operations.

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
        """
        Initialize the trading module.

        Args:
            browser_manager: AsyncBrowserManager instance for browser operations.
        """
        self.browser = browser_manager

    async def place_order(self, order: Order) -> Order:
        """
        Place a trading order with comprehensive validation and execution.

        Handles complete order placement flow including validation, account selection,
        symbol lookup, order type configuration, preview validation, and execution.
        Automatically handles penny stocks, extended hours trading, and dry run simulation.

        Args:
            order: Order object containing all order parameters including account,
                  symbol, quantity, action, type, and optional configurations.

        Returns:
            Order object updated with execution details and timestamps.

        Raises:
            ValidationError: If order parameters are invalid.
            AccountRestrictedError: If account is restricted from trading.
            InsufficientFundsError: If account has insufficient funds.
            PositionNotOwnedError: If trying to sell unowned position.
            ConflictingOrderError: If conflicting order exists.
            InvalidOrderError: If order configuration is invalid.
            OrderExecutionError: If order execution fails.
            TradingError: For other trading-related errors.
            BrowserError: If browser operations fail.
            playwright.async_api.TimeoutError: If browser operations time out.
        """
        # Validate the order request
        self._validate_order_request(order)

        # Navigate to summary page
        await self.browser.goto(config.SUMMARY_URL)
        await self.browser.wait_for_loading()

        # Navigate to trading page
        await self.browser.goto(config.TRADE_URL)
        await self.browser.wait_for_loading()

        # Select account
        await self._select_account(order.account_number)

        # Enter symbol and get quote
        last_price = await self._enter_symbol_and_get_quote(order.symbol)

        # Check for penny stocks
        if last_price < Decimal("1.00") and order.order_type != OrderType.LIMIT:
            if not order.push_penny:
                raise TradingError(
                    "Order type cannot be MARKET for penny stocks. Set push_penny to True to automatically convert to LIMIT order."
                )
            order.order_type = OrderType.LIMIT

            # Use different increments based on price level
            difference_price = (
                Decimal("0.01") if last_price > Decimal("0.1") else Decimal("0.0001")
            )

            if order.action == OrderAction.BUY:
                order.limit_price = last_price + difference_price
            else:
                # Ensure we don't go below minimum price
                order.limit_price = max(
                    Decimal("0.0001"), last_price - difference_price
                )

        # Enable extended hours if requested
        if order.extended_hours:
            if order.order_type != OrderType.LIMIT:
                order.order_type = OrderType.LIMIT
                if order.action == OrderAction.BUY:
                    order.limit_price = last_price + Decimal("0.0001")
                else:
                    order.limit_price = last_price - Decimal("0.0001")
            await self._enable_extended_hours()

        # Set order action (buy/sell)
        await self._set_order_action(order.action)

        # Set quantity
        await self._set_quantity(order.quantity)

        # Set order type and price
        await self._set_order_type_and_price(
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
            order.executed_at = datetime.now(timezone.utc)

        return order

    def _validate_order_request(self, order: Order) -> None:
        """
        Validate order request parameters comprehensively.

        Performs complete validation of order parameters including account number,
        symbol format, quantity, action, order type, and limit price requirements.

        Args:
            order: Order object to validate.

        Raises:
            ValidationError: If any order parameter is invalid.
            InvalidOrderError: If order configuration is inconsistent.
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

        # Validate dry
        if not isinstance(order.dry, bool):
            raise ValidationError(f"Invalid dry: {order.dry}")

        # Check limit price provided if type is limit order
        if order.order_type == OrderType.LIMIT:
            if order.limit_price is None or order.limit_price == 0:
                raise InvalidOrderError(
                    "Invalid order: limit_price must be set for limit orders"
                )
            order.limit_price = validate_price(order.limit_price)

    async def _select_account(self, account_number: str) -> None:
        """
        Select the trading account from dropdown.

        Clicks account dropdown and selects the specified account.
        Includes retry logic if account option is not immediately visible.

        Args:
            account_number: Account number to select for trading.
        """
        # Click account dropdown
        await self.browser.click(config.SELECTORS["account_dropdown"])

        # Check account option appears
        account_option = config.get_account_option_selector(account_number)
        if not self.browser.is_visible(account_option):
            await self.browser.reload_page()
            await self.browser.click(config.SELECTORS["account_dropdown"])

        # Select the account
        await self.browser.click(account_option)

    async def _enter_symbol_and_get_quote(self, symbol: str) -> Decimal:
        """
        Enter stock symbol and retrieve current market quote.

        Fills symbol input field, triggers quote lookup, and extracts
        the current last price from the quote panel.

        Args:
            symbol: Stock ticker symbol to quote.

        Returns:
            Current last price as Decimal.

        Raises:
            TradingError: If symbol is not found or quote cannot be retrieved.
            playwright.async_api.TimeoutError: If browser operations time out.
            ValueError: If price conversion to Decimal fails.
        """
        # Enter symbol
        await self.browser.click(config.SELECTORS["symbol_input"])
        await self.browser.fill(config.SELECTORS["symbol_input"], symbol)
        await self.browser.press_key("Enter")

        # Wait for quote panel
        await self.browser.wait_for_selector(
            config.XPATH_SELECTORS["quote_panel"]
        )  # Sometimes shows Symbol not found even when symbol is real. retry process a second time if so. TODO

        # Get last price
        price_text = await self.browser.get_text(config.XPATH_SELECTORS["last_price"])
        price_clean = price_text.replace("$", "").replace(",", "").strip()
        last_price = Decimal(price_clean)
        return last_price

    async def _enable_extended_hours(
        self,
    ) -> (
        None
    ):  # TODO fix this. not currently working. it doesn't detect it even when visible.
        """
        Enable extended hours trading if available.

        Checks for extended hours trading toggle and enables it if currently off.
        Extended hours trading allows orders outside normal market hours.
        """
        if await self.browser.is_visible(config.SELECTORS["extended_hours_trading"]):
            # Check if it's currently off
            if await self.browser.is_visible(config.SELECTORS["extended_hours_off"]):
                await self.browser.click(config.SELECTORS["extended_hours_off"])

    async def _set_order_action(self, action: OrderAction) -> None:
        """
        Set the order action (buy/sell) in the trading interface.

        Clicks action dropdown and selects the specified buy or sell action.

        Args:
            action: OrderAction enum value (BUY or SELL).
        """
        await self.browser.click(config.SELECTORS["action_dropdown"])
        action_option = config.get_action_option_selector(action.value)
        await self.browser.wait_for_selector(action_option)
        await self.browser.click(action_option)

    async def _set_quantity(self, quantity: Decimal) -> None:
        """
        Set the order quantity in the trading interface.

        Clicks quantity field and enters the specified number of shares.

        Args:
            quantity: Number of shares to trade.
        """
        # Click quantity field
        await self.browser.click(config.SELECTORS["quantity_input"])

        # Fill quantity
        quantity_str = (
            str(int(quantity)) if quantity % 1 == 0 else str(quantity)
        )  # might be pointless distinction
        await self.browser.fill(config.SELECTORS["quantity_text"], quantity_str)

    async def _set_order_type_and_price(
        self, order_type: OrderType, price: Optional[Decimal]
    ) -> None:
        """
        Set the order type and limit price if applicable.

        Configures order type (market or limit) and sets limit price
        for limit orders with appropriate decimal formatting.

        Args:
            order_type: OrderType enum value (MARKET or LIMIT).
            price: Limit price for limit orders, None for market orders.

        Raises:
            InvalidOrderError: If order type is unknown or price is invalid.
        """
        if order_type == OrderType.LIMIT and price is not None:
            # Set limit order
            await self.browser.click(config.SELECTORS["order_type_dropdown"])
            await self.browser.click(config.SELECTORS["limit_order_option"])

            # Set limit price
            limit_price_box = self.browser.get_by_text(
                config.SELECTORS["limit_price_text"]
            )
            await limit_price_box.click()

            formatted_price = f"{price:.2f}" if price > 0.1 else f"{price:.4f}"

            await self.browser.fill(
                config.SELECTORS["limit_price_input"], formatted_price
            )

        elif order_type == OrderType.MARKET:
            # Set market order
            await self.browser.click(config.SELECTORS["order_type_dropdown"])
            await self.browser.click(config.SELECTORS["market_order_option"])

        else:
            # Unknown order type
            raise InvalidOrderError(f"Unknown order type: {order_type}")

    async def _preview_order(self) -> None:
        """
        Preview the order before execution.

        Clicks preview button and waits for order preview page to load
        with order details and validation results.
        """
        await self.browser.click(config.SELECTORS["preview_button"])
        await self.browser.wait_for_loading()

    async def _validate_order_preview(self, order: Order) -> None:
        """
        Validate the order preview matches the request and check for errors.

        Verifies that the preview page shows correct order details and
        checks for various error conditions that would prevent execution.

        Args:
            order: Original order object to validate against preview.

        Raises:
            AccountRestrictedError: If account is restricted from trading.
            InsufficientFundsError: If account has insufficient funds.
            PositionNotOwnedError: If trying to sell unowned position.
            ConflictingOrderError: If conflicting order exists.
            OrderExecutionError: If preview validation fails.
        """

        # Check for restricted account
        if await self.browser.is_visible(config.SELECTORS["account_restricted_error"]):
            raise AccountRestrictedError(
                f"Order preview validation failed: account {order.account_number} is restricted"
            )

        if await self.browser.is_visible(config.SELECTORS["insufficient_funds_error"]):
            raise InsufficientFundsError(
                f"Order preview validation failed: account {order.account_number} has insufficient funds"
            )

        if await self.browser.is_visible(config.SELECTORS["position_not_owned_error"]):
            raise PositionNotOwnedError(
                f"Order preview validation failed: account {order.account_number} does not own position"
            )

        if await self.browser.is_visible(config.SELECTORS["conflicting_order_error"]):
            raise ConflictingOrderError(
                f"Order preview validation failed: account {order.account_number} has a conflicting order"
            )

        # Check for place order button (indicates successful preview)
        place_order_button = config.SELECTORS["place_order_button"]

        try:
            await self.browser.wait_for_selector(place_order_button)
        except Exception:
            # Check for error messages
            await self._check_for_order_errors()
            raise OrderExecutionError(
                "Order preview failed - no place order button found"
            )

        # Validate preview content TODO make this more rigid
        preview_text = await self.browser.get_page_content()

        if not (
            order.account_number.upper() in preview_text
            and order.symbol.upper() in preview_text
            and order.action.value.title() in preview_text
        ):
            raise OrderExecutionError("Order preview does not match request")

    async def _check_for_order_errors(self) -> None:
        """
        Check for and handle order error dialogs.

        Looks for error dialog boxes and extracts error messages
        to provide specific error information.

        Raises:
            InvalidOrderError: If order error dialog is found with error details.
        """
        # Check for error dialog
        if await self.browser.is_visible(config.SELECTORS["error_dialog"]):
            error_text = await self.browser.get_text(config.SELECTORS["error_message"])

            raise InvalidOrderError(f"Order error: {error_text}")

    async def _execute_order(self, order: Order) -> None:
        """
        Execute the order and update order status.

        Clicks place order button, waits for execution confirmation,
        and updates the order object with execution timestamp.

        Args:
            order: Order object to update with execution details.

        Raises:
            OrderExecutionError: If order execution fails or times out.
        """
        # Click place order button
        await self.browser.click(config.SELECTORS["place_order_button"])
        await self.browser.wait_for_loading()

        # Wait for order confirmation
        await self.browser.wait_for_selector(
            config.SELECTORS["success_message"],
            timeout=config.timeouts.trade_execution,
        )

        order.executed = True
        order.executed_at = datetime.now(timezone.utc)

    async def get_current_price(self, symbol: str, account_number: str) -> Decimal:
        """
        Get current stock price for given symbol.

        Navigates to trading page, selects account, enters symbol,
        and retrieves the current market price quote.

        Args:
            symbol: Stock ticker symbol to quote.
            account_number: Account number to use for quote lookup.

        Returns:
            Current stock price as Decimal.

        Raises:
            ValidationError: If symbol or account number is invalid.
            TradingError: If unable to get quote for symbol.
            BrowserError: If browser operations fail.
            playwright.async_api.TimeoutError: If browser operations time out.
            ValueError: If price conversion to Decimal fails.
        """
        # Validate account and symbol
        account_number = validate_account_number(account_number)
        symbol = validate_symbol(symbol)

        # Navigate to summary page
        await self.browser.goto(config.SUMMARY_URL)
        await self.browser.wait_for_loading()

        # Navigate to trading page
        await self.browser.goto(config.TRADE_URL)
        await self.browser.wait_for_loading()

        # Select account
        await self._select_account(account_number)

        # Enter symbol and get quote
        last_price = await self._enter_symbol_and_get_quote(symbol)

        return last_price
