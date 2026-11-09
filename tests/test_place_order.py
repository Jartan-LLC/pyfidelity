"""Unit tests for placing an order: the client's copy of the caller's Order and the
confirmation wait.

These tests run offline - mocked browser and trading module, no credentials.
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity import FidelityAsyncClient, Order, OrderAction, OrderType
from pyfidelity.config import config
from pyfidelity.core.trading import AsyncTradingModule

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


def market_buy(**fields: Any) -> Order:
    return Order(
        account_number="X12345678",
        symbol="AAPL",
        quantity=Decimal(1),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
        **fields,
    )


def client_with_mock_trading():
    """A client that reports itself logged in and records the Order its trading
    module receives, then marks that Order executed as a real placement would."""
    client = FidelityAsyncClient()
    client.auth = Mock(is_authenticated=True)
    received: list[Order] = []

    async def place(order: Order) -> Order:
        received.append(order)
        order.executed = True
        return order

    client.trading = Mock(place_order=AsyncMock(side_effect=place))
    return client, received


async def test_place_order_leaves_the_callers_order_unchanged():
    client, received = client_with_mock_trading()
    order = market_buy()

    result = await client.place_order(order)

    assert result is received[0]
    assert result is not order
    assert result.executed
    assert not order.executed
    assert order.created_at is None


async def test_place_order_stamps_created_at_when_the_order_has_none():
    client, _ = client_with_mock_trading()

    result = await client.place_order(market_buy())

    assert result.created_at is not None
    assert result.created_at.tzinfo is UTC


async def test_place_order_keeps_a_given_created_at():
    client, _ = client_with_mock_trading()
    created = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

    result = await client.place_order(market_buy(created_at=created))

    assert result.created_at == created


async def test_order_confirmation_waits_the_trade_execution_timeout():
    """A live order's confirmation can take longer than the default wait; giving up
    early would report a submitted order as failed, and a retry would place a
    duplicate trade."""
    browser = Mock(click=AsyncMock(), wait_for_loading=AsyncMock(), wait_for_selector=AsyncMock())
    order = market_buy(dry=False)

    await AsyncTradingModule(browser)._execute_order(order)

    browser.wait_for_selector.assert_awaited_once_with(
        config.SELECTORS["success_message"],
        timeout_ms=config.timeouts.trade_execution,
    )
    assert order.executed
