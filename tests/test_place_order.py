"""Unit tests for placing an order: the refusal of bad order input, what the ticket gets,
the OrderResult that comes back and the confirmation wait.

These tests run offline - mocked browser, no credentials.
"""

import dataclasses
import inspect
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, Mock, call, patch

import pytest

from pyfidelity import (
    FidelityAsyncClient,
    Order,
    OrderAction,
    OrderOutcome,
    OrderResult,
    OrderType,
    ValidationError,
)
from pyfidelity._core._ticket_entry import EnteredOrder
from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._pages import preview, ticket
from pyfidelity._settings import ClientSettings
from tests.mocked_ticket import MockedTicket, browser_on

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


def ticket_quoting(last_price: str, *, old: bool = False) -> Mock:
    """A browser on either trade ticket, which lists the account and quotes `last_price`."""
    return browser_on(MockedTicket("X12345678", last_price=last_price, old=old))


def ticket_through_the_preview(*, old: bool = False) -> Mock:
    """A browser on either ticket, whose preview shows a purchase of AAPL in X12345678."""
    return ticket_quoting("$150.00", old=old)


def client_on(browser: Mock) -> FidelityAsyncClient:
    """A client that reports itself logged in, with its real trading module on `browser`."""
    client = FidelityAsyncClient()
    client._auth = Mock(is_authenticated=True)
    client._trading = AsyncTradingModule(browser)
    return client


def clicks_on(browser: Mock, selector: str) -> int:
    return sum(c.args == (selector,) for c in browser.click.await_args_list)


def limit_buy(limit_price: str, **fields: Any) -> Order:
    return dataclasses.replace(
        market_buy(**fields), order_type=OrderType.LIMIT, limit_price=Decimal(limit_price)
    )


EACH_TICKET = pytest.mark.parametrize("old", [False, True], ids=["new-ticket", "old-ticket"])


@pytest.mark.parametrize("owner", [FidelityAsyncClient, AsyncTradingModule])
async def test_the_docs_say_that_orders_are_day_orders(owner: type):
    assert "Day orders" in (vars(owner)["place_order"].__doc__ or "")


@pytest.mark.parametrize(
    ("error", "warning"),
    [
        ("OrderMayBePlacedError", "may have been placed"),
        ("asyncio.CancelledError", "may leave a placed order"),
    ],
)
async def test_the_docs_warn_of_an_order_that_may_be_placed(error: str, warning: str):
    raises = (inspect.getdoc(FidelityAsyncClient.place_order) or "").split("\nRaises:\n")[1]
    # Each entry of the section starts at its own indentation, and its other lines deeper.
    entries = [" ".join(entry.split()) for entry in re.split(r"\n {4}(?=\S)", f"\n{raises}")]
    (entry,) = (entry for entry in entries if entry.startswith(f"{error}:"))

    assert warning in entry
    assert "check the account's orders before placing it again" in entry


# --- What the caller passes ---


@pytest.mark.parametrize(
    ("field", "value"),
    [
        *(
            pytest.param(field, value, id=f"{field}-{type(value).__name__}")
            for field in ("quantity", "action", "order_type", "limit_price")
            for value in ("7351", 7351, 7351.0, True)
        ),
        ("quantity", None),
        ("action", None),
        ("order_type", None),
    ],
)
async def test_an_order_changed_to_another_type_is_refused(field: str, value: object):
    browser = ticket_through_the_preview()
    order = market_buy()
    setattr(order, field, value)

    with pytest.raises(
        ValidationError, match=rf"^Order\.{field} must be .*not {type(value).__name__}$"
    ):
        await client_on(browser).place_order(order)

    assert browser.mock_calls == []


@pytest.mark.parametrize(
    "fields",
    [
        *(
            {field: Decimal(number)}
            for field in ("quantity", "limit_price")
            for number in ("NaN", "sNaN", "Infinity", "-Infinity", "0")
        ),
        {"limit_price": None},
        {"symbol": "not a symbol"},
        {"symbol": ""},
        {"account_number": ""},
    ],
    ids=str,
)
async def test_a_value_no_ticket_takes_is_refused_before_the_browser_is_used(
    fields: dict[str, Any],
):
    browser = ticket_through_the_preview()
    order = dataclasses.replace(limit_buy("150.00"), **fields)

    with pytest.raises(ValidationError):
        await client_on(browser).place_order(order)

    assert browser.mock_calls == []


@pytest.mark.parametrize("limit_price", ["5", "0", "NaN"])
async def test_a_market_order_with_a_limit_price_is_refused_before_the_browser_is_used(
    limit_price: str,
):
    browser = ticket_through_the_preview()

    with pytest.raises(ValidationError) as excinfo:
        await client_on(browser).place_order(market_buy(limit_price=Decimal(limit_price)))

    message = str(excinfo.value)
    assert "limit_price" in message
    assert "limit order" in message
    assert browser.mock_calls == []


@pytest.mark.parametrize("dry", ["false", "", 1, 0, None], ids=repr)
async def test_a_dry_that_is_no_bool_is_refused_before_the_browser_is_used(dry: Any):
    browser = ticket_through_the_preview()

    with pytest.raises(ValidationError, match="Invalid dry"):
        await client_on(browser).place_order(market_buy(dry=dry))

    assert browser.mock_calls == []


async def test_only_an_order_can_be_placed():
    browser = ticket_through_the_preview()
    client = client_on(browser)
    earlier = await client.place_order(market_buy())
    browser.reset_mock()

    others: list[Any] = [earlier, dataclasses.asdict(earlier.request), None]
    for argument in others:
        with pytest.raises(ValidationError) as excinfo:
            await client.place_order(argument)

        name = type(argument).__name__
        assert str(excinfo.value) == f"place_order() takes an Order, not {name}"

    assert browser.mock_calls == []


# --- What comes back ---


@EACH_TICKET
async def test_a_dry_order_is_previewed(old: bool):
    browser = ticket_through_the_preview(old=old)

    result = await client_on(browser).place_order(market_buy())

    assert result.outcome is OrderOutcome.PREVIEWED
    assert result.placed_at is None
    assert result.confirmation_number is None
    assert clicks_on(browser, preview.PREVIEW_BUTTON) == 1
    assert clicks_on(browser, preview.VISIBLE_PLACE_ORDER_BUTTON) == 0


@EACH_TICKET
async def test_a_live_order_is_placed(old: bool):
    browser = ticket_through_the_preview(old=old)
    confirmed: list[datetime] = []

    async def wait_for_selector(selector: str, **_: object) -> None:
        if selector == preview.SUCCESS_MESSAGE:
            confirmed.append(datetime.now(UTC))

    browser.wait_for_selector = AsyncMock(side_effect=wait_for_selector)

    result = await client_on(browser).place_order(market_buy(dry=False))

    assert result.outcome is OrderOutcome.PLACED
    assert result.placed_at is not None
    assert result.placed_at.tzinfo is UTC
    (confirmed_at,) = confirmed
    assert confirmed_at <= result.placed_at <= datetime.now(UTC)
    assert result.confirmation_number is None
    assert clicks_on(browser, preview.VISIBLE_PLACE_ORDER_BUTTON) == 1


@EACH_TICKET
@pytest.mark.parametrize("dry", [True, False], ids=["dry", "live"])
@pytest.mark.parametrize(
    ("asked", "typed"), [("150.256", "150.256"), ("150.2500", "150.25"), ("0.05", "0.05")]
)
async def test_the_result_holds_the_price_on_the_ticket_apart_from_the_one_asked(
    old: bool, dry: bool, asked: str, typed: str
):
    browser = ticket_through_the_preview(old=old)

    result = await client_on(browser).place_order(limit_buy(asked, dry=dry))

    price_input = ticket.OLD_LIMIT_PRICE_INPUT if old else ticket.LIMIT_PRICE_INPUT
    assert browser.type_text.await_args_list[-1].args == (price_input, typed)
    assert result.entered_order_type is OrderType.LIMIT
    # As text, since Decimal("150.25") equals Decimal("150.2500").
    assert str(result.entered_limit_price) == typed
    assert str(result.request.limit_price) == asked


@EACH_TICKET
async def test_a_limit_price_above_the_highest_stock_price_is_entered(old: bool):
    """The highest-priced listed stock trades above $600,000 a share."""
    browser = ticket_through_the_preview(old=old)

    result = await client_on(browser).place_order(limit_buy("750000.00"))

    assert result.entered_limit_price == Decimal(750000)


@EACH_TICKET
async def test_a_market_order_enters_no_limit_price(old: bool):
    browser = ticket_through_the_preview(old=old)

    result = await client_on(browser).place_order(market_buy())

    assert result.entered_order_type is OrderType.MARKET
    assert result.entered_limit_price is None


async def test_the_result_holds_the_order_as_asked():
    browser = ticket_through_the_preview()
    order = dataclasses.replace(market_buy(), account_number="x1234-5678", symbol=" aapl")
    before = dataclasses.replace(order)

    result = await client_on(browser).place_order(order)

    assert order == before
    assert result.request is not order
    assert result.request == dataclasses.replace(before, created_at=result.request.created_at)
    # The ticket lists the account only in this form, so its selection got it.
    assert browser.fill.await_args_list[0] == call(ticket.SYMBOL_INPUT, "AAPL")
    # The preview shows the account and the symbol only in this form, so its check got them.
    assert result.outcome is OrderOutcome.PREVIEWED


async def test_the_request_is_stamped_when_the_order_has_no_created_at():
    result = await client_on(ticket_through_the_preview()).place_order(market_buy())

    assert result.request.created_at is not None
    assert result.request.created_at.tzinfo is UTC


async def test_the_request_keeps_a_given_created_at():
    created = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

    result = await client_on(ticket_through_the_preview()).place_order(
        market_buy(created_at=created)
    )

    assert result.request.created_at == created


# --- What the ticket takes ---


@pytest.mark.parametrize("option", ["push_penny", "extended_hours"])
async def test_order_has_no_penny_stock_or_extended_hours_option(option: str):
    with pytest.raises(TypeError, match=option):
        market_buy(**{option: True})


async def place_past_the_preview_check(browser: Mock, order: Order) -> OrderResult:
    """Place `order` with the preview check left out: these tests are about the ticket."""
    with patch("pyfidelity._core.trading.check_preview", AsyncMock()):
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
    browser.type_text.assert_not_awaited()
    # Which ticket Fidelity serves is checked just before the first field is set.
    assert call(ticket.ACTION_BUY) not in browser.is_visible.await_args_list


@pytest.mark.parametrize("limit_price", [None, Decimal(0)])
async def test_limit_order_without_a_price_is_refused_before_the_browser_is_used(
    limit_price: Decimal | None,
):
    browser = ticket_quoting("$150.00")
    order = dataclasses.replace(market_buy(), order_type=OrderType.LIMIT, limit_price=limit_price)

    with pytest.raises(ValidationError, match="limit_price must be set"):
        await place_past_the_preview_check(browser, order)

    browser.goto.assert_not_awaited()


async def test_limit_order_under_a_dollar_is_entered_at_the_callers_price():
    browser = ticket_quoting("$0.50")
    order = dataclasses.replace(
        market_buy(), order_type=OrderType.LIMIT, limit_price=Decimal("0.49")
    )

    result = await place_past_the_preview_check(browser, order)

    assert result.entered_order_type is OrderType.LIMIT
    assert result.entered_limit_price == Decimal("0.49")
    browser.click.assert_any_await(ticket.ORDER_TYPE_LIMIT)
    assert browser.type_text.await_args_list[-1].args == (ticket.LIMIT_PRICE_INPUT, "0.49")


async def test_market_order_at_exactly_a_dollar_is_entered_as_a_market_order():
    browser = ticket_quoting("$1.00")

    result = await place_past_the_preview_check(browser, market_buy())

    assert result.entered_order_type is OrderType.MARKET
    browser.click.assert_any_await(ticket.ORDER_TYPE_MARKET)


async def test_entering_a_symbol_clicks_its_own_suggestion():
    browser = ticket_quoting("$150.00")

    await place_past_the_preview_check(browser, dataclasses.replace(market_buy(), symbol="aapl"))

    browser.click.assert_any_await(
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
    entered = EnteredOrder(
        account_number="X12345678",
        symbol="AAPL",
        action=OrderAction.BUY,
        quantity=Decimal(1),
        order_type=OrderType.MARKET,
        limit_price=None,
        time_in_force="Day",
    )

    result = await AsyncTradingModule(browser)._execute_order(market_buy(dry=False), entered)

    browser.wait_for_selector.assert_awaited_once_with(
        preview.SUCCESS_MESSAGE,
        timeout_ms=45000,
    )
    assert result.placed_at is not None
    assert result.placed_at.tzinfo is UTC
