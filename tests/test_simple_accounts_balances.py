"""Unit tests for the balances get_simple_accounts reads from the transfer page.

An unreadable balance cell must fail the call: reported as 0, it cannot be told
from an empty account.

These tests run offline - no real browser, no credentials.
"""

from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity.async_client import FidelityAsyncClient
from pyfidelity.config import config
from pyfidelity.core.accounts import AsyncAccountModule
from pyfidelity.exceptions import AccountError

TOTAL = config.SELECTORS["total_account_value"]
CASH = config.SELECTORS["cash_available_withdraw"]

UNREADABLE = ["", "--", "n/a", "$NaN"]


def module_reading(total_text, cash_text):
    """An account module whose transfer page lists one account with these balances."""
    option = Mock()
    option.inner_text = AsyncMock(return_value="Individual (Z12345678)")
    option.get_attribute = AsyncMock(return_value="0")

    dropdown = Mock()
    dropdown.locator.return_value.all = AsyncMock(return_value=[option])
    dropdown.select_option = AsyncMock()

    texts = {TOTAL: total_text, CASH: cash_text}
    browser = Mock(url="https://example.test/transfer")
    browser.goto = AsyncMock()
    browser.wait_for_loading = AsyncMock()
    browser.get_by_label.return_value = dropdown
    browser.wait_for_selector = AsyncMock()
    browser.is_visible = AsyncMock(side_effect=lambda selector: selector == TOTAL)
    browser.get_text = AsyncMock(side_effect=lambda selector: texts[selector])
    return AsyncAccountModule(browser)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_readable_balances_are_reported():
    """Amounts, including negatives in parentheses, become Decimal balances."""
    module = module_reading("$1,234.56", "($500.00)")

    (account,) = await module.get_simple_accounts()

    assert account.account_number == "Z12345678"
    assert account.total_value == Decimal("1234.56")
    assert account.available_cash == Decimal("-500.00")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_a_zero_balance_is_reported():
    """A real $0.00 is an amount, not an unreadable cell."""
    module = module_reading("$0.00", "$0.00")

    (account,) = await module.get_simple_accounts()

    assert account.total_value == Decimal("0")
    assert account.available_cash == Decimal("0")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("text", UNREADABLE)
async def test_unreadable_total_raises(text):
    """An unreadable total value raises instead of reading as $0."""
    module = module_reading(text, "$500.00")

    with pytest.raises(AccountError) as excinfo:
        await module.get_simple_accounts()

    context = excinfo.value.context
    assert context["field"] == "total_value"
    assert context["text"] == text
    assert context["account_number"] == "Z12345678"
    assert context["selector"] == TOTAL
    assert context["url"] == "https://example.test/transfer"


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("text", UNREADABLE)
async def test_unreadable_cash_raises(text):
    """Unreadable available cash raises instead of reading as $0."""
    module = module_reading("$1,234.56", text)

    with pytest.raises(AccountError) as excinfo:
        await module.get_simple_accounts()

    context = excinfo.value.context
    assert context["field"] == "available_cash"
    assert context["text"] == text
    assert context["account_number"] == "Z12345678"
    assert context["selector"] == CASH
    assert context["url"] == "https://example.test/transfer"


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_accounts_raises_on_an_unreadable_balance():
    """get_accounts fails before downloading positions."""
    module = module_reading("--", "$500.00")
    module.get_positions = AsyncMock()

    with pytest.raises(AccountError):
        await module.get_accounts()

    module.get_positions.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_account_numbers_reads_no_balance():
    """Account numbers come from the dropdown alone."""
    module = module_reading("", "")

    assert await module.get_account_numbers() == ["Z12345678"]
    module.browser.get_text.assert_not_awaited()
    module.browser.get_by_label.return_value.select_option.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_current_price_without_an_account_ignores_unreadable_balances():
    """The quote uses the first listed account, whatever its balances show."""
    client = FidelityAsyncClient()
    client.auth = Mock(is_authenticated=True)
    client.accounts = module_reading("", "$NaN")
    client.trading = Mock(get_current_price=AsyncMock(return_value=Decimal("1.23")))

    assert await client.get_current_price("AAPL") == Decimal("1.23")

    client.trading.get_current_price.assert_awaited_once_with("AAPL", "Z12345678")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    "text,value",
    [
        ("$1,234.56", Decimal("1234.56")),
        ("($500.00)", Decimal("-500.00")),
        ("", Decimal("0")),
        ("--", Decimal("0")),
        ("n/a", Decimal("0")),
    ],
)
def test_positions_helper_still_reads_unreadable_text_as_zero(text, value):
    """The positions CSV helper keeps its 0 for placeholder fields."""
    module = AsyncAccountModule(Mock())

    assert module._clean_currency_value(text) == value
