"""Unit tests for placing an order: the client's copy of the caller's Order, the
refusal of bad order input and the confirmation wait.

These tests run offline - mocked browser and trading module, no credentials.
"""

import dataclasses
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, Mock, call, patch

import pytest

from pyfidelity import FidelityAsyncClient, Order, OrderAction, OrderType, ValidationError
from pyfidelity._pages import preview, ticket
from pyfidelity._settings import ClientSettings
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


@pytest.mark.parametrize("option", ["push_penny", "extended_hours"])
async def test_order_has_no_penny_stock_or_extended_hours_option(option: str):
    with pytest.raises(TypeError, match=option):
        market_buy(**{option: True})


def ticket_quoting(last_price: str) -> Mock:
    """A browser on the new trade ticket, which lists the account and quotes `last_price`."""
    account_option = Mock(is_visible=AsyncMock(return_value=True), click=AsyncMock())
    account_options = Mock(filter=Mock(return_value=Mock(first=account_option)))
    return Mock(
        url=ticket.TRADE_URL,
        settings=ClientSettings(),
        goto=AsyncMock(),
        click=AsyncMock(),
        fill=AsyncMock(),
        locator=AsyncMock(return_value=account_options),
        wait_for_selector=AsyncMock(),
        wait_for_loading=AsyncMock(),
        get_text=AsyncMock(return_value=last_price),
        is_visible=AsyncMock(return_value=True),
    )


async def place_past_the_preview_check(browser: Mock, order: Order) -> Order:
    """Place `order` with the preview check left out: these tests are about the ticket."""
    with patch.object(AsyncTradingModule, "_validate_order_preview", AsyncMock()):
        return await AsyncTradingModule(browser).place_order(order)


@pytest.mark.parametrize("action", list(OrderAction))
async def test_market_order_under_a_dollar_is_refused_before_the_ticket_is_filled(
    action: OrderAction,
):
    browser = ticket_quoting("$0.9999")
    order = dataclasses.replace(market_buy(), action=action)
    before = dataclasses.replace(order)

    with pytest.raises(ValidationError) as excinfo:
        await place_past_the_preview_check(browser, order)

    assert excinfo.value.operation == "place_order"
    assert excinfo.value.context == {"symbol": "AAPL", "last_price": "0.9999"}
    message = str(excinfo.value)
    assert "limit order" in message
    assert "push_penny" not in message
    assert "extended_hours" not in message
    assert order == before
    assert browser.fill.await_args_list == [call(ticket.SYMBOL_INPUT, "AAPL")]
    # Which ticket Fidelity serves is checked just before the first field is set.
    browser.is_visible.assert_not_awaited()


@pytest.mark.parametrize("limit_price", [None, Decimal(0)])
async def test_limit_order_without_a_price_is_refused_before_the_browser_is_used(
    limit_price: Decimal | None,
):
    browser = ticket_quoting("$150.00")
    order = dataclasses.replace(market_buy(), order_type=OrderType.LIMIT, limit_price=limit_price)

    with pytest.raises(ValidationError, match="limit_price must be set"):
        await place_past_the_preview_check(browser, order)

    browser.goto.assert_not_awaited()


@pytest.mark.parametrize(
    "enter", ["_set_order_type_and_price", "_old_set_order_type_and_price"], ids=["new", "old"]
)
async def test_an_unknown_order_type_is_refused_on_either_ticket(enter: str):
    browser = ticket_quoting("$150.00")

    with pytest.raises(ValidationError, match="Unknown order type: stop"):
        await getattr(AsyncTradingModule(browser), enter)("stop", None)

    browser.click.assert_not_awaited()


async def test_limit_order_under_a_dollar_is_entered_at_the_callers_price():
    browser = ticket_quoting("$0.50")
    order = dataclasses.replace(
        market_buy(), order_type=OrderType.LIMIT, limit_price=Decimal("0.49")
    )

    result = await place_past_the_preview_check(browser, order)

    assert result.limit_price == Decimal("0.49")
    browser.click.assert_any_await(ticket.ORDER_TYPE_LIMIT)
    browser.fill.assert_awaited_with(ticket.LIMIT_PRICE_INPUT, "0.49")


async def test_market_order_at_exactly_a_dollar_is_entered_as_a_market_order():
    browser = ticket_quoting("$1.00")

    result = await place_past_the_preview_check(browser, market_buy())

    assert result.order_type is OrderType.MARKET
    browser.click.assert_any_await(ticket.ORDER_TYPE_MARKET)


async def test_entering_a_symbol_clicks_its_own_suggestion():
    browser = ticket_quoting("$150.00")

    await AsyncTradingModule(browser)._enter_symbol_and_get_quote("aapl")

    assert browser.click.await_args_list[-1] == call(
        '.eq-ticket__type-ahead--result:has(.eq-ticket__type-ahead--symbol:text-is("AAPL"))'
    )


async def test_order_confirmation_waits_longer_than_the_default():
    """A live order's confirmation can take longer than the default wait; giving up
    early would report a submitted order as failed, and a retry would place a
    duplicate trade."""
    browser = Mock(
        settings=ClientSettings(),
        click=AsyncMock(),
        wait_for_loading=AsyncMock(),
        wait_for_selector=AsyncMock(),
    )
    order = market_buy(dry=False)

    await AsyncTradingModule(browser)._execute_order(order)

    browser.wait_for_selector.assert_awaited_once_with(
        preview.SUCCESS_MESSAGE,
        timeout_ms=45000,
    )
    assert order.executed
