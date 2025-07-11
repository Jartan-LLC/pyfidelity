"""Unit tests for trading module."""

import pytest
from decimal import Decimal
from datetime import datetime
from unittest.mock import Mock, patch

from pyfidelity.core.trading import BaseTradingModule, AsyncTradingModule, SyncTradingModule
from pyfidelity.models.order import (
    Order,
    OrderRequest,
    OrderAction,
    OrderType,
    OrderStatus,
    TimeInForce,
)
from pyfidelity.exceptions import (
    TradingError,
    InvalidOrderError,
    InsufficientFundsError,
    OrderExecutionError,
    ValidationError,
)
from tests.unit.mocks import (
    MockBrowserManager,
    AsyncMockBrowserManager,
    create_mock_trading_module,
)


class TestBaseTradingModule:
    """Test base trading module functionality."""

    def test_validate_order_request_valid(self):
        """Test validation of valid order request."""
        browser = MockBrowserManager()
        trading = BaseTradingModule(browser)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.LIMIT,
            account_number="Z123456789",
            limit_price=Decimal("150.00")
        )
        
        # Should not raise any exception
        trading._validate_order_request(order_request)

    def test_validate_order_request_invalid_symbol(self):
        """Test validation with invalid symbol."""
        browser = MockBrowserManager()
        trading = BaseTradingModule(browser)
        
        order_request = OrderRequest(
            symbol="",  # Invalid empty symbol
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456789"
        )
        
        with pytest.raises(InvalidOrderError, match="Invalid order parameters"):
            trading._validate_order_request(order_request)

    def test_validate_order_request_invalid_quantity(self):
        """Test validation with invalid quantity."""
        browser = MockBrowserManager()
        trading = BaseTradingModule(browser)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("0"),  # Invalid zero quantity
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456789"
        )
        
        with pytest.raises(InvalidOrderError, match="Invalid order parameters"):
            trading._validate_order_request(order_request)

    def test_validate_order_request_invalid_account(self):
        """Test validation with invalid account number."""
        browser = MockBrowserManager()
        trading = BaseTradingModule(browser)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number=""  # Invalid empty account
        )
        
        with pytest.raises(InvalidOrderError, match="Invalid order parameters"):
            trading._validate_order_request(order_request)

    def test_validate_order_request_invalid_limit_price(self):
        """Test validation with invalid limit price."""
        browser = MockBrowserManager()
        trading = BaseTradingModule(browser)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.LIMIT,
            account_number="Z123456789",
            limit_price=Decimal("-10")  # Invalid negative price
        )
        
        with pytest.raises(InvalidOrderError, match="Invalid order parameters"):
            trading._validate_order_request(order_request)

    def test_determine_order_type_limit_price_provided(self):
        """Test order type determination when limit price is provided."""
        browser = MockBrowserManager()
        trading = BaseTradingModule(browser)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.LIMIT,
            account_number="Z123456789",
            limit_price=Decimal("150.00")
        )
        
        order_type, price = trading._determine_order_type_and_price(
            order_request, Decimal("149.00")
        )
        
        assert order_type == OrderType.LIMIT
        assert price == Decimal("150.00")

    def test_determine_order_type_stop_price_provided(self):
        """Test order type determination when stop price is provided."""
        browser = MockBrowserManager()
        trading = BaseTradingModule(browser)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.SELL,
            order_type=OrderType.STOP,
            account_number="Z123456789",
            stop_price=Decimal("140.00")
        )
        
        order_type, price = trading._determine_order_type_and_price(
            order_request, Decimal("149.00")
        )
        
        assert order_type == OrderType.STOP
        assert price == Decimal("140.00")

    def test_determine_order_type_extended_hours(self):
        """Test order type determination for extended hours trading."""
        browser = MockBrowserManager()
        trading = BaseTradingModule(browser)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456789",
            extended_hours=True
        )
        
        last_price = Decimal("149.00")
        order_type, price = trading._determine_order_type_and_price(
            order_request, last_price, extended_hours=True
        )
        
        assert order_type == OrderType.LIMIT
        assert price == Decimal("149.01")  # Should add small amount for buy

    def test_determine_order_type_penny_stock(self):
        """Test order type determination for penny stocks."""
        browser = MockBrowserManager()
        trading = BaseTradingModule(browser)
        
        order_request = OrderRequest(
            symbol="PENNY",
            quantity=Decimal("100"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456789"
        )
        
        last_price = Decimal("0.50")  # Penny stock
        order_type, price = trading._determine_order_type_and_price(
            order_request, last_price
        )
        
        assert order_type == OrderType.LIMIT
        assert price == Decimal("0.51")  # Should add small amount

    def test_determine_order_type_very_low_price_stock(self):
        """Test order type determination for very low price stocks."""
        browser = MockBrowserManager()
        trading = BaseTradingModule(browser)
        
        order_request = OrderRequest(
            symbol="LOWPRICE",
            quantity=Decimal("1000"),
            action=OrderAction.SELL,
            order_type=OrderType.MARKET,
            account_number="Z123456789"
        )
        
        last_price = Decimal("0.05")  # Very low price
        order_type, price = trading._determine_order_type_and_price(
            order_request, last_price
        )
        
        assert order_type == OrderType.LIMIT
        assert price == Decimal("0.0499")  # Should subtract small amount for sell

    def test_determine_order_type_market_default(self):
        """Test order type determination defaults to market."""
        browser = MockBrowserManager()
        trading = BaseTradingModule(browser)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456789"
        )
        
        order_type, price = trading._determine_order_type_and_price(
            order_request, Decimal("149.00")
        )
        
        assert order_type == OrderType.MARKET
        assert price is None


class TestSyncTradingModule:
    """Test synchronous trading module."""

    def test_place_order_dry_run_success(self):
        """Test successful dry run order placement."""
        trading = create_mock_trading_module(async_mode=False)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456",
            dry_run=True
        )
        
        # Mock browser interactions
        trading.browser.goto = Mock()
        trading._select_account = Mock()
        trading._enter_symbol_and_get_quote = Mock(return_value=Decimal("150.00"))
        trading._set_order_action = Mock()
        trading._set_quantity = Mock()
        trading._set_order_type_and_price = Mock()
        trading._preview_order = Mock()
        trading._validate_order_preview = Mock()
        
        result = trading.place_order(order_request)
        
        assert isinstance(result, Order)
        assert result.symbol == "AAPL"
        assert result.quantity == Decimal("10")
        assert result.action == OrderAction.BUY
        assert result.status == OrderStatus.FILLED  # Dry run simulates success

    def test_place_order_validation_error(self):
        """Test order placement with validation error."""
        trading = create_mock_trading_module(async_mode=False)
        
        order_request = OrderRequest(
            symbol="",  # Invalid symbol
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456"
        )
        
        with pytest.raises(InvalidOrderError):
            trading.place_order(order_request)

    def test_place_order_browser_error(self):
        """Test order placement with browser error."""
        from pyfidelity.exceptions import BrowserError
        trading = create_mock_trading_module(async_mode=False)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456"
        )
        
        # Mock browser error - use BrowserError instead of generic Exception
        trading.browser.goto = Mock(side_effect=BrowserError("Browser error"))
        
        with pytest.raises(TradingError, match="Failed to place order"):
            trading.place_order(order_request)

    def test_select_account_success(self):
        """Test successful account selection."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock browser interactions
        trading.browser.click = Mock()
        trading.browser.is_visible = Mock(return_value=True)
        
        # Should not raise exception
        trading._select_account("Z123456")
        
        # Verify account dropdown was clicked
        trading.browser.click.assert_called()

    def test_select_account_not_visible(self):
        """Test account selection when account not visible."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock browser interactions
        trading.browser.click = Mock()
        trading.browser.is_visible = Mock(return_value=False)
        trading.browser.page.reload = Mock()
        
        # Should not raise exception
        trading._select_account("Z123456")
        
        # Verify page was reloaded
        trading.browser.page.reload.assert_called()

    def test_enter_symbol_and_get_quote_success(self):
        """Test successful symbol entry and quote retrieval."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock browser interactions
        trading.browser.fill = Mock()
        trading.browser.page.keyboard.press = Mock()
        trading.browser.wait_for_selector = Mock()
        trading.browser.get_text = Mock(return_value="$150.25")
        
        result = trading._enter_symbol_and_get_quote("AAPL")
        
        assert result == Decimal("150.25")

    def test_enter_symbol_and_get_quote_no_price(self):
        """Test symbol entry when price cannot be retrieved."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock browser interactions
        trading.browser.fill = Mock()
        trading.browser.page.keyboard.press = Mock()
        trading.browser.wait_for_selector = Mock()
        trading.browser.get_text = Mock(side_effect=Exception("Price not found"))
        
        result = trading._enter_symbol_and_get_quote("AAPL")
        
        assert result is None

    def test_set_order_action_buy(self):
        """Test setting buy order action."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock browser interactions
        trading.browser.click = Mock()
        trading.browser.wait_for_selector = Mock()
        
        # Should not raise exception
        trading._set_order_action(OrderAction.BUY)

    def test_set_order_action_sell(self):
        """Test setting sell order action."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock browser interactions
        trading.browser.click = Mock()
        trading.browser.wait_for_selector = Mock()
        
        # Should not raise exception
        trading._set_order_action(OrderAction.SELL)

    def test_set_quantity_integer(self):
        """Test setting integer quantity."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock browser interactions
        trading.browser.click = Mock()
        trading.browser.fill = Mock()
        
        # Should not raise exception
        trading._set_quantity(Decimal("100"))
        
        # Verify quantity was filled as integer string
        trading.browser.fill.assert_called_with('text="Quantity"', "100")

    def test_set_quantity_decimal(self):
        """Test setting decimal quantity."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock browser interactions
        trading.browser.click = Mock()
        trading.browser.fill = Mock()
        
        # Should not raise exception
        trading._set_quantity(Decimal("100.5"))
        
        # Verify quantity was filled as decimal string
        trading.browser.fill.assert_called_with('text="Quantity"', "100.5")

    def test_set_order_type_limit(self):
        """Test setting limit order type."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock browser interactions
        trading.browser.click = Mock()
        trading.browser.fill = Mock()
        
        # Should not raise exception
        trading._set_order_type_and_price(OrderType.LIMIT, Decimal("150.00"))

    def test_set_order_type_market(self):
        """Test setting market order type."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock browser interactions
        trading.browser.click = Mock()
        
        # Should not raise exception
        trading._set_order_type_and_price(OrderType.MARKET, None)

    def test_preview_order_success(self):
        """Test successful order preview."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock browser interactions
        trading.browser.click = Mock()
        trading.browser.wait_for_loading_to_finish = Mock()
        
        # Should not raise exception
        trading._preview_order()

    def test_validate_order_preview_success(self):
        """Test successful order preview validation."""
        trading = create_mock_trading_module(async_mode=False)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456"
        )
        
        # Mock browser interactions
        trading.browser.wait_for_selector = Mock()
        trading.browser.page.content = Mock(return_value="Z123456 AAPL Buy")
        
        # Should not raise exception
        trading._validate_order_preview(order_request, OrderType.MARKET)

    def test_validate_order_preview_no_button(self):
        """Test order preview validation when place order button not found."""
        trading = create_mock_trading_module(async_mode=False)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456"
        )
        
        # Mock browser interactions - button not found
        trading.browser.wait_for_selector = Mock(side_effect=Exception("Button not found"))
        trading._check_for_order_errors = Mock()
        
        with pytest.raises(OrderExecutionError, match="Order preview failed"):
            trading._validate_order_preview(order_request, OrderType.MARKET)

    def test_check_for_order_errors_insufficient_funds(self):
        """Test checking for insufficient funds error."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock error dialog
        trading.browser.is_visible = Mock(return_value=True)
        trading.browser.get_text = Mock(return_value="Insufficient funds for this order")
        trading.browser.click = Mock()
        
        with pytest.raises(InsufficientFundsError, match="Insufficient funds"):
            trading._check_for_order_errors()

    def test_check_for_order_errors_general_error(self):
        """Test checking for general order error."""
        trading = create_mock_trading_module(async_mode=False)
        
        # Mock error dialog
        trading.browser.is_visible = Mock(return_value=True)
        trading.browser.get_text = Mock(return_value="Invalid order parameters")
        trading.browser.click = Mock()
        
        with pytest.raises(InvalidOrderError, match="Order error"):
            trading._check_for_order_errors()

    def test_execute_order_success(self):
        """Test successful order execution."""
        trading = create_mock_trading_module(async_mode=False)
        
        order = Order(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456",
            status=OrderStatus.PENDING,
            created_at=datetime.now()
        )
        
        # Mock successful execution
        trading.browser.click = Mock()
        trading.browser.wait_for_loading_to_finish = Mock()
        trading.browser.wait_for_selector = Mock()
        
        # Should not raise exception
        trading._execute_order(order)
        
        assert order.status == OrderStatus.FILLED
        assert order.executed_at is not None

    def test_execute_order_confirmation_timeout(self):
        """Test order execution with confirmation timeout."""
        trading = create_mock_trading_module(async_mode=False)
        
        order = Order(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456",
            status=OrderStatus.PENDING,
            created_at=datetime.now()
        )
        
        # Mock execution with timeout on confirmation
        trading.browser.click = Mock()
        trading.browser.wait_for_loading_to_finish = Mock()
        trading.browser.wait_for_selector = Mock(side_effect=Exception("Timeout"))
        
        # Should not raise exception but set status to pending
        trading._execute_order(order)
        
        assert order.status == OrderStatus.PENDING

    def test_execute_order_failure(self):
        """Test order execution failure."""
        trading = create_mock_trading_module(async_mode=False)
        
        order = Order(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456",
            status=OrderStatus.PENDING,
            created_at=datetime.now()
        )
        
        # Mock execution failure
        trading.browser.click = Mock(side_effect=Exception("Execution failed"))
        
        with pytest.raises(OrderExecutionError, match="Order execution failed"):
            trading._execute_order(order)
        
        assert order.status == OrderStatus.REJECTED


class TestAsyncTradingModule:
    """Test asynchronous trading module."""

    @pytest.mark.asyncio
    async def test_place_order_dry_run_success(self):
        """Test successful async dry run order placement."""
        trading = create_mock_trading_module(async_mode=True)
        
        order_request = OrderRequest(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456",
            dry_run=True
        )
        
        # Mock async browser interactions using AsyncMock
        from unittest.mock import AsyncMock
        trading.browser.goto = AsyncMock()
        trading._select_account = AsyncMock()
        trading._enter_symbol_and_get_quote = AsyncMock(return_value=Decimal("150.00"))
        trading._set_order_action = AsyncMock()
        trading._set_quantity = AsyncMock()
        trading._set_order_type_and_price = AsyncMock()
        trading._preview_order = AsyncMock()
        trading._validate_order_preview = AsyncMock()
        
        result = await trading.place_order(order_request)
        
        assert isinstance(result, Order)
        assert result.symbol == "AAPL"
        assert result.quantity == Decimal("10")
        assert result.action == OrderAction.BUY
        assert result.status == OrderStatus.FILLED  # Dry run simulates success

    @pytest.mark.asyncio
    async def test_place_order_validation_error(self):
        """Test async order placement with validation error."""
        trading = create_mock_trading_module(async_mode=True)
        
        order_request = OrderRequest(
            symbol="",  # Invalid symbol
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456"
        )
        
        with pytest.raises(InvalidOrderError):
            await trading.place_order(order_request)

    @pytest.mark.asyncio
    async def test_select_account_success(self):
        """Test successful async account selection."""
        trading = create_mock_trading_module(async_mode=True)
        
        # Mock async browser interactions using AsyncMock
        from unittest.mock import AsyncMock
        trading.browser.click = AsyncMock()
        trading.browser.is_visible = AsyncMock(return_value=True)
        
        # Should not raise exception
        await trading._select_account("Z123456")

    @pytest.mark.asyncio
    async def test_enter_symbol_and_get_quote_success(self):
        """Test successful async symbol entry and quote retrieval."""
        trading = create_mock_trading_module(async_mode=True)
        
        # Mock async browser interactions using AsyncMock
        from unittest.mock import AsyncMock
        trading.browser.fill = AsyncMock()
        trading.browser.page.keyboard.press = AsyncMock()
        trading.browser.wait_for_selector = AsyncMock()
        trading.browser.get_text = AsyncMock(return_value="$150.25")
        
        result = await trading._enter_symbol_and_get_quote("AAPL")
        
        assert result == Decimal("150.25")

    @pytest.mark.asyncio
    async def test_execute_order_success(self):
        """Test successful async order execution."""
        trading = create_mock_trading_module(async_mode=True)
        
        order = Order(
            symbol="AAPL",
            quantity=Decimal("10"),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            account_number="Z123456",
            status=OrderStatus.PENDING,
            created_at=datetime.now()
        )
        
        # Mock successful async execution using AsyncMock
        from unittest.mock import AsyncMock
        trading.browser.click = AsyncMock()
        trading.browser.wait_for_loading_to_finish = AsyncMock()
        trading.browser.wait_for_selector = AsyncMock()
        
        # Should not raise exception
        await trading._execute_order(order)
        
        assert order.status == OrderStatus.FILLED
        assert order.executed_at is not None
