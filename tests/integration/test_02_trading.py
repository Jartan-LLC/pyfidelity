"""
Trading integration tests.

Tests trading functionality using the top-level FidelityAsyncClient methods.
"""

from datetime import datetime
from decimal import Decimal

import pytest

from pyfidelity import (
    AuthenticationError,
    FidelityAsyncClient,
    Order,
    OrderAction,
    OrderType,
    TradingError,
    ValidationError,
)


def validate_order_data(order: Order) -> list[str]:  # noqa: PLR0912 -- a check per field
    """Validate basic order data structure and return any errors."""
    errors: list[str] = []

    # Check required fields exist and are not None
    if not order.account_number:
        errors.append("account_number is missing or empty")
    if not order.symbol:
        errors.append("symbol is missing or empty")
    if order.quantity is None:
        errors.append("quantity is missing")
    if order.action is None:
        errors.append("action is missing")
    if order.order_type is None:
        errors.append("order_type is missing")
    if order.dry is None:
        errors.append("dry is missing")

    # Check field types
    if not isinstance(order.account_number, str):
        errors.append("account_number should be string")
    if not isinstance(order.symbol, str):
        errors.append("symbol should be string")
    if not isinstance(order.quantity, Decimal):
        errors.append("quantity should be Decimal")
    if not isinstance(order.action, OrderAction):
        errors.append("action should be OrderAction enum")
    if not isinstance(order.order_type, OrderType):
        errors.append("order_type should be OrderType enum")
    if not isinstance(order.dry, bool):
        errors.append("dry should be boolean")

    # Check optional fields if present
    if order.limit_price is not None and not isinstance(order.limit_price, Decimal):
        errors.append("limit_price should be Decimal if present")
    if not isinstance(order.extended_hours, bool):
        errors.append("extended_hours should be boolean")
    if not isinstance(order.push_penny, bool):
        errors.append("push_penny should be boolean")
    if not isinstance(order.executed, bool):
        errors.append("executed should be boolean")

    # Check timestamps if present
    if order.created_at is not None and not isinstance(order.created_at, datetime):
        errors.append("created_at should be datetime if present")
    if order.executed_at is not None and not isinstance(order.executed_at, datetime):
        errors.append("executed_at should be datetime if present")

    return errors


@pytest.mark.integration
@pytest.mark.trading
@pytest.mark.asyncio
async def test_place_order_market_buy(
    client: FidelityAsyncClient,
    test_account_number: str,
    test_ticker: str,
    dry_mode: bool,
):
    """Test placing a market buy order."""
    order = await client.place_order(
        Order(
            account_number=test_account_number,
            symbol=test_ticker,
            quantity=Decimal(1),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            dry=dry_mode,
            push_penny=True,
        )
    )

    # Validate order structure
    errors = validate_order_data(order)
    assert not errors, f"Order validation errors: {', '.join(errors)}"

    # Check order details
    assert order.account_number == test_account_number
    assert order.symbol == test_ticker
    assert order.quantity == Decimal(1)
    assert order.action == OrderAction.BUY
    assert order.order_type == OrderType.MARKET
    assert order.dry == dry_mode
    assert order.executed is True  # Should be marked as executed
    assert order.created_at is not None
    assert order.executed_at is not None


@pytest.mark.integration
@pytest.mark.trading
@pytest.mark.asyncio
async def test_place_order_market_sell(
    client: FidelityAsyncClient,
    test_account_number: str,
    test_ticker: str,
    dry_mode: bool,
):
    """Test placing a market sell order."""
    try:
        order = await client.place_order(
            Order(
                account_number=test_account_number,
                symbol=test_ticker,
                quantity=Decimal(1),
                action=OrderAction.SELL,
                order_type=OrderType.MARKET,
                dry=dry_mode,
                push_penny=True,
            )
        )
    except TradingError as e:
        # Check for specific trading errors via context
        if e.context.get("position_not_owned"):
            # In the case of dry mode, where the account didn't purchase the test stock in the prior buy test,
            # this error raising would be correct, thus this test passes.
            if dry_mode:
                return
            raise
        if e.context.get("conflicting_order"):
            return
        # Re-raise other trading errors
        raise

    # Validate order structure
    errors = validate_order_data(order)
    assert not errors, f"Order validation errors: {', '.join(errors)}"

    # Check order details
    assert order.account_number == test_account_number
    assert order.symbol == test_ticker
    assert order.quantity == Decimal(1)
    assert order.action == OrderAction.SELL
    assert order.order_type == OrderType.MARKET
    assert order.dry == dry_mode
    assert order.executed is True
    assert order.created_at is not None
    assert order.executed_at is not None


@pytest.mark.integration
@pytest.mark.trading
@pytest.mark.asyncio
async def test_place_order_limit_buy(
    client: FidelityAsyncClient,
    test_account_number: str,
    test_ticker: str,
    test_ticker_price: Decimal,
    dry_mode: bool,
):
    """Test placing a limit buy order using current market price."""
    # Use current price - small increment for limit buy
    limit_price = test_ticker_price - Decimal("0.01")

    order = await client.place_order(
        Order(
            account_number=test_account_number,
            symbol=test_ticker,
            quantity=Decimal(1),
            action=OrderAction.BUY,
            order_type=OrderType.LIMIT,
            limit_price=limit_price,
            dry=dry_mode,
            push_penny=True,
        )
    )

    # Validate order structure
    errors = validate_order_data(order)
    assert not errors, f"Order validation errors: {', '.join(errors)}"

    # Check order details
    assert order.account_number == test_account_number
    assert order.symbol == test_ticker
    assert order.quantity == Decimal(1)
    assert order.action == OrderAction.BUY
    assert order.order_type == OrderType.LIMIT
    assert order.dry == dry_mode
    assert order.executed is True


@pytest.mark.integration
@pytest.mark.trading
@pytest.mark.asyncio
async def test_place_order_limit_sell(
    client: FidelityAsyncClient,
    test_account_number: str,
    test_ticker: str,
    test_ticker_price: Decimal,
    dry_mode: bool,
):
    """Test placing a limit sell order using current market price."""
    # Use current price + small increment for limit sell
    limit_price = test_ticker_price + Decimal("0.01")

    try:
        order = await client.place_order(
            Order(
                account_number=test_account_number,
                symbol=test_ticker,
                quantity=Decimal(1),
                action=OrderAction.SELL,
                order_type=OrderType.LIMIT,
                limit_price=limit_price,
                dry=dry_mode,
                push_penny=True,
            )
        )
    except TradingError as e:
        # Check for specific trading errors via context
        if e.context.get("position_not_owned"):
            # In the case of dry mode, where the account didn't purchase the test stock in the prior buy test,
            # this error raising would be correct, thus this test passes.
            if dry_mode:
                return
            raise
        if e.context.get("conflicting_order"):
            return
        # Re-raise other trading errors
        raise

    # Validate order structure
    errors = validate_order_data(order)
    assert not errors, f"Order validation errors: {', '.join(errors)}"

    # Check order details
    assert order.account_number == test_account_number
    assert order.symbol == test_ticker
    assert order.quantity == Decimal(1)
    assert order.action == OrderAction.SELL
    assert order.order_type == OrderType.LIMIT
    assert order.dry == dry_mode
    assert order.executed is True


@pytest.mark.integration
@pytest.mark.trading
@pytest.mark.asyncio
async def test_place_order_with_string_parameters(
    client: FidelityAsyncClient, test_account_number: str, test_ticker: str
):
    """Test placing an order using string parameters for action and order_type. (Dry mode only)"""
    # This test only runs in dry mode for safety
    order = await client.place_order(
        Order(
            account_number=test_account_number,
            symbol=test_ticker,
            quantity=Decimal(1),
            # Strings instead of enums: the validators normalize them at runtime.
            action="buy",  # pyright: ignore[reportArgumentType]
            order_type="market",  # pyright: ignore[reportArgumentType]
            dry=True,
            push_penny=True,
        )
    )

    # Should convert strings to enums
    assert order.action == OrderAction.BUY
    assert order.order_type == OrderType.MARKET
    assert order.dry is True
    assert order.executed is True


@pytest.mark.integration
@pytest.mark.trading
@pytest.mark.asyncio
async def test_place_order_extended_hours(
    client: FidelityAsyncClient, test_account_number: str, test_ticker: str
):
    """Test placing an order with extended hours enabled. (Dry mode only)"""
    # This test only runs in dry mode for safety
    order = await client.place_order(
        Order(
            account_number=test_account_number,
            symbol=test_ticker,
            quantity=Decimal(1),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            extended_hours=True,
            dry=True,
            push_penny=True,
        )
    )

    # Extended hours should convert market orders to limit orders
    # (This behavior is handled in the trading module)
    assert order.extended_hours is True
    assert order.dry is True
    assert order.executed is True


@pytest.mark.integration
@pytest.mark.trading
@pytest.mark.asyncio
async def test_place_order_penny_stock_handling(
    client: FidelityAsyncClient,
    test_account_number: str,
    penny_stock_ticker: str,
    penny_stock_price: Decimal,
):
    """Test placing an order with penny stock handling enabled. (Dry mode only)"""
    # This test only runs in dry mode for safety
    order = await client.place_order(
        Order(
            account_number=test_account_number,
            symbol=penny_stock_ticker,
            quantity=Decimal(1),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            push_penny=True,
            dry=True,
        )
    )

    assert order.push_penny is True
    assert order.dry is True
    assert order.executed is True
    assert order.symbol == penny_stock_ticker

    # Verify that the penny stock price is indeed under $1.00 (typical penny stock threshold)
    if penny_stock_price is not None:
        assert penny_stock_price < Decimal("1.00"), (
            f"Expected penny stock price < $1.00, got ${penny_stock_price}"
        )


@pytest.mark.integration
@pytest.mark.trading
@pytest.mark.asyncio
async def test_order_data_structure_validation(
    client: FidelityAsyncClient, test_account_number: str, test_ticker: str
):
    """Test that returned order objects have proper data structure. (Dry mode only)"""
    # This test only runs in dry mode for safety
    order = await client.place_order(
        Order(
            account_number=test_account_number,
            symbol=test_ticker,
            quantity=Decimal(1),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            dry=True,
            push_penny=True,
        )
    )

    # Test account number format
    assert order.account_number.replace("-", "").isalnum(), (
        f"Invalid account number format: {order.account_number}"
    )

    # Test symbol format (should be uppercase)
    assert order.symbol.isupper(), f"Symbol should be uppercase: {order.symbol}"
    assert order.symbol.isalnum(), f"Invalid symbol format: {order.symbol}"

    # Test quantity is positive
    assert order.quantity > 0, f"Quantity should be positive: {order.quantity}"

    # Test timestamps are recent (within reasonable time for execution)
    if order.created_at and order.executed_at:
        time_diff = (order.executed_at - order.created_at).total_seconds()
        assert 0 <= time_diff <= 60, f"Execution time seems unreasonable: {time_diff} seconds"

    assert order.dry is True


@pytest.mark.integration
@pytest.mark.trading
@pytest.mark.asyncio
async def test_order_validation_errors(
    client: FidelityAsyncClient, test_account_number: str, test_ticker: str
):
    """Test that invalid order parameters raise appropriate errors. (Dry mode only)"""
    # This test only runs in dry mode for safety

    # Test invalid symbol
    with pytest.raises((ValidationError, TradingError)):
        await client.place_order(
            Order(
                account_number=test_account_number,
                symbol="",  # Empty symbol
                quantity=Decimal(1),
                action=OrderAction.BUY,
                order_type=OrderType.MARKET,
                dry=True,
                push_penny=True,
            )
        )

    # Test invalid quantity
    with pytest.raises((ValidationError, TradingError)):
        await client.place_order(
            Order(
                account_number=test_account_number,
                symbol=test_ticker,
                quantity=Decimal(0),  # Zero quantity
                action=OrderAction.BUY,
                order_type=OrderType.MARKET,
                dry=True,
                push_penny=True,
            )
        )

    # Test invalid account number
    with pytest.raises((ValidationError, TradingError)):
        await client.place_order(
            Order(
                account_number="",  # Empty account number
                symbol=test_ticker,
                quantity=Decimal(1),
                action=OrderAction.BUY,
                order_type=OrderType.MARKET,
                dry=True,
                push_penny=True,
            )
        )


@pytest.mark.integration
@pytest.mark.trading
@pytest.mark.asyncio
async def test_limit_order_requires_price(
    client: FidelityAsyncClient,
    test_account_number: str,
    test_ticker: str,
    test_ticker_price: Decimal,
):
    """Test that limit orders require a limit price. (Dry mode only)"""
    # This test only runs in dry mode for safety

    # Test limit order without price should raise error (now caught as TradingError)
    with pytest.raises(TradingError) as exc_info:
        await client.place_order(
            Order(
                account_number=test_account_number,
                symbol=test_ticker,
                quantity=Decimal(1),
                action=OrderAction.BUY,
                order_type=OrderType.LIMIT,
                # limit_price=None,  # Missing limit price
                dry=True,
                push_penny=True,
            )
        )

    # Verify it's specifically an invalid order error
    assert exc_info.value.context.get("invalid_order"), "Should be an invalid order error"

    # Test limit order with price should work - use current price - small increment for buy
    limit_price = test_ticker_price - Decimal("0.01")
    order = await client.place_order(
        Order(
            account_number=test_account_number,
            symbol=test_ticker,
            quantity=Decimal(1),
            action=OrderAction.BUY,
            order_type=OrderType.LIMIT,
            limit_price=limit_price,
            dry=True,
            push_penny=True,
        )
    )

    assert order.order_type == OrderType.LIMIT
    assert order.dry is True
    assert order.executed is True


@pytest.mark.integration
@pytest.mark.trading
@pytest.mark.asyncio
async def test_authentication_required(
    request: pytest.FixtureRequest, test_account_number: str, test_ticker: str
):
    """Test that trading operations require authentication."""

    # Get headless mode from pytest command line
    headless = request.config.getoption("--headless") == "true"

    # Create a new unauthenticated client
    async with FidelityAsyncClient(headless=headless) as unauthenticated_client:
        # Verify the client is not authenticated
        assert not unauthenticated_client.is_authenticated, "Client should not be authenticated"

        # Test that placing an order without authentication raises an error
        with pytest.raises(AuthenticationError):
            await unauthenticated_client.place_order(
                Order(
                    account_number=test_account_number,
                    symbol=test_ticker,
                    quantity=Decimal(1),
                    action=OrderAction.BUY,
                    order_type=OrderType.MARKET,
                    dry=True,
                    push_penny=True,
                )
            )
