"""Unit tests for the balances get_simple_accounts reads from the transfer page.

A balance is never reported as a made-up $0: an amount is a Decimal, a balance
Fidelity shows as a placeholder ("--") is None, and a cell that stays empty or
shows a non-finite amount fails the call, or, with allow_unreadable_balances,
is None with its error kept in the account's balance_errors.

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
from pyfidelity.exceptions import AccountError, AuthenticationError, BrowserError
from pyfidelity.models.account import Account, AccountType

TOTAL = config.SELECTORS["total_account_value"]
CASH = config.SELECTORS["cash_available_withdraw"]
URL = "https://example.test/transfer"

PLACEHOLDERS = ["--", "n/a"]
UNREADABLE = ["", "   ", "$NaN", "Infinity", "-Inf"]


@pytest.fixture(autouse=True)
def no_balance_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Re-read balance cells without sleeping between tries."""
    monkeypatch.setattr(accounts_module, "BALANCE_READ_INTERVAL", 0)


def transfer_page(
    *accounts: tuple[str, dict[str, list[str]]],
) -> tuple[AsyncAccountModule, Mock]:
    """
    An account module whose transfer page lists the given accounts.

    Each account is (number, {selector: texts}). The page shows the selected
    account's texts one read at a time, repeating the last one, as a cell that
    fills in after the selection would.
    """
    options: list[Mock] = []
    shown: dict[str, dict[str, list[str]]] = {}
    for index, (number, texts) in enumerate(accounts):
        option = Mock()
        option.inner_text = AsyncMock(return_value=f"Individual ({number})")
        option.get_attribute = AsyncMock(return_value=str(index))
        options.append(option)
        shown[str(index)] = {selector: list(seq) for selector, seq in texts.items()}

    selected: dict[str, dict[str, list[str]]] = {}

    async def select_option(value: str) -> None:
        selected["texts"] = shown[value]

    async def get_text(selector: str) -> str:
        texts = selected["texts"][selector]
        return texts.pop(0) if len(texts) > 1 else texts[0]

    def shows(selector: str) -> bool:
        return selector == TOTAL

    dropdown = Mock()
    dropdown.locator.return_value.all = AsyncMock(return_value=options)
    dropdown.select_option = AsyncMock(side_effect=select_option)

    browser = Mock(url=URL)
    browser.goto = AsyncMock()
    browser.wait_for_loading = AsyncMock()
    browser.get_by_label.return_value = dropdown
    browser.wait_for_selector = AsyncMock()
    browser.is_visible = AsyncMock(side_effect=shows)
    browser.get_text = AsyncMock(side_effect=get_text)
    return AsyncAccountModule(browser), browser


def one_account(total: str, cash: str) -> tuple[AsyncAccountModule, Mock]:
    """A transfer page with one account showing these balance texts."""
    return transfer_page(("Z12345678", {TOTAL: [total], CASH: [cash]}))


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_readable_balances_are_reported():
    """Amounts, including negatives in parentheses, become Decimal balances."""
    module, _ = one_account("$1,234.56", "($500.00)")

    (account,) = await module.get_simple_accounts()

    assert account.account_number == "Z12345678"
    assert account.total_value == Decimal("1234.56")
    assert account.available_cash == Decimal("-500.00")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_a_zero_balance_is_reported():
    """A real $0.00 is an amount, not an unreadable cell."""
    module, _ = one_account("$0.00", "$0.00")

    (account,) = await module.get_simple_accounts()

    assert account.total_value == Decimal(0)
    assert account.available_cash == Decimal(0)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_a_balance_that_fills_in_late_is_read():
    """A cell that is empty, then shows "--", then an amount, gives the amount."""
    module, _ = transfer_page(("Z12345678", {TOTAL: ["", "--", "$1,234.56"], CASH: ["$500.00"]}))

    (account,) = await module.get_simple_accounts()

    assert account.total_value == Decimal("1234.56")
    assert account.available_cash == Decimal("500.00")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("text", PLACEHOLDERS)
async def test_a_balance_fidelity_does_not_show_is_none(
    text: str, caplog: pytest.LogCaptureFixture
):
    """A cell that keeps showing a placeholder is None, not $0, and is logged."""
    module, browser = one_account(text, "$500.00")

    with caplog.at_level(logging.WARNING, logger=accounts_module.__name__):
        (account,) = await module.get_simple_accounts()

    assert account.total_value is None
    assert account.available_cash == Decimal("500.00")
    assert browser.get_text.await_count == (accounts_module.BALANCE_READ_ATTEMPTS + 1)
    (record,) = [r for r in caplog.records if r.name == accounts_module.__name__]
    assert record.levelno == logging.WARNING
    assert "total_value" in record.getMessage()
    assert repr(text) in record.getMessage()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_cash_that_fills_in_late_is_read():
    """A cash cell that is empty at first gives the amount it then shows."""
    module, _ = transfer_page(("Z12345678", {TOTAL: ["$1,234.56"], CASH: ["", "", "$500.00"]}))

    (account,) = await module.get_simple_accounts()

    assert account.total_value == Decimal("1234.56")
    assert account.available_cash == Decimal("500.00")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_a_placeholder_that_turns_empty_raises():
    """The last read decides: a cell that goes from "--" to empty raises."""
    module, _ = transfer_page(("Z12345678", {TOTAL: ["--", ""], CASH: ["$500.00"]}))

    with pytest.raises(AccountError) as excinfo:
        await module.get_simple_accounts()

    assert excinfo.value.context["field"] == "total_value"
    assert excinfo.value.context["text"] == ""


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_an_account_without_balances_keeps_the_others():
    """A "--" account is listed with None balances, between readable accounts."""
    module, _ = transfer_page(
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
async def test_unreadable_total_raises(text: str):
    """A total that stays empty or is not finite raises instead of reading as $0."""
    module, _ = one_account(text, "$500.00")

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
async def test_unreadable_cash_raises(text: str):
    """Cash that stays empty or is not finite raises instead of reading as $0."""
    module, _ = one_account("$1,234.56", text)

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
    module, _ = one_account("", "$500.00")
    get_positions = AsyncMock()
    module.get_positions = get_positions

    with pytest.raises(AccountError):
        await module.get_accounts()

    get_positions.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_accounts_reports_a_balance_fidelity_does_not_show_as_none():
    """get_accounts keeps the account, with its positions, and a None balance."""
    module, _ = one_account("--", "$500.00")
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
    module, browser = transfer_page(
        ("Z11111111", {TOTAL: [""], CASH: [""]}),
        ("Z22222222", {TOTAL: [""], CASH: [""]}),
    )

    assert await module.get_account_numbers() == ["Z11111111", "Z22222222"]
    browser.get_text.assert_not_awaited()
    browser.get_by_label.return_value.select_option.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_current_price_without_an_account_ignores_unreadable_balances():
    """The quote uses the first listed account, whatever its balances show."""
    client = FidelityAsyncClient()
    client.auth = Mock(is_authenticated=True)
    client.accounts, _ = one_account("", "$NaN")
    client.trading = Mock(get_current_price=AsyncMock(return_value=Decimal("1.23")))

    assert await client.get_current_price("AAPL") == Decimal("1.23")

    client.trading.get_current_price.assert_awaited_once_with("AAPL", "Z12345678")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_allowed_unreadable_balance_keeps_every_account(caplog: pytest.LogCaptureFixture):
    """The unreadable total is None, its error is kept, the others read as usual."""
    module, _ = transfer_page(
        ("Z11111111", {TOTAL: ["$100.00"], CASH: ["$10.00"]}),
        ("Z22222222", {TOTAL: [""], CASH: ["$20.00"]}),
        ("Z33333333", {TOTAL: ["$300.00"], CASH: ["$30.00"]}),
    )

    with caplog.at_level(logging.WARNING, logger=accounts_module.__name__):
        accounts = await module.get_simple_accounts(allow_unreadable_balances=True)

    assert [(a.account_number, a.total_value, a.available_cash) for a in accounts] == [
        ("Z11111111", Decimal("100.00"), Decimal("10.00")),
        ("Z22222222", None, Decimal("20.00")),
        ("Z33333333", Decimal("300.00"), Decimal("30.00")),
    ]
    assert accounts[0].balance_errors == {}
    assert accounts[2].balance_errors == {}
    (error,) = accounts[1].balance_errors.values()
    assert isinstance(error, AccountError)
    assert accounts[1].balance_errors == {"total_value": error}
    assert error.context["field"] == "total_value"
    assert error.context["text"] == ""
    assert error.context["account_number"] == "Z22222222"
    assert error.context["selector"] == TOTAL
    (record,) = [r for r in caplog.records if r.name == accounts_module.__name__]
    assert record.levelno == logging.WARNING
    assert "total_value" in record.getMessage()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("allow_unreadable_balances", [True, False])
async def test_a_balance_cell_that_never_appears_raises_browser_error(
    allow_unreadable_balances: bool,
):
    """allow_unreadable_balances covers a cell that is there; a cell whose element never
    appears makes get_text() raise BrowserError, which the call passes on either way."""
    module, browser = one_account("$100.00", "$10.00")
    read = browser.get_text.side_effect

    async def cash_never_appears(selector: str) -> str:
        if selector == CASH:
            raise BrowserError(
                "Browser operation 'get_text' failed",
                operation="get_text",
                context={"selector": selector},
            )
        return await read(selector)

    browser.get_text.side_effect = cash_never_appears

    with pytest.raises(BrowserError):
        await module.get_simple_accounts(allow_unreadable_balances=allow_unreadable_balances)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_allowed_unreadable_balances_are_both_recorded():
    """An account whose total and cash both fail keeps an error for each."""
    module, _ = one_account("", "$NaN")

    (account,) = await module.get_simple_accounts(allow_unreadable_balances=True)

    assert account.total_value is None
    assert account.available_cash is None
    assert {name: error.context["text"] for name, error in account.balance_errors.items()} == {
        "total_value": "",
        "available_cash": "$NaN",
    }


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_allowed_unreadable_balances_tell_a_placeholder_apart():
    """A "--" balance is None without an error; an empty one is None with one."""
    module, _ = one_account("--", "")

    (account,) = await module.get_simple_accounts(allow_unreadable_balances=True)

    assert account.total_value is None
    assert account.available_cash is None
    assert "total_value" not in account.balance_errors
    assert "available_cash" in account.balance_errors


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_accounts_with_unreadable_balances_allowed_keeps_positions():
    """Every account gets its positions, the one with an unreadable balance too."""
    module, _ = transfer_page(
        ("Z11111111", {TOTAL: ["$100.00"], CASH: ["$10.00"]}),
        ("Z22222222", {TOTAL: ["$NaN"], CASH: ["$20.00"]}),
    )
    first, second = [Mock()], [Mock()]
    module.get_positions = AsyncMock(return_value={"Z11111111": first, "Z22222222": second})

    accounts = await module.get_accounts(allow_unreadable_balances=True)

    assert [a.positions for a in accounts] == [first, second]
    assert accounts[1].total_value is None
    assert list(accounts[1].balance_errors) == ["total_value"]


def signed_in_client(module: AsyncAccountModule) -> FidelityAsyncClient:
    """A client that counts as signed in and reads accounts from module."""
    client = FidelityAsyncClient()
    client.auth = Mock(is_authenticated=True)
    client.accounts = module
    return client


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get_accounts", "get_simple_accounts"])
async def test_client_passes_allow_unreadable_balances_on(method: str):
    """The client's account methods return every account when asked to."""
    module, _ = one_account("", "$500.00")
    module.get_positions = AsyncMock(return_value={})
    client = signed_in_client(module)

    (account,) = await getattr(client, method)(allow_unreadable_balances=True)

    assert account.total_value is None
    assert list(account.balance_errors) == ["total_value"]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get_accounts", "get_simple_accounts"])
async def test_client_raises_on_an_unreadable_balance_by_default(method: str):
    """Without allow_unreadable_balances, the client's account methods raise."""
    module, _ = one_account("", "$500.00")
    module.get_positions = AsyncMock(return_value={})
    client = signed_in_client(module)

    with pytest.raises(AccountError):
        await getattr(client, method)()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_client_get_account_numbers_reads_no_balance():
    """The client lists account numbers in dropdown order, reading no balance."""
    module, browser = transfer_page(
        ("Z11111111", {TOTAL: [""], CASH: [""]}),
        ("Z22222222", {TOTAL: [""], CASH: [""]}),
    )
    client = signed_in_client(module)

    assert await client.get_account_numbers() == ["Z11111111", "Z22222222"]
    browser.get_text.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_client_get_account_numbers_requires_authentication():
    """Without a session the client raises before touching the page."""
    module, browser = one_account("$1.00", "$1.00")
    client = FidelityAsyncClient()
    client.auth = Mock(is_authenticated=False)
    client.accounts = module

    with pytest.raises(AuthenticationError):
        await client.get_account_numbers()

    browser.goto.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.accounts
def test_an_account_built_without_balance_errors_has_none():
    """An Account built from the five required fields has no balance errors."""
    account = Account("Z12345678", "Individual", AccountType.INDIVIDUAL, Decimal(1), None)

    assert account.balance_errors == {}


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("$1,234.56", Decimal("1234.56")),
        ("($500.00)", Decimal("-500.00")),
        ("", Decimal(0)),
        ("--", Decimal(0)),
        ("n/a", Decimal(0)),
    ],
)
def test_positions_helper_still_reads_unreadable_text_as_zero(text: str, value: Decimal):
    """The positions CSV helper keeps its 0 for placeholder fields."""
    module = AsyncAccountModule(Mock())

    assert module._clean_currency_value(text) == value
