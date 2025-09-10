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
            if order.limit_price is None or order.limit_price == 0:
                raise InvalidOrderError("Invalid order: limit_price must be set for limit orders")
            order.limit_price = validate_price(order.limit_price)

    async def _select_account(self, account_number: str) -> None:
        """Select the trading account."""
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
        """Enter symbol and get current quote."""
        # Enter symbol
        await self.browser.click(config.SELECTORS["symbol_input"])
        await self.browser.fill(config.SELECTORS["symbol_input"], symbol)
        await self.browser.press_key("Enter")

        # Wait for quote panel
        await self.browser.wait_for_selector(config.XPATH_SELECTORS["quote_panel"]) # Sometimes shows Symbol not found even when symbol is real. retry process a second time if so. TODO

        # Get last price
        price_text = await self.browser.get_text(
            config.XPATH_SELECTORS["last_price"]
        )
        price_clean = price_text.replace("$", "").replace(",", "").strip()
        last_price = Decimal(price_clean)
        return last_price

    async def _enable_extended_hours(self) -> None: # TODO fix this. not currently working. it doesn't detect it even when visible.
        """Enable extended hours trading if available."""
        if await self.browser.is_visible(config.SELECTORS["extended_hours_trading"]):
            # Check if it's currently off
            if await self.browser.is_visible(config.SELECTORS["extended_hours_off"]):
                await self.browser.click(config.SELECTORS["extended_hours_off"])

    async def _set_order_action(self, action: OrderAction) -> None:
        """Set the order action (buy/sell)."""
        await self.browser.click(config.SELECTORS["action_dropdown"])
        action_option = config.get_action_option_selector(action.value)
        await self.browser.wait_for_selector(action_option)
        await self.browser.click(action_option)

    async def _set_quantity(self, quantity: Decimal) -> None:
        """Set the order quantity."""
        # Click quantity field
        await self.browser.click(config.SELECTORS["quantity_input"])

        # Fill quantity
        quantity_str = str(int(quantity)) if quantity % 1 == 0 else str(quantity) # might be pointless distinction
        await self.browser.fill(config.SELECTORS["quantity_text"], quantity_str)

    async def _set_order_type_and_price(
        self, order_type: OrderType, price: Optional[Decimal]
    ) -> None:
        """Set the order type and price if applicable."""
        if order_type == OrderType.LIMIT and price is not None:
            # Set limit order
            await self.browser.click(config.SELECTORS["order_type_dropdown"])
            await self.browser.click(config.SELECTORS["limit_order_option"])

            # Set limit price
            limit_price_box = self.browser.get_by_text(config.SELECTORS["limit_price_text"])
            await limit_price_box.click()

            formatted_price = f"{price:.2f}" if price > 0.1 else f"{price:.4f}"

            await self.browser.fill(config.SELECTORS["limit_price_input"], formatted_price)

        elif order_type == OrderType.MARKET:
            # Set market order
            await self.browser.click(config.SELECTORS["order_type_dropdown"])
            await self.browser.click(config.SELECTORS["market_order_option"])
        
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
        if await self.browser.is_visible(config.SELECTORS["account_restricted_error"]):
            raise AccountRestrictedError(f"Order preview validation failed: account {order.account_number} is restricted")

        if await self.browser.is_visible(config.SELECTORS["insufficient_funds_error"]):
            raise InsufficientFundsError(f"Order preview validation failed: account {order.account_number} has insufficient funds")
        
        if await self.browser.is_visible(config.SELECTORS["position_not_owned_error"]):
            raise PositionNotOwnedError(f"Order preview validation failed: account {order.account_number} does not own position")
        
        if await self.browser.is_visible(config.SELECTORS["conflicting_order_error"]):
            raise ConflictingOrderError(f"Order preview validation failed: account {order.account_number} has a conflicting order")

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
        """Check for and handle order errors."""
        # Check for error dialog
        if await self.browser.is_visible(config.SELECTORS["error_dialog"]):
            error_text = await self.browser.get_text(
                config.SELECTORS["error_message"]
            )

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
