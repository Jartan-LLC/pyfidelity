"""Unit tests for the balances get_simple_accounts reads from the transfer page.

A balance is never reported as a made-up $0: an amount is a Decimal, a balance
Fidelity shows as a placeholder ("--") is None, and a cell that stays empty or
shows a non-finite amount fails the call.

These tests run offline - no real browser, no credentials.
"""

import logging
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity.async_client import FidelityAsyncClient
from pyfidelity.config import config
from pyfidelity.core import accounts as accounts_module
from pyfidelity.core.accounts import AsyncAccountModule
from pyfidelity.exceptions import AccountError

TOTAL = config.SELECTORS["total_account_value"]
CASH = config.SELECTORS["cash_available_withdraw"]
URL = "https://example.test/transfer"

PLACEHOLDERS = ["--", "n/a"]
UNREADABLE = ["", "   ", "$NaN", "Infinity", "-Inf"]


@pytest.fixture(autouse=True)
def no_balance_wait(monkeypatch):
    """Re-read balance cells without sleeping between tries."""
    monkeypatch.setattr(accounts_module, "BALANCE_READ_INTERVAL", 0)


def transfer_page(*accounts):
    """
    An account module whose transfer page lists the given accounts.

    Each account is (number, {selector: texts}). The page shows the selected
    account's texts one read at a time, repeating the last one, as a cell that
    fills in after the selection would.
    """
    options = []
    shown = {}
    for index, (number, texts) in enumerate(accounts):
        option = Mock()
        option.inner_text = AsyncMock(return_value=f"Individual ({number})")
        option.get_attribute = AsyncMock(return_value=str(index))
        options.append(option)
        shown[str(index)] = {selector: list(seq) for selector, seq in texts.items()}

    selected = {}

    async def select_option(value):
        selected["texts"] = shown[value]

    async def get_text(selector):
        texts = selected["texts"][selector]
        return texts.pop(0) if len(texts) > 1 else texts[0]

    dropdown = Mock()
    dropdown.locator.return_value.all = AsyncMock(return_value=options)
    dropdown.select_option = AsyncMock(side_effect=select_option)

    browser = Mock(url=URL)
    browser.goto = AsyncMock()
    browser.wait_for_loading = AsyncMock()
    browser.get_by_label.return_value = dropdown
    browser.wait_for_selector = AsyncMock()
    browser.is_visible = AsyncMock(side_effect=lambda selector: selector == TOTAL)
    browser.get_text = AsyncMock(side_effect=get_text)
    return AsyncAccountModule(browser)


def one_account(total, cash):
    """A transfer page with one account showing these balance texts."""
    return transfer_page(("Z12345678", {TOTAL: [total], CASH: [cash]}))


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_readable_balances_are_reported():
    """Amounts, including negatives in parentheses, become Decimal balances."""
    module = one_account("$1,234.56", "($500.00)")

    (account,) = await module.get_simple_accounts()

    assert account.account_number == "Z12345678"
    assert account.total_value == Decimal("1234.56")
    assert account.available_cash == Decimal("-500.00")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_a_zero_balance_is_reported():
    """A real $0.00 is an amount, not an unreadable cell."""
    module = one_account("$0.00", "$0.00")

    (account,) = await module.get_simple_accounts()

    assert account.total_value == Decimal("0")
    assert account.available_cash == Decimal("0")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_a_balance_that_fills_in_late_is_read():
    """A cell that is empty, then shows "--", then an amount, gives the amount."""
    module = transfer_page(
        ("Z12345678", {TOTAL: ["", "--", "$1,234.56"], CASH: ["$500.00"]})
    )

    (account,) = await module.get_simple_accounts()

    assert account.total_value == Decimal("1234.56")
    assert account.available_cash == Decimal("500.00")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("text", PLACEHOLDERS)
async def test_a_balance_fidelity_does_not_show_is_none(text, caplog):
    """A cell that keeps showing a placeholder is None, not $0, and is logged."""
    module = one_account(text, "$500.00")

    with caplog.at_level(logging.WARNING, logger=accounts_module.__name__):
        (account,) = await module.get_simple_accounts()

    assert account.total_value is None
    assert account.available_cash == Decimal("500.00")
    assert module.browser.get_text.await_count == (
        accounts_module.BALANCE_READ_ATTEMPTS + 1
    )
    (record,) = [r for r in caplog.records if r.name == accounts_module.__name__]
    assert record.levelno == logging.WARNING
    assert "total_value" in record.getMessage()
    assert repr(text) in record.getMessage()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_cash_that_fills_in_late_is_read():
    """A cash cell that is empty at first gives the amount it then shows."""
    module = transfer_page(
        ("Z12345678", {TOTAL: ["$1,234.56"], CASH: ["", "", "$500.00"]})
    )

    (account,) = await module.get_simple_accounts()

    assert account.total_value == Decimal("1234.56")
    assert account.available_cash == Decimal("500.00")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_a_placeholder_that_turns_empty_raises():
    """The last read decides: a cell that goes from "--" to empty raises."""
    module = transfer_page(("Z12345678", {TOTAL: ["--", ""], CASH: ["$500.00"]}))

    with pytest.raises(AccountError) as excinfo:
        await module.get_simple_accounts()

    assert excinfo.value.context["field"] == "total_value"
    assert excinfo.value.context["text"] == ""


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_an_account_without_balances_keeps_the_others():
    """A "--" account is listed with None balances, between readable accounts."""
    module = transfer_page(
        ("Z11111111", {TOTAL: ["$100.00"], CASH: ["$10.00"]}),
        ("222222222", {TOTAL: ["--"], CASH: ["--"]}),
        ("Z33333333", {TOTAL: ["$300.00"], CASH: ["$30.00"]}),
    )

    accounts = await module.get_simple_accounts()

    assert [(a.account_number, a.total_value, a.available_cash) for a in accounts] == [
        ("Z11111111", Decimal("100.00"), Decimal("10.00")),
        ("222222222", None, None),
        ("Z33333333", Decimal("300.00"), Decimal("30.00")),
    ]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("text", UNREADABLE)
async def test_unreadable_total_raises(text):
    """A total that stays empty or is not finite raises instead of reading as $0."""
    module = one_account(text, "$500.00")

    with pytest.raises(AccountError) as excinfo:
        await module.get_simple_accounts()

    context = excinfo.value.context
    assert context["field"] == "total_value"
    assert context["text"] == text
    assert context["account_number"] == "Z12345678"
    assert context["selector"] == TOTAL
    assert context["url"] == URL


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("text", UNREADABLE)
async def test_unreadable_cash_raises(text):
    """Cash that stays empty or is not finite raises instead of reading as $0."""
    module = one_account("$1,234.56", text)

    with pytest.raises(AccountError) as excinfo:
        await module.get_simple_accounts()

    context = excinfo.value.context
    assert context["field"] == "available_cash"
    assert context["text"] == text
    assert context["account_number"] == "Z12345678"
    assert context["selector"] == CASH
    assert context["url"] == URL


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_accounts_raises_on_an_unreadable_balance():
    """get_accounts fails before downloading positions."""
    module = one_account("", "$500.00")
    module.get_positions = AsyncMock()

    with pytest.raises(AccountError):
        await module.get_accounts()

    module.get_positions.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_accounts_reports_a_balance_fidelity_does_not_show_as_none():
    """get_accounts keeps the account, with its positions, and a None balance."""
    module = one_account("--", "$500.00")
    positions = [Mock()]
    module.get_positions = AsyncMock(return_value={"Z12345678": positions})

    (account,) = await module.get_accounts()

    assert account.total_value is None
    assert account.available_cash == Decimal("500.00")
    assert account.positions == positions


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_account_numbers_reads_no_balance():
    """Account numbers come from the dropdown alone, in its order."""
    module = transfer_page(
        ("Z11111111", {TOTAL: [""], CASH: [""]}),
        ("Z22222222", {TOTAL: [""], CASH: [""]}),
    )

    assert await module.get_account_numbers() == ["Z11111111", "Z22222222"]
    module.browser.get_text.assert_not_awaited()
    module.browser.get_by_label.return_value.select_option.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_current_price_without_an_account_ignores_unreadable_balances():
    """The quote uses the first listed account, whatever its balances show."""
    client = FidelityAsyncClient()
    client.auth = Mock(is_authenticated=True)
    client.accounts = one_account("", "$NaN")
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
