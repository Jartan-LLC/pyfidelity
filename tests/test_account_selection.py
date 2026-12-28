"""Unit tests for the steps that select the account on the trade ticket, and for keeping
its number out of selectors, errors and log records.

These tests run offline - mocked browser, no credentials. tests/test_ticket_entry.py
shows on a page which account is selected.
"""

import logging
from decimal import Decimal
from typing import Any
from unittest.mock import Mock, call

import pytest

from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._pages import session, ticket
from pyfidelity.exceptions import BrowserTimeoutError, TicketMismatchError
from pyfidelity.models.order import Order, OrderAction, OrderType
from tests.mocked_ticket import MockedTicket, browser_on

pytestmark = [pytest.mark.unit, pytest.mark.trading, pytest.mark.asyncio]

ACCOUNT = "Z12345678"
DIGITS = "12345678"
NICKNAME = "Individual"


def dry_order() -> Order:
    return Order(
        account_number=ACCOUNT,
        symbol="AAPL",
        quantity=Decimal(1),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
        dry=True,
    )


def account_steps(browser: Mock) -> list[Any]:
    """The calls on `browser` up to the click on the symbol field, page checks left out."""
    steps = [c for c in browser.mock_calls if c[0] != "is_visible"]
    return steps[: steps.index(call.click(ticket.SYMBOL_INPUT))]


async def test_the_ticket_is_reloaded_once_to_find_the_account():
    browser = browser_on(MockedTicket(ACCOUNT, listed=False))

    await AsyncTradingModule(browser).place_order(dry_order())

    options = call.locator(ticket.ACCOUNT_OPTIONS)
    assert account_steps(browser) == [
        call.goto(session.SUMMARY_URL),
        call.goto(ticket.TRADE_URL),
        call.click(ticket.ACCOUNT_DROPDOWN),
        options,
        call.reload_page(),
        call.click(ticket.ACCOUNT_DROPDOWN),
        options,
        call.click(ticket.nth_match(ticket.ACCOUNT_OPTIONS, 0)),
        # Seen, then confirmed.
        call.locator(ticket.SELECTED_ACCOUNT),
        call.locator(ticket.SELECTED_ACCOUNT),
    ]


async def test_a_listed_account_needs_no_reload_and_its_number_is_in_no_call():
    browser = browser_on(MockedTicket(ACCOUNT))

    await AsyncTradingModule(browser).place_order(dry_order())

    browser.reload_page.assert_not_awaited()
    assert DIGITS not in str(browser.mock_calls)


async def test_a_missing_account_is_named_by_its_suffix(caplog: pytest.LogCaptureFixture):
    browser = browser_on(MockedTicket("X00000001"))
    browser.settings = Mock(element_timeout_ms=1)

    with caplog.at_level(logging.DEBUG), pytest.raises(TicketMismatchError) as excinfo:
        await AsyncTradingModule(browser).place_order(dry_order())

    assert str(excinfo.value) == "Account ***5678 is not in the trade ticket's account list"
    assert excinfo.value.context == {"account_number": "***5678", "account_not_found": True}
    browser.reload_page.assert_awaited_once()
    assert_private(caplog, excinfo.value)


async def test_a_failed_click_on_the_account_names_neither_number_nor_nickname(
    caplog: pytest.LogCaptureFixture,
):
    browser = browser_on(MockedTicket(ACCOUNT))
    failure = BrowserTimeoutError("timed out")
    browser.click.side_effect = [None, failure]

    with caplog.at_level(logging.DEBUG), pytest.raises(BrowserTimeoutError) as excinfo:
        await AsyncTradingModule(browser).place_order(dry_order())

    assert excinfo.value is failure
    assert browser.click.await_args == call(ticket.nth_match(ticket.ACCOUNT_OPTIONS, 0))
    assert_private(caplog, excinfo.value)


def assert_private(caplog: pytest.LogCaptureFixture, error: Exception) -> None:
    written = [str(vars(error)), str(error)]
    written += [logging.Formatter().format(r) + str(r.__dict__["context"]) for r in caplog.records]
    assert len(written) > 2
    for text in written:
        assert DIGITS not in text
        assert NICKNAME not in text
