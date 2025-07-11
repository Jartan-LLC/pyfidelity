"""
Trading module for Fidelity API.

Handles order placement, order management, and trading operations.
"""

import asyncio
from typing import Optional, Union, List
from decimal import Decimal
from datetime import datetime

from ..config import config
from ..exceptions import (
    TradingError,
    InsufficientFundsError,
    InvalidOrderError,
    OrderExecutionError,
    ValidationError,
    BrowserError
)
from ..models.order import Order, OrderRequest, OrderAction, OrderType, OrderStatus, TimeInForce
from ..utils.logging import get_logger
from ..utils.validators import validate_symbol, validate_account_number, validate_quantity, validate_price
from ..utils.retry import retry_with_backoff
from .browser import AsyncBrowserManager, SyncBrowserManager

logger = get_logger(__name__)


class BaseTradingModule:
    """Base trading module with common functionality."""
    
    def __init__(self, browser_manager: Union[AsyncBrowserManager, SyncBrowserManager]):
        self.browser = browser_manager
    
    def _validate_order_request(self, order_request: OrderRequest) -> None:
        """Validate order request parameters."""
        try:
            # Validate symbol
            validate_symbol(order_request.symbol)
            
            # Validate account number
            validate_account_number(order_request.account_number)
            
            # Validate quantity
            validate_quantity(order_request.quantity)
            
            # Validate prices if provided
            if order_request.limit_price is not None:
                validate_price(order_request.limit_price)
            
            if order_request.stop_price is not None:
                validate_price(order_request.stop_price)
                
        except ValidationError as e:
            raise InvalidOrderError(f"Invalid order parameters: {e}") from e
    
    def _determine_order_type_and_price(
        self, 
        order_request: OrderRequest, 
        last_price: Optional[Decimal],
        extended_hours: bool = False
    ) -> tuple:
        """Determine the appropriate order type and price based on conditions."""
        
        # If limit price is explicitly provided, use limit order
        if order_request.limit_price is not None:
            return OrderType.LIMIT, order_request.limit_price
        
        # If stop price is provided, use stop order
        if order_request.stop_price is not None:
            return OrderType.STOP, order_request.stop_price
        
        # For extended hours or penny stocks, use limit order
        if extended_hours or (last_price and last_price < Decimal('1.00')):
            if last_price:
                # Add/subtract small amount for better execution
                if order_request.action == OrderAction.BUY:
                    limit_price = last_price + Decimal('0.01')
                else:
                    limit_price = last_price - Decimal('0.01')
                
                # Ensure minimum precision
                if last_price <= Decimal('0.10'):
                    limit_price = last_price + (Decimal('0.0001') if order_request.action == OrderAction.BUY else -Decimal('0.0001'))
                
                return OrderType.LIMIT, limit_price
        
        # Default to market order
        return OrderType.MARKET, None


class AsyncTradingModule(BaseTradingModule):
    """Async trading module."""
    
    def __init__(self, browser_manager: AsyncBrowserManager):
        super().__init__(browser_manager)
    
    @retry_with_backoff(max_attempts=2)
    async def place_order(self, order_request: OrderRequest) -> Order:
        """
        Place a trading order.
        
        Args:
            order_request: Order request with all parameters
            
        Returns:
            Order object with execution details
            
        Raises:
            InvalidOrderError: If order parameters are invalid
            InsufficientFundsError: If insufficient funds
            OrderExecutionError: If order execution fails
            TradingError: For other trading-related errors
        """
        # Validate the order request
        self._validate_order_request(order_request)
        
        logger.info(f"Placing {order_request.action.value} order for {order_request.quantity} shares of {order_request.symbol}")
        
        try:
            # Navigate to trading page
            await self.browser.goto(config.TRADE_URL)
            
            # Select account
            await self._select_account(order_request.account_number)
            
            # Enter symbol and get quote
            last_price = await self._enter_symbol_and_get_quote(order_request.symbol)
            
            # Determine order type and price
            order_type, calculated_price = self._determine_order_type_and_price(
                order_request, last_price, order_request.extended_hours
            )
            
            # Enable extended hours if requested
            if order_request.extended_hours:
                await self._enable_extended_hours()
            
            # Set order action (buy/sell)
            await self._set_order_action(order_request.action)
            
            # Set quantity
            await self._set_quantity(order_request.quantity)
            
            # Set order type and price
            await self._set_order_type_and_price(order_type, calculated_price or order_request.limit_price)
            
            # Preview the order
            await self._preview_order()
            
            # Validate the preview
            await self._validate_order_preview(order_request, order_type)
            
            # Create order object
            order = Order(
                symbol=order_request.symbol,
                quantity=order_request.quantity,
                action=order_request.action,
                order_type=order_type,
                account_number=order_request.account_number,
                limit_price=calculated_price or order_request.limit_price,
                stop_price=order_request.stop_price,
                time_in_force=order_request.time_in_force,
                extended_hours=order_request.extended_hours,
                status=OrderStatus.PENDING,
                created_at=datetime.now()
            )
            
            # Execute or simulate the order
            if not order_request.dry_run:
                await self._execute_order(order)
            else:
                logger.info("Dry run - order not executed")
                order.status = OrderStatus.FILLED  # Simulate successful execution
            
            return order
            
        except (BrowserError, ValidationError) as e:
            logger.error(f"Order placement failed: {e}")
            raise TradingError(f"Failed to place order: {e}") from e
    
    async def _select_account(self, account_number: str) -> None:
        """Select the trading account."""
        try:
            # Click account dropdown
            await self.browser.click(config.SELECTORS["account_dropdown"])
            
            # Check if account is visible, reload if not
            account_option = f'[role="option"]:has-text("{account_number.upper()}")'
            if not await self.browser.is_visible(account_option):
                logger.debug("Account not visible, reloading page")
                await self.browser.page.reload()
                await self.browser.click(config.SELECTORS["account_dropdown"])
            
            # Select the account
            await self.browser.click(account_option)
            logger.debug(f"Selected account: {account_number}")
            
        except Exception as e:
            raise TradingError(f"Failed to select account {account_number}: {e}") from e
    
    async def _enter_symbol_and_get_quote(self, symbol: str) -> Optional[Decimal]:
        """Enter symbol and get current quote."""
        try:
            # Enter symbol
            await self.browser.fill(config.SELECTORS["symbol_input"], symbol)
            await self.browser.page.keyboard.press("Enter")
            
            # Wait for quote panel
            await self.browser.wait_for_selector(config.XPATH_SELECTORS["quote_panel"], timeout=5000)
            
            # Get last price
            try:
                price_text = await self.browser.get_text(config.XPATH_SELECTORS["last_price"])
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
        try:
            extended_hours_selector = 'text="Extended hours trading"'
            if await self.browser.is_visible(extended_hours_selector):
                # Check if it's currently off
                if await self.browser.is_visible('text="Extended hours trading: OffUntil 8:00 PM ET"'):
                    await self.browser.click('text="Extended hours trading: OffUntil 8:00 PM ET"')
                    logger.debug("Enabled extended hours trading")
        except Exception as e:
            logger.warning(f"Could not enable extended hours trading: {e}")
    
    async def _set_order_action(self, action: OrderAction) -> None:
        """Set the order action (buy/sell)."""
        try:
            await self.browser.click(config.SELECTORS["action_dropdown"])
            action_option = f'[role="option"]:has-text("{action.value.title()}")'
            await self.browser.wait_for_selector(action_option)
            await self.browser.click(action_option)
            logger.debug(f"Set order action: {action.value}")
        except Exception as e:
            raise TradingError(f"Failed to set order action {action.value}: {e}") from e
    
    async def _set_quantity(self, quantity: Decimal) -> None:
        """Set the order quantity."""
        try:
            # Click quantity field
            await self.browser.click(config.SELECTORS["quantity_input"])
            
            # Fill quantity
            quantity_str = str(int(quantity)) if quantity % 1 == 0 else str(quantity)
            await self.browser.fill('text="Quantity"', quantity_str)
            logger.debug(f"Set quantity: {quantity_str}")
        except Exception as e:
            raise TradingError(f"Failed to set quantity {quantity}: {e}") from e
    
    async def _set_order_type_and_price(self, order_type: OrderType, price: Optional[Decimal]) -> None:
        """Set the order type and price if applicable."""
        try:
            if order_type == OrderType.LIMIT and price is not None:
                # Set limit order
                await self.browser.click(config.SELECTORS["order_type_dropdown"])
                await self.browser.click('[role="option"]:has-text("Limit")')
                
                # Set limit price
                await self.browser.click(config.SELECTORS["limit_price_input"])
                await self.browser.fill(config.SELECTORS["limit_price_input"], str(price))
                logger.debug(f"Set limit order with price: ${price}")
                
            elif order_type == OrderType.MARKET:
                # Set market order
                await self.browser.click(config.SELECTORS["order_type_dropdown"])
                await self.browser.click('[role="option"]:has-text("Market")')
                logger.debug("Set market order")
                
        except Exception as e:
            raise TradingError(f"Failed to set order type {order_type.value}: {e}") from e
    
    async def _preview_order(self) -> None:
        """Preview the order."""
        try:
            await self.browser.click(config.SELECTORS["preview_button"])
            await self.browser.wait_for_loading_to_finish()
            logger.debug("Order preview loaded")
        except Exception as e:
            raise TradingError(f"Failed to preview order: {e}") from e
    
    async def _validate_order_preview(self, order_request: OrderRequest, order_type: OrderType) -> None:
        """Validate the order preview matches our request."""
        try:
            # Check for place order button (indicates successful preview)
            place_order_button = config.SELECTORS["place_order_button"]
            
            try:
                await self.browser.wait_for_selector(place_order_button, timeout=5000)
            except Exception:
                # Check for error messages
                await self._check_for_order_errors()
                raise OrderExecutionError("Order preview failed - no place order button found")
            
            # Validate preview content
            preview_text = await self.browser.page.content()
            
            if not (order_request.account_number.upper() in preview_text and
                    order_request.symbol.upper() in preview_text and
                    order_request.action.value.title() in preview_text):
                raise OrderExecutionError("Order preview does not match request")
            
            logger.debug("Order preview validated successfully")
            
        except Exception as e:
            raise OrderExecutionError(f"Order preview validation failed: {e}") from e
    
    async def _check_for_order_errors(self) -> None:
        """Check for and handle order errors."""
        try:
            # Check for error dialog
            if await self.browser.is_visible(config.SELECTORS["error_dialog"]):
                error_text = await self.browser.get_text(config.SELECTORS["error_message"])
                
                # Close error dialog
                await self.browser.click('[role="button"]:has-text("Close dialog")')
                
                # Determine error type
                error_lower = error_text.lower()
                if "insufficient" in error_lower or "funds" in error_lower:
                    raise InsufficientFundsError(f"Insufficient funds: {error_text}")
                else:
                    raise InvalidOrderError(f"Order error: {error_text}")
                    
        except (InsufficientFundsError, InvalidOrderError):
            raise
        except Exception as e:
            logger.warning(f"Could not check for order errors: {e}")
    
    async def _execute_order(self, order: Order) -> None:
        """Execute the order."""
        try:
            # Click place order button
            await self.browser.click(config.SELECTORS["place_order_button"])
            await self.browser.wait_for_loading_to_finish()
            
            # Wait for order confirmation
            try:
                await self.browser.wait_for_selector(
                    config.SELECTORS["success_message"], 
                    timeout=config.timeouts.trade_execution
                )
                
                order.status = OrderStatus.FILLED
                order.executed_at = datetime.now()
                logger.info(f"Order executed successfully: {order.symbol}")
                
            except Exception:
                # Order may have been placed but confirmation not detected
                order.status = OrderStatus.PENDING
                logger.warning("Order placed but confirmation not detected")
                
        except Exception as e:
            order.status = OrderStatus.REJECTED
            raise OrderExecutionError(f"Order execution failed: {e}") from e


class SyncTradingModule(BaseTradingModule):
    """Sync trading module."""
    
    def __init__(self, browser_manager: SyncBrowserManager):
        super().__init__(browser_manager)
    
    def place_order(self, order_request: OrderRequest) -> Order:
        """
        Place a trading order.
        
        Args:
            order_request: Order request with all parameters
            
        Returns:
            Order object with execution details
            
        Raises:
            InvalidOrderError: If order parameters are invalid
            InsufficientFundsError: If insufficient funds
            OrderExecutionError: If order execution fails
            TradingError: For other trading-related errors
        """
        # Validate the order request
        self._validate_order_request(order_request)
        
        logger.info(f"Placing {order_request.action.value} order for {order_request.quantity} shares of {order_request.symbol}")
        
        try:
            # Navigate to trading page
            self.browser.goto(config.TRADE_URL)
            
            # Select account
            self._select_account(order_request.account_number)
            
            # Enter symbol and get quote
            last_price = self._enter_symbol_and_get_quote(order_request.symbol)
            
            # Determine order type and price
            order_type, calculated_price = self._determine_order_type_and_price(
                order_request, last_price, order_request.extended_hours
            )
            
            # Enable extended hours if requested
            if order_request.extended_hours:
                self._enable_extended_hours()
            
            # Set order action (buy/sell)
            self._set_order_action(order_request.action)
            
            # Set quantity
            self._set_quantity(order_request.quantity)
            
            # Set order type and price
            self._set_order_type_and_price(order_type, calculated_price or order_request.limit_price)
            
            # Preview the order
            self._preview_order()
            
            # Validate the preview
            self._validate_order_preview(order_request, order_type)
            
            # Create order object
            order = Order(
                symbol=order_request.symbol,
                quantity=order_request.quantity,
                action=order_request.action,
                order_type=order_type,
                account_number=order_request.account_number,
                limit_price=calculated_price or order_request.limit_price,
                stop_price=order_request.stop_price,
                time_in_force=order_request.time_in_force,
                extended_hours=order_request.extended_hours,
                status=OrderStatus.PENDING,
                created_at=datetime.now()
            )
            
            # Execute or simulate the order
            if not order_request.dry_run:
                self._execute_order(order)
            else:
                logger.info("Dry run - order not executed")
                order.status = OrderStatus.FILLED  # Simulate successful execution
            
            return order
            
        except (BrowserError, ValidationError) as e:
            logger.error(f"Order placement failed: {e}")
            raise TradingError(f"Failed to place order: {e}") from e
    
    def _select_account(self, account_number: str) -> None:
        """Select the trading account."""
        try:
            # Click account dropdown
            self.browser.click(config.SELECTORS["account_dropdown"])
            
            # Check if account is visible, reload if not
            account_option = f'[role="option"]:has-text("{account_number.upper()}")'
            if not self.browser.is_visible(account_option):
                logger.debug("Account not visible, reloading page")
                self.browser.page.reload()
                self.browser.click(config.SELECTORS["account_dropdown"])
            
            # Select the account
            self.browser.click(account_option)
            logger.debug(f"Selected account: {account_number}")
            
        except Exception as e:
            raise TradingError(f"Failed to select account {account_number}: {e}") from e
    
    def _enter_symbol_and_get_quote(self, symbol: str) -> Optional[Decimal]:
        """Enter symbol and get current quote."""
        try:
            # Enter symbol
            self.browser.fill(config.SELECTORS["symbol_input"], symbol)
            self.browser.page.keyboard.press("Enter")
            
            # Wait for quote panel
            self.browser.wait_for_selector(config.XPATH_SELECTORS["quote_panel"], timeout=5000)
            
            # Get last price
            try:
                price_text = self.browser.get_text(config.XPATH_SELECTORS["last_price"])
                price_clean = price_text.replace("$", "").replace(",", "").strip()
                last_price = Decimal(price_clean)
                logger.debug(f"Got quote for {symbol}: ${last_price}")
                return last_price
            except Exception:
                logger.warning(f"Could not get quote for {symbol}")
                return None
                
        except Exception as e:
            raise TradingError(f"Failed to get quote for {symbol}: {e}") from e
    
    def _enable_extended_hours(self) -> None:
        """Enable extended hours trading if available."""
        try:
            extended_hours_selector = 'text="Extended hours trading"'
            if self.browser.is_visible(extended_hours_selector):
                # Check if it's currently off
                if self.browser.is_visible('text="Extended hours trading: OffUntil 8:00 PM ET"'):
                    self.browser.click('text="Extended hours trading: OffUntil 8:00 PM ET"')
                    logger.debug("Enabled extended hours trading")
        except Exception as e:
            logger.warning(f"Could not enable extended hours trading: {e}")
    
    def _set_order_action(self, action: OrderAction) -> None:
        """Set the order action (buy/sell)."""
        try:
            self.browser.click(config.SELECTORS["action_dropdown"])
            action_option = f'[role="option"]:has-text("{action.value.title()}")'
            self.browser.wait_for_selector(action_option)
            self.browser.click(action_option)
            logger.debug(f"Set order action: {action.value}")
        except Exception as e:
            raise TradingError(f"Failed to set order action {action.value}: {e}") from e
    
    def _set_quantity(self, quantity: Decimal) -> None:
        """Set the order quantity."""
        try:
            # Click quantity field
            self.browser.click(config.SELECTORS["quantity_input"])
            
            # Fill quantity
            quantity_str = str(int(quantity)) if quantity % 1 == 0 else str(quantity)
            self.browser.fill('text="Quantity"', quantity_str)
            logger.debug(f"Set quantity: {quantity_str}")
        except Exception as e:
            raise TradingError(f"Failed to set quantity {quantity}: {e}") from e
    
    def _set_order_type_and_price(self, order_type: OrderType, price: Optional[Decimal]) -> None:
        """Set the order type and price if applicable."""
        try:
            if order_type == OrderType.LIMIT and price is not None:
                # Set limit order
                self.browser.click(config.SELECTORS["order_type_dropdown"])
                self.browser.click('[role="option"]:has-text("Limit")')
                
                # Set limit price
                self.browser.click(config.SELECTORS["limit_price_input"])
                self.browser.fill(config.SELECTORS["limit_price_input"], str(price))
                logger.debug(f"Set limit order with price: ${price}")
                
            elif order_type == OrderType.MARKET:
                # Set market order
                self.browser.click(config.SELECTORS["order_type_dropdown"])
                self.browser.click('[role="option"]:has-text("Market")')
                logger.debug("Set market order")
                
        except Exception as e:
            raise TradingError(f"Failed to set order type {order_type.value}: {e}") from e
    
    def _preview_order(self) -> None:
        """Preview the order."""
        try:
            self.browser.click(config.SELECTORS["preview_button"])
            self.browser.wait_for_loading_to_finish()
            logger.debug("Order preview loaded")
        except Exception as e:
            raise TradingError(f"Failed to preview order: {e}") from e
    
    def _validate_order_preview(self, order_request: OrderRequest, order_type: OrderType) -> None:
        """Validate the order preview matches our request."""
        try:
            # Check for place order button (indicates successful preview)
            place_order_button = config.SELECTORS["place_order_button"]
            
            try:
                self.browser.wait_for_selector(place_order_button, timeout=5000)
            except Exception:
                # Check for error messages
                self._check_for_order_errors()
                raise OrderExecutionError("Order preview failed - no place order button found")
            
            # Validate preview content
            preview_text = self.browser.page.content()
            
            if not (order_request.account_number.upper() in preview_text and
                    order_request.symbol.upper() in preview_text and
                    order_request.action.value.title() in preview_text):
                raise OrderExecutionError("Order preview does not match request")
            
            logger.debug("Order preview validated successfully")
            
        except Exception as e:
            raise OrderExecutionError(f"Order preview validation failed: {e}") from e
    
    def _check_for_order_errors(self) -> None:
        """Check for and handle order errors."""
        try:
            # Check for error dialog
            if self.browser.is_visible(config.SELECTORS["error_dialog"]):
                error_text = self.browser.get_text(config.SELECTORS["error_message"])
                
                # Close error dialog
                self.browser.click('[role="button"]:has-text("Close dialog")')
                
                # Determine error type
                error_lower = error_text.lower()
                if "insufficient" in error_lower or "funds" in error_lower:
                    raise InsufficientFundsError(f"Insufficient funds: {error_text}")
                else:
                    raise InvalidOrderError(f"Order error: {error_text}")
                    
        except (InsufficientFundsError, InvalidOrderError):
            raise
        except Exception as e:
            logger.warning(f"Could not check for order errors: {e}")
    
    def _execute_order(self, order: Order) -> None:
        """Execute the order."""
        try:
            # Click place order button
            self.browser.click(config.SELECTORS["place_order_button"])
            self.browser.wait_for_loading_to_finish()
            
            # Wait for order confirmation
            try:
                self.browser.wait_for_selector(
                    config.SELECTORS["success_message"], 
                    timeout=config.timeouts.trade_execution
                )
                
                order.status = OrderStatus.FILLED
                order.executed_at = datetime.now()
                logger.info(f"Order executed successfully: {order.symbol}")
                
            except Exception:
                # Order may have been placed but confirmation not detected
                order.status = OrderStatus.PENDING
                logger.warning("Order placed but confirmation not detected")
                
        except Exception as e:
            order.status = OrderStatus.REJECTED
            raise OrderExecutionError(f"Order execution failed: {e}") from e
