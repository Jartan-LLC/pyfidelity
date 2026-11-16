"""Unit tests for selecting the account on the trade ticket.

These tests run offline - mocked browser, no credentials.
"""

from unittest.mock import AsyncMock, Mock, call

import pytest

from pyfidelity.config import config
from pyfidelity.core.trading import AsyncTradingModule
from pyfidelity.exceptions import BrowserError, TradingError

pytestmark = [pytest.mark.unit, pytest.mark.trading, pytest.mark.asyncio]

ACCOUNT = "Z12345678"
DROPDOWN = config.SELECTORS["account_dropdown"]
OPTIONS = config.SELECTORS["account_options"]


def browser_listing(*option_texts: list[str]) -> Mock:
    """A browser whose open account dropdown shows each list of texts in turn."""
    return Mock(
        goto=AsyncMock(),
        click=AsyncMock(),
        reload_page=AsyncMock(),
        wait_for_selector=AsyncMock(),
        get_texts=AsyncMock(side_effect=option_texts),
    )


async def test_clicks_the_option_naming_the_account_by_its_position():
    browser = browser_listing(["Individual X87654321", f"Roth IRA {ACCOUNT.lower()}"])

    await AsyncTradingModule(browser)._select_account(ACCOUNT)

    assert browser.click.await_args_list == [call(DROPDOWN), call(f"{OPTIONS} >> nth=1")]
    browser.get_texts.assert_awaited_with(OPTIONS)
    browser.reload_page.assert_not_awaited()


async def test_reloads_once_when_no_option_names_the_account():
    browser = browser_listing([], [f"Individual {ACCOUNT}"])

    await AsyncTradingModule(browser)._select_account(ACCOUNT)

    assert browser.mock_calls == [
        call.click(DROPDOWN),
        call.get_texts(OPTIONS),
        call.reload_page(),
        call.click(DROPDOWN),
        call.wait_for_selector(OPTIONS),
        call.get_texts(OPTIONS),
        call.click(f"{OPTIONS} >> nth=0"),
    ]


async def test_raises_trading_error_when_the_account_is_still_missing_after_the_reload():
    browser = browser_listing(["Individual X87654321"], ["Individual X87654321"])

    with pytest.raises(TradingError) as excinfo:
        await AsyncTradingModule(browser).get_current_price("AAPL", ACCOUNT)

    assert str(excinfo.value) == "Account ***5678 is not in the trade ticket's account list"
    assert excinfo.value.context == {"account_number": ACCOUNT, "account_not_found": True}
    browser.reload_page.assert_awaited_once()
    assert browser.click.await_args_list == [call(DROPDOWN), call(DROPDOWN)]


async def test_raises_browser_error_when_no_option_appears_after_the_reload():
    browser = browser_listing([])
    browser.wait_for_selector.side_effect = BrowserError(
        "Browser operation 'wait_for_selector' failed", operation="wait_for_selector"
    )

    with pytest.raises(BrowserError):
        await AsyncTradingModule(browser).get_current_price("AAPL", ACCOUNT)

    browser.reload_page.assert_awaited_once()
    assert browser.click.await_args_list == [call(DROPDOWN), call(DROPDOWN)]
