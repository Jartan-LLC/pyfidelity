"""Unit tests for selecting the account on the trade ticket.

These tests run offline - mocked browser, no credentials.
"""

from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, Mock, call

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from pyfidelity.config import config
from pyfidelity.core.trading import AsyncTradingModule
from pyfidelity.exceptions import TradingError
from pyfidelity.models.order import Order, OrderAction, OrderType

pytestmark = [pytest.mark.unit, pytest.mark.trading, pytest.mark.asyncio]

ACCOUNT = "Z12345678"
DROPDOWN = config.SELECTORS["account_dropdown"]
OPTIONS = config.SELECTORS["account_options"]
WAIT = config.timeouts.element_wait


def browser_with_option(*, showing: bool, appears_after_reload: bool = True) -> tuple[Mock, Mock]:
    """A mocked browser and the account option its filtered locator resolves to.

    `showing` sets whether the option is visible when the dropdown first opens;
    `appears_after_reload` sets whether the wait for it after the reload succeeds.
    """
    option = Mock(
        is_visible=AsyncMock(return_value=showing),
        wait_for=AsyncMock(
            side_effect=None if appears_after_reload else PlaywrightTimeoutError("Timeout")
        ),
        click=AsyncMock(),
    )
    options = Mock()
    options.filter.return_value.first = option
    browser = Mock(
        goto=AsyncMock(),
        click=AsyncMock(),
        reload_page=AsyncMock(),
        locator=AsyncMock(return_value=options),
    )
    return browser, option


async def test_clicks_the_option_filtered_by_the_account_text():
    browser, option = browser_with_option(showing=True)

    await AsyncTradingModule(browser)._select_account(ACCOUNT)

    browser.click.assert_awaited_once_with(DROPDOWN)
    browser.locator.assert_awaited_once_with(OPTIONS)
    browser.locator.return_value.filter.assert_called_once_with(has_text=ACCOUNT)
    option.click.assert_awaited_once_with(timeout=WAIT)
    option.wait_for.assert_not_awaited()
    browser.reload_page.assert_not_awaited()


async def test_reloads_once_and_waits_for_the_option_when_it_is_not_showing():
    browser, option = browser_with_option(showing=False)
    steps = Mock()
    steps.attach_mock(browser.click, "click")
    steps.attach_mock(browser.reload_page, "reload_page")
    steps.attach_mock(option.wait_for, "wait_for")
    steps.attach_mock(option.click, "option_click")

    await AsyncTradingModule(browser)._select_account(ACCOUNT)

    assert steps.mock_calls == [
        call.click(DROPDOWN),
        call.reload_page(),
        call.click(DROPDOWN),
        call.wait_for(timeout=WAIT),
        call.option_click(timeout=WAIT),
    ]


def dry_order(trading: AsyncTradingModule) -> Awaitable[Any]:
    return trading.place_order(
        Order(
            account_number=ACCOUNT,
            symbol="AAPL",
            quantity=Decimal(1),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
            dry=True,
        )
    )


def price_quote(trading: AsyncTradingModule) -> Awaitable[Any]:
    return trading.get_current_price("AAPL", ACCOUNT)


@pytest.mark.parametrize("operation", [dry_order, price_quote])
async def test_raises_trading_error_when_the_option_does_not_appear_after_the_reload(
    operation: Callable[[AsyncTradingModule], Awaitable[Any]],
):
    browser, option = browser_with_option(showing=False, appears_after_reload=False)

    with pytest.raises(TradingError) as excinfo:
        await operation(AsyncTradingModule(browser))

    assert str(excinfo.value) == "Account ***5678 is not in the trade ticket's account list"
    assert excinfo.value.context == {"account_number": ACCOUNT, "account_not_found": True}
    browser.reload_page.assert_awaited_once()
    option.click.assert_not_awaited()
