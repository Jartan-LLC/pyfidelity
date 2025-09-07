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
    InsufficientFundsError,
    InvalidOrderError,
    NotEnoughFundsError,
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
    """Async trading module for Fidelity API operations."""

    def __init__(self, browser_manager: AsyncBrowserManager):
        self.browser = browser_manager
    
    async def place_order(self, order: Order) -> Order:
        """
        Place a trading order.

        Args:
            order: Order with all parameters

        Returns:
            Order object with execution details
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
                raise TradingError("Order type cannot be MARKET for penny stocks. Set push_penny to True to automatically convert to LIMIT order.")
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

        # Set order action (buy/sell)
        await self._set_order_action(order.action)

        # Set quantity
        await self._set_quantity(order.quantity)

        # Set order type and price
        await self._set_order_type_and_price(
            order.order_type, order.limit_price if order.order_type == OrderType.LIMIT else None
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
        """Validate order request parameters."""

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
            order.limit_price = validate_price(order.limit_price)

    async def _select_account(self, account_number: str) -> None:
        """Select the trading account."""
        # Click account dropdown
        await self.browser.click(config.SELECTORS["account_dropdown"])

        # Check if account is visible, reload if not
        account_option = f'[role="option"]:has-text("{account_number.upper()}")'
        if not await self.browser.is_visible(account_option):
            await self.browser.page.reload()
            await self.browser.click(config.SELECTORS["account_dropdown"])

        # Select the account
        await self.browser.click(account_option)
        logger.debug(f"Selected account: {account_number}")

    async def _enter_symbol_and_get_quote(self, symbol: str) -> Optional[Decimal]:
        """Enter symbol and get current quote."""
        try:
            # Enter symbol
            symbol_input = self.browser.page.locator(config.SELECTORS["symbol_input"])
            await self.browser.click(config.SELECTORS["symbol_input"])
            await self.browser.fill(config.SELECTORS["symbol_input"], symbol)
            await self.browser.page.keyboard.press("Enter")

            # Wait for quote panel
            await self.browser.wait_for_selector(
                config.XPATH_SELECTORS["quote_panel"], timeout=5000
            )

            # Get last price
            try:
                price_text = await self.browser.get_text(
                    config.XPATH_SELECTORS["last_price"]
                )
                price_clean = price_text.replace("$", "").replace(",", "").strip()
                last_price = Decimal(price_clean)
                logger.debug(f"Got quote for {symbol}: ${last_price}")
                return last_price
            except Exception:
                logger.warning(f"Could not get quote for {symbol}")
                return None

        except Exception as e:
            raise TradingError(f"Failed to get quote for {symbol}: {e}") from e

    async def _enable_extended_hours(self) -> None:
        """Enable extended hours trading if available."""
        extended_hours_selector = 'text="Extended hours trading"'
        if await self.browser.is_visible(extended_hours_selector):
            # Check if it's currently off
            if await self.browser.is_visible(
                'text="Extended hours trading: OffUntil 8:00 PM ET"'
            ):
                await self.browser.click(
                    'text="Extended hours trading: OffUntil 8:00 PM ET"'
                )

    async def _set_order_action(self, action: OrderAction) -> None:
        """Set the order action (buy/sell)."""
        await self.browser.click(config.SELECTORS["action_dropdown"])
        action_option = f'[role="option"]:has-text("{action.value.title()}")'
        await self.browser.wait_for_selector(action_option) # This line is not working
        await self.browser.click(action_option)

    async def _set_quantity(self, quantity: Decimal) -> None:
        """Set the order quantity."""
        # Click quantity field
        await self.browser.click(config.SELECTORS["quantity_input"])

        # Fill quantity
        quantity_str = str(int(quantity)) if quantity % 1 == 0 else str(quantity) # might be pointless distinction
        await self.browser.fill('text="Quantity"', quantity_str)

    async def _set_order_type_and_price(
        self, order_type: OrderType, price: Optional[Decimal]
    ) -> None:
        """Set the order type and price if applicable."""
        if order_type == OrderType.LIMIT and price is not None:
            # Set limit order
            await self.browser.click(config.SELECTORS["order_type_dropdown"])
            await self.browser.click('[role="option"]:has-text("Limit")')

            # Set limit price
            await self.browser.page.get_by_text("Limit price").click()

            formatted_price = f"{price:.2f}" if price > 0.1 else f"{price:.4f}"

            await self.browser.page.get_by_label("Limit price").fill(formatted_price)

        elif order_type == OrderType.MARKET:
            # Set market order
            await self.browser.click(config.SELECTORS["order_type_dropdown"])
            await self.browser.click('[role="option"]:has-text("Market")')
        
        else:
            # Unknown order type
            raise InvalidOrderError(f"Unknown order type: {order_type}")

    async def _preview_order(self) -> None:
        """Preview the order."""
        await self.browser.click(config.SELECTORS["preview_button"])
        await self.browser.wait_for_loading()

    async def _validate_order_preview(self, order: Order) -> None:
        """Validate the order preview matches our request."""

        # Check for restricted account
        if await self.browser.is_visible(':has-text("The account specified in this order is restricted.")'):
            raise AccountRestrictedError(f"Order preview validation failed: account {order.account_number} is restricted")

        if await self.browser.is_visible(':has-text("The Estimated Order Value for this order exceeds your")'):
            raise NotEnoughFundsError(f"Order preview validation failed: account {order.account_number} has insufficient funds")
        
        if await self.browser.is_visible(':has-text("was not found in cash in account")'):
            raise PositionNotOwnedError(f"Order preview validation failed: account {order.account_number} does not own position")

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
        preview_text = await self.browser.page.content()

        if not (
            order.account_number.upper() in preview_text
            and order.symbol.upper() in preview_text
            and order.action.value.title() in preview_text
        ):
            raise OrderExecutionError("Order preview does not match request")


    async def _check_for_order_errors(self) -> None:
        """Check for and handle order errors."""
        # Check for error dialog
        if await self.browser.is_visible(config.SELECTORS["error_dialog"]):
            error_text = await self.browser.get_text(
                config.SELECTORS["error_message"]
            )

            # Close error dialog
            await self.browser.click('button:has-text("Close dialog")')

            # Determine error type
            error_lower = error_text.lower()
            if "insufficient" in error_lower or "funds" in error_lower:
                raise InsufficientFundsError(f"Insufficient funds: {error_text}")
            else:
                raise InvalidOrderError(f"Order error: {error_text}")

    async def _execute_order(self, order: Order) -> None:
        """Execute the order."""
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

        Args:
            symbol: Stock ticker symbol
            account_number: The account to search with

        Returns:
            Current stock price as Decimal

        Raises:
            TradingError: If unable to get quote for symbol
            ValidationError: If symbol is invalid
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
