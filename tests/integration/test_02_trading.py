"""
Trading integration tests.

Tests trading functionality using the top-level FidelityAsyncClient methods.
"""

import dataclasses
from decimal import ROUND_DOWN, ROUND_UP, Decimal

import pytest

from pyfidelity import (
    FidelityAsyncClient,
    Order,
    OrderAction,
    OrderOutcome,
    OrderRejectedError,
    OrderRejection,
    OrderResult,
    OrderType,
    SessionStateError,
    ValidationError,
)

pytestmark = pytest.mark.integration


def check_result(result: OrderResult, *, dry: bool) -> None:
    """Check that a result says what a dry or a live order comes to."""
    assert result.outcome is (OrderOutcome.PREVIEWED if dry else OrderOutcome.PLACED)
    assert result.request.dry == dry
    assert result.request.created_at is not None
    if dry:
        assert result.placed_at is None
    else:
        assert result.placed_at is not None
        assert result.placed_at >= result.request.created_at
    assert result.entered_order_type is result.request.order_type
    assert (result.entered_limit_price is None) == (result.entered_order_type is OrderType.MARKET)


@pytest.mark.trading
@pytest.mark.asyncio
async def test_place_order_market_buy(
    client: FidelityAsyncClient,
    test_account_number: str,
    test_ticker: str,
    dry_mode: bool,
):
    """Test placing a market buy order."""
    result = await client.place_order(
        Order(
            account_number=test_account_number,
            symbol=test_ticker,
            quantity=Decimal(1),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            dry=dry_mode,
        )
    )

    check_result(result, dry=dry_mode)
    order = result.request
    assert order.account_number == test_account_number
    assert order.symbol == test_ticker
    assert order.quantity == Decimal(1)
    assert order.action == OrderAction.BUY
    assert order.order_type == OrderType.MARKET
    assert order.dry == dry_mode
    assert order.created_at is not None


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
        result = await client.place_order(
            Order(
                account_number=test_account_number,
                symbol=test_ticker,
                quantity=Decimal(1),
                action=OrderAction.SELL,
                order_type=OrderType.MARKET,
                dry=dry_mode,
            )
        )
    except OrderRejectedError as e:
        if e.reason is OrderRejection.POSITION_NOT_OWNED:
            # In the case of dry mode, where the account didn't purchase the test stock in the prior buy test,
            # this error raising would be correct, thus this test passes.
            if dry_mode:
                return
            raise
        if e.reason is OrderRejection.CONFLICTING_ORDER:
            return
        raise

    check_result(result, dry=dry_mode)
    order = result.request
    assert order.account_number == test_account_number
    assert order.symbol == test_ticker
    assert order.quantity == Decimal(1)
    assert order.action == OrderAction.SELL
    assert order.order_type == OrderType.MARKET
    assert order.dry == dry_mode
    assert order.created_at is not None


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
    # A quote can carry sub-penny digits, and the ticket takes this price only to the cent.
    limit_price = (test_ticker_price - Decimal("0.01")).quantize(Decimal("0.01"), ROUND_DOWN)

    result = await client.place_order(
        Order(
            account_number=test_account_number,
            symbol=test_ticker,
            quantity=Decimal(1),
            action=OrderAction.BUY,
            order_type=OrderType.LIMIT,
            limit_price=limit_price,
            dry=dry_mode,
        )
    )

    check_result(result, dry=dry_mode)
    order = result.request
    assert order.account_number == test_account_number
    assert order.symbol == test_ticker
    assert order.quantity == Decimal(1)
    assert order.action == OrderAction.BUY
    assert order.order_type == OrderType.LIMIT
    assert order.dry == dry_mode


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
    # A quote can carry sub-penny digits, and the ticket takes this price only to the cent.
    limit_price = (test_ticker_price + Decimal("0.01")).quantize(Decimal("0.01"), ROUND_UP)

    try:
        result = await client.place_order(
            Order(
                account_number=test_account_number,
                symbol=test_ticker,
                quantity=Decimal(1),
                action=OrderAction.SELL,
                order_type=OrderType.LIMIT,
                limit_price=limit_price,
                dry=dry_mode,
            )
        )
    except OrderRejectedError as e:
        if e.reason is OrderRejection.POSITION_NOT_OWNED:
            # In the case of dry mode, where the account didn't purchase the test stock in the prior buy test,
            # this error raising would be correct, thus this test passes.
            if dry_mode:
                return
            raise
        if e.reason is OrderRejection.CONFLICTING_ORDER:
            return
        raise

    check_result(result, dry=dry_mode)
    order = result.request
    assert order.account_number == test_account_number
    assert order.symbol == test_ticker
    assert order.quantity == Decimal(1)
    assert order.action == OrderAction.SELL
    assert order.order_type == OrderType.LIMIT
    assert order.dry == dry_mode


@pytest.mark.trading
@pytest.mark.asyncio
async def test_place_order_penny_stock_market_order_is_refused(
    client: FidelityAsyncClient,
    test_account_number: str,
    penny_stock_ticker: str,
    penny_stock_price: Decimal,
):
    """Test that a market order for a stock under $1.00 is refused. (Dry mode only)"""
    assert penny_stock_price < Decimal("1.00"), (
        f"Expected penny stock price < $1.00, got ${penny_stock_price}"
    )

    # This test only runs in dry mode for safety
    with pytest.raises(ValidationError, match="limit order") as exc_info:
        await client.place_order(
            Order(
                account_number=test_account_number,
                symbol=penny_stock_ticker,
                quantity=Decimal(1),
                action=OrderAction.BUY,
                order_type=OrderType.MARKET,
                dry=True,
            )
        )

    assert exc_info.value.context["symbol"] == penny_stock_ticker


@pytest.mark.trading
@pytest.mark.asyncio
async def test_order_data_structure_validation(
    client: FidelityAsyncClient, test_account_number: str, test_ticker: str
):
    """Test that the result holds the order as it was asked. (Dry mode only)"""
    # This test only runs in dry mode for safety
    order = Order(
        account_number=test_account_number,
        symbol=test_ticker,
        quantity=Decimal(1),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
        dry=True,
    )

    result = await client.place_order(order)

    check_result(result, dry=True)
    assert result.request == dataclasses.replace(order, created_at=result.request.created_at)
    assert order.created_at is None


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
        with pytest.raises(SessionStateError):
            await unauthenticated_client.place_order(
                Order(
                    account_number=test_account_number,
                    symbol=test_ticker,
                    quantity=Decimal(1),
                    action=OrderAction.BUY,
                    order_type=OrderType.MARKET,
                    dry=True,
                )
            )
