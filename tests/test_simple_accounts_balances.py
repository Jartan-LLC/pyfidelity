"""Unit tests for the accounts and balances get_simple_accounts reads from Fidelity.

The transfer page's own request lists every account with its balances. A balance is
never reported as a made-up $0: an amount is an exact Decimal, a balance Fidelity
reports without an amount (null, or no key) is None, and anything else fails the
call, or, with allow_unreadable_balances, is None with its error kept in the
account's balance_errors. A failed request fails the call either way.

These tests run offline - the page's fetch() is mocked, no credentials. Account
numbers and amounts are made up.
"""

import dataclasses
import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity._core import accounts as accounts_module
from pyfidelity._core.accounts import AsyncAccountModule
from pyfidelity._pages import accounts as accounts_page
from pyfidelity._pages import session
from pyfidelity._settings import ClientSettings
from pyfidelity.async_client import FidelityAsyncClient
from pyfidelity.exceptions import (
    AccountError,
    AccountPageChangedError,
    BrowserTimeoutError,
    PageChangedError,
    SessionExpiredError,
    SessionStateError,
)
from pyfidelity.models.account import Account
from pyfidelity.models.position import Position, PositionType

CSRF = "csrf-token-value"
OPENED_CSRF = "opened-page-token"
LOGIN_URL = "https://digital.fidelity.com/prgw/digital/login/full-page?AuthRedUrl=x"

# Raw JSON values a balance field can hold that are not amounts.
UNREADABLE = ['"1,234.56"', '""', "true", "false", "NaN", "Infinity", "-Infinity", '{"a": 1}', "[]"]


def entry(
    number: str,
    total: str | None = "100.00",
    cash: str | None = "10.00",
    *,
    name: str = "Individual",
) -> str:
    """One account of the response, as JSON text. A balance given as None is left out;
    other balances are raw JSON values ("12.5", "null", '"text"')."""
    fields: list[str] = []
    if total is not None:
        fields.append(f'"totalAcctVal": {total}')
    if cash is not None:
        fields.append(f'"totalAcctCashToWithdraw": {cash}')
    return (
        f'{{"acctNum": "{number}", "acctName": "{name}", "balanceDetail": {{{", ".join(fields)}}}}}'
    )


def body(*entries: str) -> str:
    """A response body listing the given accounts."""
    return f'{{"brokerageAcctDetails": [{", ".join(entries)}], "cryptoAcctDetails": []}}'


def transfer_html(token: str | None) -> str:
    """The transfer page's HTML as a fetch() of it returns it, with `token` in its meta tag."""
    meta = "" if token is None else f'<meta content="{token}" name="csrf-token">'
    return f'<html><head><meta name="viewport" content="x">{meta}</head><body></body></html>'


def transfer_page(  # noqa: PLR0913 -- one keyword per part of the page a test varies
    text: str,
    *,
    status: int = 200,
    response_url: str = accounts_page.TRANSFER_ELIGIBILITY_FROM_URL,
    html_token: str | None = CSRF,
    html_status: int = 200,
    html_url: str = accounts_page.TRANSFER_URL,
    token: str | None = OPENED_CSRF,
    page_url: str = session.SUMMARY_URL,
    opens_on: str | None = None,
) -> tuple[AsyncAccountModule, Mock]:
    """An account module whose browser is on `page_url` and whose transfer page answers
    its account request with `text`.

    A fetch() of the transfer page returns HTML holding `html_token`, from `html_url`.
    Opening the page lands on `opens_on` (the URL asked for if None), where the meta tag
    lookup finds `token`. browser.page_gets and browser.requests record the fetch()
    calls for the page and for the account endpoint.
    """
    browser = Mock(url=page_url, settings=ClientSettings())
    browser.wait_for_loading = AsyncMock()
    browser.page_gets = []
    browser.requests = []

    async def goto(url: str, *args: Any, **kwargs: Any) -> None:
        browser.url = opens_on or url

    async def evaluate(script: str, arg: Any) -> Any:
        if isinstance(arg, str):  # the opened page's CSRF meta tag lookup
            return token
        if arg["url"] == accounts_page.TRANSFER_URL:
            browser.page_gets.append(arg)
            answer = (html_status, "text/html", html_url, transfer_html(html_token))
        else:
            browser.requests.append(arg)
            answer = (status, "application/json", response_url, text)
        return dict(zip(("status", "contentType", "url", "text"), answer, strict=True)) | {
            "timedOut": False
        }

    browser.goto = AsyncMock(side_effect=goto)
    browser.page.evaluate = AsyncMock(side_effect=evaluate)
    return AsyncAccountModule(browser), browser


def by_number(accounts: list[Account]) -> dict[str, Account]:
    """Accounts keyed by number: pyfidelity guarantees no order."""
    return {account.account_number: account for account in accounts}


def one_account(total: str | None, cash: str | None) -> tuple[AsyncAccountModule, Mock]:
    """A transfer page listing one account with these raw JSON balances."""
    return transfer_page(body(entry("Z12345678", total, cash)))


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("total", "cash", "expected_total", "expected_cash"),
    [
        ("1234567.89", "0.1", "1234567.89", "0.10"),
        ("1000", "0", "1000.00", "0.00"),
        ("0.00", "-500.25", "0.00", "-500.25"),
        ("1E+2", "12.345678901234567890", "100.00", "12.345678901234567890"),
        ("1234.5", "-7", "1234.50", "-7.00"),
        ("0.0123", "-0.5", "0.0123", "-0.50"),
    ],
)
async def test_balances_keep_the_exact_amount_sent(
    total: str, cash: str, expected_total: str, expected_cash: str
):
    """Amounts become Decimals with the digits Fidelity sent, never via a float, with
    at least two decimal places, as the page's "$1,234.50" gave, and never rounded."""
    module, _ = one_account(total, cash)

    (account,) = await module.get_simple_accounts()

    assert account.account_number == "Z12345678"
    assert str(account.total_value) == expected_total
    assert str(account.cash_available_to_withdraw) == expected_cash
    assert account.balance_errors == {}


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_name_is_the_account_name_fidelity_sends():
    """The account's name is Fidelity's acctName, stripped, or empty when it sends none."""
    module, _ = transfer_page(
        body(
            entry("Z11111111", name="ROTH IRA"),
            entry("Z22222222", name=" Joint WROS "),
            '{"acctNum": "Z33333333", "balanceDetail": {}}',
        )
    )

    accounts = await module.get_simple_accounts()

    assert {n: a.account_name for n, a in by_number(accounts).items()} == {
        "Z11111111": "ROTH IRA",
        "Z22222222": "Joint WROS",
        "Z33333333": "",
    }


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_an_entry_without_an_account_number_is_skipped_with_a_warning(
    caplog: pytest.LogCaptureFixture,
):
    """The other accounts are returned, and a warning counts the skipped entry without
    naming any account."""
    module, _ = transfer_page(
        body(entry("Z11111111"), '{"acctName": "Individual", "balanceDetail": {}}')
    )

    with caplog.at_level(logging.WARNING, logger=accounts_module.__name__):
        accounts = await module.get_simple_accounts()

    assert [a.account_number for a in accounts] == ["Z11111111"]
    (record,) = [r for r in caplog.records if r.name == accounts_module.__name__]
    assert record.levelno == logging.WARNING
    assert "1 of 2" in record.getMessage()
    assert "1111" not in record.getMessage()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "account",
    [
        entry("Z12345678", "null", "10.00"),
        entry("Z12345678", None, "10.00"),
        '{"acctNum": "Z12345678", "acctName": "Individual", '
        '"balanceDetail": {"totalAcctVal": null, "totalAcctCashToWithdraw": 10.00}}',
    ],
    ids=["null", "absent", "null-literal"],
)
async def test_a_balance_without_an_amount_is_none(account: str, caplog: pytest.LogCaptureFixture):
    """A balance Fidelity reports without an amount is None, not $0, with no error kept,
    and the warning does not name the account."""
    module, _ = transfer_page(body(account))

    with caplog.at_level(logging.WARNING, logger=accounts_module.__name__):
        (account_read,) = await module.get_simple_accounts()

    assert account_read.total_value is None
    assert account_read.cash_available_to_withdraw == Decimal("10.00")
    assert account_read.balance_errors == {}
    (record,) = [r for r in caplog.records if r.name == accounts_module.__name__]
    assert record.levelno == logging.WARNING
    assert "total_value" in record.getMessage()
    assert "5678" not in record.getMessage()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("detail", ["", ', "balanceDetail": null'], ids=["absent", "null"])
async def test_an_account_without_balance_detail_has_none_balances(detail: str):
    """An account with no balanceDetail is listed with None balances, as a "--" account
    was, while another account has its balances."""
    module, _ = transfer_page(
        body(entry("Z11111111"), f'{{"acctNum": "Z12345678", "acctName": "Individual"{detail}}}')
    )

    account = by_number(await module.get_simple_accounts())["Z12345678"]

    assert (account.total_value, account.cash_available_to_withdraw) == (None, None)
    assert account.balance_errors == {}


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("detail", "value_type"),
    [('"1,234.56"', "str"), ("1234.56", "Decimal"), ("true", "bool"), ("[1234.56]", "list")],
)
async def test_a_balance_detail_that_is_not_an_object_is_unreadable(detail: str, value_type: str):
    """A balanceDetail that is there but not an object raises; with
    allow_unreadable_balances both balances are None with an error each. It has no
    balance field, so as the only account it raises balance_fields_missing even with
    allow_unreadable_balances."""
    unreadable = f'{{"acctNum": "Z12345678", "acctName": "x", "balanceDetail": {detail}}}'
    response = body(entry("Z11111111"), unreadable)

    module, _ = transfer_page(response)
    with pytest.raises(AccountPageChangedError) as excinfo:
        await module.get_simple_accounts()
    assert "234.56" not in f"{excinfo.value} {vars(excinfo.value)}"
    assert excinfo.value.context == {
        "account_number": "***5678",
        "field": "total_value",
        "value_type": value_type,
    }

    module, _ = transfer_page(response)
    account = by_number(await module.get_simple_accounts(allow_unreadable_balances=True))[
        "Z12345678"
    ]
    assert (account.total_value, account.cash_available_to_withdraw) == (None, None)
    assert {name: e.context["value_type"] for name, e in account.balance_errors.items()} == {
        "total_value": value_type,
        "cash_available_to_withdraw": value_type,
    }

    module, _ = transfer_page(body(unreadable))
    with pytest.raises(AccountPageChangedError) as excinfo:
        await module.get_simple_accounts(allow_unreadable_balances=True)
    assert excinfo.value.context["balance_fields_missing"] is True


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("kwargs", [{}, {"allow_unreadable_balances": True}])
@pytest.mark.parametrize(
    "accounts",
    [
        ['{"acctNum": "Z11111111"}', '{"acctNum": "Z22222222"}'],
        ['{"acctNum": "Z11111111", "balanceDetail": {}}'],
        ['{"acctNum": "Z11111111", "balanceDetail": null}'],
        [
            '{"acctNum": "Z11111111", "balanceDetail": {"totalValue": 1.00, "cash": 2.00}}',
            '{"acctNum": "Z22222222", "balanceDetail": {"totalValue": 3.00, "cash": 4.00}}',
        ],
        ['{"acctNum": "Z11111111", "balanceDetail": "n/a"}'],
    ],
    ids=["no-detail", "empty-detail", "null-detail", "renamed-keys", "detail-not-object"],
)
async def test_a_response_where_no_account_has_a_balance_field_raises(
    accounts: list[str], kwargs: dict[str, bool]
):
    """No balance key in any account means the response changed shape: get_simple_accounts
    and get_accounts raise instead of reporting every balance as None, with or without
    allow_unreadable_balances. get_account_numbers reads no balance and still lists them."""
    module, _ = transfer_page(body(*accounts))
    get_positions = AsyncMock()
    module.get_positions = get_positions

    for method in (module.get_simple_accounts, module.get_accounts):
        with pytest.raises(AccountPageChangedError) as excinfo:
            await method(**kwargs)
        assert excinfo.value.context["balance_fields_missing"] is True
        assert excinfo.value.context["account_count"] == len(accounts)
        assert excinfo.value.context["status_code"] == 200
        assert excinfo.value.context["url"] == accounts_page.TRANSFER_ELIGIBILITY_FROM_URL
    get_positions.assert_not_awaited()
    assert len(await module.get_account_numbers()) == len(accounts)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_null_balances_in_every_account_do_not_raise():
    """A balance key with a null value is a balance field: accounts whose balances are
    all null are listed with None balances, as "--" accounts were."""
    module, _ = transfer_page(
        body(entry("Z11111111", "null", "null"), entry("Z22222222", "null", None))
    )

    accounts = await module.get_simple_accounts()

    assert [(a.total_value, a.cash_available_to_withdraw) for a in accounts] == [
        (None, None),
        (None, None),
    ]
    assert all(a.balance_errors == {} for a in accounts)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_an_account_without_balances_keeps_the_others():
    """An account with null balances is listed with None balances, beside the others."""
    module, _ = transfer_page(
        body(
            entry("Z11111111", "100.00", "10.00"),
            entry("222222222", "null", "null"),
            entry("Z33333333", "300.00", "30.00"),
        )
    )

    accounts = by_number(await module.get_simple_accounts())

    assert {n: (a.total_value, a.cash_available_to_withdraw) for n, a in accounts.items()} == {
        "Z11111111": (Decimal("100.00"), Decimal("10.00")),
        "222222222": (None, None),
        "Z33333333": (Decimal("300.00"), Decimal("30.00")),
    }


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("value", UNREADABLE)
@pytest.mark.parametrize("field", ["total_value", "cash_available_to_withdraw"])
async def test_a_balance_that_is_not_an_amount_raises(field: str, value: str):
    """A string, a boolean, NaN, Infinity or a container raises instead of reading as $0."""
    if field == "total_value":
        module, _ = one_account(value, "10.00")
    else:
        module, _ = one_account("100.00", value)

    with pytest.raises(AccountPageChangedError) as excinfo:
        await module.get_simple_accounts()

    context = excinfo.value.context
    assert context["field"] == field
    assert context["account_number"] == "***5678"
    assert context["value_type"]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("value", "value_type"),
    [
        ('"1,234.56"', "str"),
        ("true", "bool"),
        ("NaN", "Decimal"),
        ('{"amount": "1,234.56"}', "dict"),
        ('["1,234.56"]', "list"),
    ],
)
async def test_an_unreadable_balance_is_named_by_field_and_type_never_by_value(
    value: str, value_type: str, caplog: pytest.LogCaptureFixture
):
    """The value could be the balance itself, so the error, raised or kept in
    balance_errors, and every log record leave it out."""
    module, _ = one_account(value, "10.00")

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(AccountPageChangedError) as excinfo:
            await module.get_simple_accounts()
        (account,) = await module.get_simple_accounts(allow_unreadable_balances=True)

    for error in (excinfo.value, account.balance_errors["total_value"]):
        assert "total_value" in str(error)
        assert value_type in str(error)
        assert error.context["field"] == "total_value"
        assert error.context["value_type"] == value_type
        assert "1,234.56" not in f"{error} {vars(error)}"
    records = [r for r in caplog.records if r.name.startswith("pyfidelity")]
    assert any("total_value" in r.getMessage() for r in records)
    formatter = logging.Formatter()
    assert [r for r in records if "1,234.56" in formatter.format(r) + str(r.__dict__)] == []


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_accounts_raises_on_an_unreadable_balance():
    """get_accounts fails before downloading positions."""
    module, _ = one_account('""', "10.00")
    get_positions = AsyncMock()
    module.get_positions = get_positions

    with pytest.raises(AccountError):
        await module.get_accounts()

    get_positions.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_accounts_reports_a_balance_without_an_amount_as_none():
    """get_accounts keeps the account, with its positions, and a None balance."""
    module, _ = one_account("null", "500.00")
    positions = [Mock()]
    module.get_positions = AsyncMock(return_value={"Z12345678": positions})

    (account,) = await module.get_accounts()

    assert account.total_value is None
    assert account.cash_available_to_withdraw == Decimal("500.00")
    assert account.positions == positions


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_the_request_is_the_transfer_pages_own():
    """From a page on Fidelity's origin, a GET of the transfer page's HTML for its CSRF
    token, then one POST to the account endpoint with that token and the page's feature
    flags; no navigation."""
    module, browser = one_account("1.00", "1.00")

    await module.get_simple_accounts()

    browser.goto.assert_not_awaited()
    (page_get,) = browser.page_gets
    assert page_get["method"] == "GET"
    assert page_get["headers"] == {"accept": "text/html"}
    (request,) = browser.requests
    assert request["url"] == accounts_page.TRANSFER_ELIGIBILITY_FROM_URL
    assert request["method"] == "POST"
    assert request["headers"]["csrf-token"] == CSRF
    assert request["headers"]["content-type"] == "application/json"
    assert request["body"] == (
        '{"isAccountV2Enabled": true, "isSE401KEnabled": true, "isPOAEnabled": true, '
        '"isBankWireOutModeEnabled": false, "isBankWireOutModeNewEligibleAccountsAPIEnabled": true, '
        '"isEFTOutModeEnabled": false, "isRMDHandoffOutModeEnabled": false}'
    )
    assert request["timeoutMs"] == 30000


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_account_numbers_reads_no_balance():
    """Every account with a number is listed, the same set get_simple_accounts() returns,
    and an unreadable balance raises nothing."""
    module, _ = transfer_page(
        body(
            entry("Z11111111", '"x"', "NaN"),
            entry("Z22222222", "1.00", "1.00"),
            '{"acctName": "no number"}',
            '{"acctNum": "", "acctName": "empty number"}',
            entry("Z33333333", "null", "null"),
        )
    )

    numbers = await module.get_account_numbers()

    assert sorted(numbers) == ["Z11111111", "Z22222222", "Z33333333"]
    accounts = await module.get_simple_accounts(allow_unreadable_balances=True)
    assert sorted(a.account_number for a in accounts) == sorted(numbers)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_allowed_unreadable_balance_keeps_every_account(caplog: pytest.LogCaptureFixture):
    """The unreadable total is None, its error is kept, the others read as usual."""
    module, _ = transfer_page(
        body(
            entry("Z11111111", "100.00", "10.00"),
            entry("Z22222222", '"--"', "20.00"),
            entry("Z33333333", "300.00", "30.00"),
        )
    )

    with caplog.at_level(logging.WARNING, logger=accounts_module.__name__):
        accounts = by_number(await module.get_simple_accounts(allow_unreadable_balances=True))

    assert {n: (a.total_value, a.cash_available_to_withdraw) for n, a in accounts.items()} == {
        "Z11111111": (Decimal("100.00"), Decimal("10.00")),
        "Z22222222": (None, Decimal("20.00")),
        "Z33333333": (Decimal("300.00"), Decimal("30.00")),
    }
    assert accounts["Z11111111"].balance_errors == {}
    assert accounts["Z33333333"].balance_errors == {}
    (error,) = accounts["Z22222222"].balance_errors.values()
    assert isinstance(error, AccountPageChangedError)
    assert accounts["Z22222222"].balance_errors == {"total_value": error}
    assert error.context["field"] == "total_value"
    assert error.context["value_type"] == "str"
    assert error.context["account_number"] == "***2222"
    (record,) = [r for r in caplog.records if r.name == accounts_module.__name__]
    assert record.levelno == logging.WARNING
    assert "total_value" in record.getMessage()
    assert "2222" not in record.getMessage()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_allowed_unreadable_balances_are_both_recorded():
    """An account whose total and cash both fail keeps an error for each."""
    module, _ = one_account("true", "NaN")

    (account,) = await module.get_simple_accounts(allow_unreadable_balances=True)

    assert account.total_value is None
    assert account.cash_available_to_withdraw is None
    assert {name: e.context["value_type"] for name, e in account.balance_errors.items()} == {
        "total_value": "bool",
        "cash_available_to_withdraw": "Decimal",
    }


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_allowed_unreadable_balances_tell_a_missing_amount_apart():
    """A null balance is None without an error; a string one is None with one."""
    module, _ = one_account("null", '""')

    (account,) = await module.get_simple_accounts(allow_unreadable_balances=True)

    assert account.total_value is None
    assert account.cash_available_to_withdraw is None
    assert "total_value" not in account.balance_errors
    assert "cash_available_to_withdraw" in account.balance_errors


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_accounts_with_unreadable_balances_allowed_keeps_positions():
    """Every account gets its positions, the one with an unreadable balance too."""
    module, _ = transfer_page(
        body(entry("Z11111111", "100.00", "10.00"), entry("Z22222222", "NaN", "20.00"))
    )
    first, second = [Mock()], [Mock()]
    module.get_positions = AsyncMock(return_value={"Z11111111": first, "Z22222222": second})

    accounts = by_number(await module.get_accounts(allow_unreadable_balances=True))

    assert {n: a.positions for n, a in accounts.items()} == {
        "Z11111111": first,
        "Z22222222": second,
    }
    assert accounts["Z22222222"].total_value is None
    assert list(accounts["Z22222222"].balance_errors) == ["total_value"]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_an_unreadable_amount_to_withdraw_is_reported_under_its_field_name():
    module, _ = one_account("100.00", "true")

    (account,) = await module.get_simple_accounts(allow_unreadable_balances=True)

    (field, error), *others = account.balance_errors.items()
    assert not others
    assert field == "cash_available_to_withdraw"
    assert field in error.message


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_every_balance_error_key_is_an_account_field():
    module, _ = one_account("true", "true")

    (account,) = await module.get_simple_accounts(allow_unreadable_balances=True)

    assert len(account.balance_errors) == 2
    assert account.balance_errors.keys() <= {f.name for f in dataclasses.fields(Account)}


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_simple_accounts_say_positions_were_not_read():
    module, _ = one_account("1.00", "1.00")

    (account,) = await module.get_simple_accounts()

    assert account.positions is None
    assert account.balances_as_of is None


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_accounts_have_a_list_of_positions_even_when_the_download_lists_none():
    module, _ = transfer_page(body(entry("Z11111111"), entry("Z22222222")))
    held = [Mock()]
    module.get_positions = AsyncMock(return_value={"Z11111111": held})

    accounts = by_number(await module.get_accounts())

    assert {n: a.positions for n, a in accounts.items()} == {"Z11111111": held, "Z22222222": []}
    assert {a.balances_as_of for a in accounts.values()} == {None}


# A failed request or an unusable response fails every account read, with or
# without allow_unreadable_balances.
READS: list[tuple[str, dict[str, bool]]] = [
    ("get_account_numbers", {}),
    ("get_simple_accounts", {}),
    ("get_simple_accounts", {"allow_unreadable_balances": True}),
]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "kwargs"), READS)
@pytest.mark.parametrize("status", [401, 403, 500, 503])
async def test_an_http_error_raises_account_error(method: str, kwargs: dict[str, Any], status: int):
    """An HTTP error raises AccountError with its status and the endpoint."""
    module, _ = transfer_page('{"error": "x"}', status=status)

    with pytest.raises(AccountError) as excinfo:
        await getattr(module, method)(**kwargs)

    assert not isinstance(excinfo.value, PageChangedError)
    assert excinfo.value.context["status_code"] == status
    assert excinfo.value.context["url"] == accounts_page.TRANSFER_ELIGIBILITY_FROM_URL


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "kwargs"), READS)
@pytest.mark.parametrize("text", ["<html>Sorry</html>", "", '{"brokerageAcctDetails": ['])
async def test_a_body_that_is_not_json_raises_account_error(
    method: str, kwargs: dict[str, Any], text: str
):
    """A body that is not JSON raises AccountError. An outage page answers that way, so it
    isn't reported as a page change."""
    module, _ = transfer_page(text)

    with pytest.raises(AccountError) as excinfo:
        await getattr(module, method)(**kwargs)

    assert not isinstance(excinfo.value, PageChangedError)
    assert excinfo.value.context["status_code"] == 200
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "kwargs"), READS)
@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{}", "no account list"),
        ("[]", "no account list"),
        ('{"brokerageAcctDetails": null}', "no account list"),
        ('{"brokerageAcctDetails": {"acctNum": "Z12345678"}}', "no account list"),
        (
            '{"brokerageAcctDetails": [{"acctName": "Individual"}, {"acctNum": 12345678}, "x"]}',
            "no account number in its 3 entries",
        ),
    ],
)
async def test_a_response_without_its_account_list_or_numbers_raises_as_a_page_change(
    method: str, kwargs: dict[str, Any], text: str, message: str
):
    """A response without a list of accounts, or whose entries have no account number,
    changed shape: it raises instead of returning []."""
    module, _ = transfer_page(text)

    with pytest.raises(AccountPageChangedError, match=message):
        await getattr(module, method)(**kwargs)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "kwargs"), READS)
async def test_an_empty_account_list_raises_account_error(method: str, kwargs: dict[str, Any]):
    """An empty list has the shape pyfidelity reads, so it isn't reported as a page change."""
    module, _ = transfer_page(body())

    with pytest.raises(AccountError, match="lists no account") as excinfo:
        await getattr(module, method)(**kwargs)

    assert not isinstance(excinfo.value, PageChangedError)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "kwargs"), READS)
async def test_a_redirect_to_login_raises_session_expired(method: str, kwargs: dict[str, Any]):
    """A request Fidelity sends to its login page means the session is signed out."""
    module, _ = transfer_page("<html>login</html>", response_url=LOGIN_URL)

    with pytest.raises(SessionExpiredError) as excinfo:
        await getattr(module, method)(**kwargs)

    assert excinfo.value.context["status_code"] == 200


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "kwargs"), READS)
@pytest.mark.parametrize(
    "page",
    [
        {"html_url": LOGIN_URL},
        {"html_url": LOGIN_URL, "html_token": None},
        {"page_url": "about:blank", "opens_on": LOGIN_URL},
    ],
    ids=["fetched-page", "fetched-page-no-token", "opened-page"],
)
async def test_a_transfer_page_redirected_to_login_raises_before_the_request(
    method: str, kwargs: dict[str, Any], page: dict[str, Any]
):
    """A transfer page that ends on the login page, fetched or opened, raises
    SessionExpiredError and makes no account request."""
    module, browser = transfer_page(body(entry("Z12345678")), **page)

    with pytest.raises(SessionExpiredError):
        await getattr(module, method)(**kwargs)

    assert browser.requests == []


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "kwargs"), READS)
@pytest.mark.parametrize("token", [None, ""])
async def test_a_transfer_page_without_a_csrf_token_raises(
    method: str, kwargs: dict[str, Any], token: str | None
):
    """Without a CSRF token in the fetched HTML, a 2xx answer, or in the opened page, the
    page changed, and no account request is made."""
    module, browser = transfer_page(body(entry("Z12345678")), html_token=token, token=token)

    with pytest.raises(AccountPageChangedError) as excinfo:
        await getattr(module, method)(**kwargs)

    assert excinfo.value.context["csrf_token_missing"] is True
    browser.goto.assert_awaited_once_with(accounts_page.TRANSFER_URL)
    assert browser.requests == []


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "page",
    [
        {"page_url": "about:blank"},
        {"html_token": None, "html_status": 503},
        {"html_status": 503},
    ],
    ids=["not-fetched", "http-503", "http-503-with-a-token"],
)
async def test_an_opened_transfer_page_without_a_token_is_no_certain_page_change(
    page: dict[str, Any],
):
    """Opening the page doesn't tell its HTTP status, so without a 2xx fetch an outage
    page could be what holds no token."""
    module, browser = transfer_page(body(entry("Z12345678")), token=None, **page)

    with pytest.raises(AccountError) as excinfo:
        await module.get_account_numbers()

    assert not isinstance(excinfo.value, PageChangedError)
    assert excinfo.value.context["csrf_token_missing"] is True
    assert browser.requests == []


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "page",
    [{"html_token": None}, {"html_token": ""}, {"html_status": 500}, {"html_status": 302}],
    ids=["no-token", "empty-token", "http-500", "http-302"],
)
async def test_fetched_html_without_a_token_falls_back_to_opening_the_page(page: dict[str, Any]):
    """When the fetched HTML gives no token, the transfer page is opened and its token
    sent."""
    module, browser = transfer_page(body(entry("Z12345678")), **page)

    assert await module.get_account_numbers() == ["Z12345678"]

    browser.goto.assert_awaited_once_with(accounts_page.TRANSFER_URL)
    (request,) = browser.requests
    assert request["headers"]["csrf-token"] == OPENED_CSRF


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    ("html", "token"),
    [
        ('<meta name="csrf-token" content="a1">', "a1"),
        ("<META NAME='csrf-token' CONTENT='a2'>", "a2"),
        ('<meta name="other" content="x"><meta name="csrf-token" content="a3">', "a3"),
        ('<meta name="csrf-token" content="a4"><meta name="csrf-token" content="b">', "a4"),
        ('<meta name="csrf-token">', None),
        ('<meta name="CSRF-TOKEN" content="x">', None),
        ('<script>var s = \'<meta name="csrf-token" content="x">\';</script>', None),
        ("", None),
    ],
)
def test_the_csrf_token_comes_only_from_its_meta_tag(html: str, token: str | None):
    """The first <meta> whose name matches exactly gives the token; text inside a script
    is not a tag."""
    assert accounts_module._csrf_token_in(html) == token


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("page_url", ["about:blank", "https://example.test/elsewhere"])
async def test_a_page_off_fidelitys_origin_opens_the_transfer_page(page_url: str):
    """From another origin fetch() cannot call Fidelity, so the transfer page is opened
    for its token, without a fetch of its HTML."""
    module, browser = transfer_page(body(entry("Z12345678")), page_url=page_url)

    assert await module.get_account_numbers() == ["Z12345678"]

    browser.goto.assert_awaited_once_with(accounts_page.TRANSFER_URL)
    assert browser.page_gets == []
    (request,) = browser.requests
    assert request["headers"]["csrf-token"] == OPENED_CSRF


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "kwargs"), READS)
async def test_a_request_that_times_out_raises_browser_timeout_error(
    method: str, kwargs: dict[str, Any]
):
    """A request that times out in the page raises BrowserTimeoutError, with or without
    allow_unreadable_balances."""
    module, browser = one_account("1.00", "1.00")

    async def times_out(script: str, arg: Any) -> Any:
        return CSRF if isinstance(arg, str) else {"timedOut": True}

    browser.page.evaluate.side_effect = times_out

    with pytest.raises(BrowserTimeoutError):
        await getattr(module, method)(**kwargs)


# Made-up account and routing numbers, planted where Fidelity's response holds the
# linked bank accounts.
PLANTED_ACCOUNT = "Z98765432"
PLANTED_BANK_ACCOUNT = "4455667788"
PLANTED_ROUTING = "021000021"
PLANTED_BODY = (
    f'{{"bankAcctDetail": {{"acctNum": "{PLANTED_BANK_ACCOUNT}", "routingNum": "{PLANTED_ROUTING}"}}, '
    f'"brokerageAcctDetails": [{{"acctNum": "{PLANTED_ACCOUNT}", "balanceDetail": {{}}}}]}}'
)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "status"),
    [(PLANTED_BODY, 500), (PLANTED_BODY[:-5], 200)],
    ids=["http-error", "not-json"],
)
async def test_a_failed_response_body_is_never_logged_or_raised(
    text: str, status: int, caplog: pytest.LogCaptureFixture
):
    """The response body holds account and routing numbers: none of it reaches a log
    record, the error's message or context, or an exception in its chain."""
    module, _ = transfer_page(text, status=status)

    with caplog.at_level(logging.DEBUG), pytest.raises(AccountError) as excinfo:
        await module.get_simple_accounts()

    chain: list[BaseException] = []
    current: BaseException | None = excinfo.value
    while current is not None:
        chain.append(current)
        current = current.__cause__ or current.__context__
    exposed = " ".join(
        [str(excinfo.value), repr(excinfo.value.context), caplog.text]
        + [repr(vars(record)) for record in caplog.records]
        + [repr(vars(e)) for e in chain]
    )
    for planted in (PLANTED_ACCOUNT, PLANTED_BANK_ACCOUNT, PLANTED_ROUTING):
        assert planted not in exposed


def signed_in_client(module: AsyncAccountModule) -> FidelityAsyncClient:
    """A client that counts as signed in and reads accounts from module."""
    client = FidelityAsyncClient()
    client._auth = Mock(is_authenticated=True)
    client._accounts = module
    return client


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get_accounts", "get_simple_accounts"])
async def test_client_passes_allow_unreadable_balances_on(method: str):
    """The client's account methods return every account when asked to."""
    module, _ = one_account('""', "500.00")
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
    module, _ = one_account('""', "500.00")
    module.get_positions = AsyncMock(return_value={})
    client = signed_in_client(module)

    with pytest.raises(AccountError):
        await getattr(client, method)()


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_client_get_account_numbers_reads_no_balance():
    """The client lists every account number, whatever its balances."""
    module, _ = transfer_page(body(entry("Z11111111", '""', '""'), entry("Z22222222", "NaN")))
    client = signed_in_client(module)

    assert sorted(await client.get_account_numbers()) == ["Z11111111", "Z22222222"]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_client_get_account_numbers_requires_authentication():
    """Without a session the client raises before touching the page."""
    module, browser = one_account("1.00", "1.00")
    client = FidelityAsyncClient()
    client._auth = Mock(is_authenticated=False)
    client._accounts = module

    with pytest.raises(SessionStateError):
        await client.get_account_numbers()

    browser.goto.assert_not_awaited()
    browser.page.evaluate.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.accounts
def test_an_account_built_without_balance_errors_has_none():
    """An Account built from only the required fields has no balance errors."""
    account = Account(
        account_number="Z12345678",
        account_name="Individual",
        total_value=Decimal(1),
        cash_available_to_withdraw=None,
    )

    assert account.balance_errors == {}


def positions_in(*numbers: str) -> dict[str, list[Position]]:
    """One position in each account, as get_positions() keys them."""
    return {
        number: [
            Position(
                account_number=number,
                account_name="Individual",
                symbol="AAPL",
                position_type=PositionType.LONG,
                downloaded_at=datetime(2031, 1, 2, tzinfo=UTC),
            )
        ]
        for number in numbers
    }


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_simple_accounts_have_positions_not_read():
    module, _ = one_account("1.00", "1.00")

    (account,) = await signed_in_client(module).get_simple_accounts()

    assert account.positions is None


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_accounts_tell_positions_not_read_from_none_held(caplog: pytest.LogCaptureFixture):
    """None in a managed account, whatever the download holds; [] in one the download doesn't
    list; and an account's own positions though its number is written another way."""
    numbers = ["Y11111111", " y22222222", "Z33333333", " z44444444 "]
    module, _ = transfer_page(body(*(entry(number) for number in numbers)))
    positions = positions_in("Y11111111", "Z44444444")
    module.get_positions = AsyncMock(return_value=positions)

    with caplog.at_level(logging.DEBUG, logger="pyfidelity"):
        accounts = await signed_in_client(module).get_accounts()

    assert {account.account_number: account.positions for account in accounts} == {
        "Y11111111": None,
        " y22222222": None,
        "Z33333333": [],
        " z44444444 ": positions["Z44444444"],
    }
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_accounts_includes_csv_only_accounts_with_none_balances_and_count_warning(
    caplog: pytest.LogCaptureFixture,
):
    """An account in the positions CSV that Fidelity's transfer-source list leaves out is
    returned by get_accounts() from its CSV rows with None balances, while get_simple_accounts()
    and get_account_numbers() keep to the transfer-source list. The warning logs counts only."""
    csv_header = ",".join(accounts_module.POSITION_CSV_COLUMNS)
    csv_lines = [
        csv_header,
        'Z11111111,Individual,AAPL,APPLE INC,10,$150.00,+$1.00,"$1,500.00",+$10.00,+0.67%,+$500.00,+50.00%,100.00%,"$1,000.00",$100.00,Cash',
        ' z99887766 ,  ,VTI,VANGUARD TOTAL STOCK,5,$250.00,+$2.00,"$1,250.00",+$10.00,+0.80%,+$250.00,+25.00%,90.00%,"$1,000.00",$200.00,Cash',
        "Z99887766, Health Savings ,SPAXX**,HELD IN MONEY MARKET,,,,$138.89,,,,,10.00%,,,Cash",
        "234567890,,FXAIX,FIDELITY 500 INDEX,2,$200.00,+$1.00,$400.00,+$2.00,+0.50%,+$50.00,+14.29%,100.00%,$350.00,$175.00,Cash",
    ]
    downloaded_at = datetime(2031, 1, 2, 3, 4, 5, tzinfo=UTC)
    module, _ = transfer_page(body(entry("Z11111111", "1600.00", "100.00", name="Individual")))
    module.download_positions_csv = AsyncMock(
        return_value=accounts_module._PositionsDownload("\n".join(csv_lines), downloaded_at)
    )
    client = signed_in_client(module)

    assert await client.get_account_numbers() == ["Z11111111"]
    simple = await client.get_simple_accounts()
    assert [a.account_number for a in simple] == ["Z11111111"]

    with caplog.at_level(logging.DEBUG, logger="pyfidelity"):
        accounts = by_number(await client.get_accounts())

    assert set(accounts) == {"Z11111111", "Z99887766", "234567890"}
    assert accounts["Z11111111"].total_value == Decimal("1600.00")
    assert [p.symbol for p in accounts["Z11111111"].positions or []] == ["AAPL"]

    hsa = accounts["Z99887766"]
    assert hsa.account_name == "Health Savings"
    assert (hsa.total_value, hsa.cash_available_to_withdraw, hsa.balances_as_of) == (
        None,
        None,
        None,
    )
    assert hsa.balance_errors == {}
    assert [p.symbol for p in hsa.positions or []] == ["VTI", "SPAXX"]

    unnamed = accounts["234567890"]
    assert unnamed.account_name == ""
    assert (
        unnamed.total_value,
        unnamed.cash_available_to_withdraw,
        unnamed.balances_as_of,
    ) == (None, None, None)
    assert unnamed.balance_errors == {}
    assert [p.symbol for p in unnamed.positions or []] == ["FXAIX"]

    warnings = [
        r
        for r in caplog.records
        if r.name.startswith("pyfidelity") and r.levelno >= logging.WARNING
    ]
    assert len(warnings) == 1
    assert warnings[0].levelno == logging.WARNING
    assert warnings[0].getMessage().endswith("added without balances: 2 (positions: 3)")

    formatter = logging.Formatter()
    logged = "\n".join(
        formatter.format(r) + str(r.__dict__)
        for r in caplog.records
        if r.name.startswith("pyfidelity")
    )
    for private in (
        "Z99887766",
        "99887766",
        "7766",
        "234567890",
        "7890",
        "Health Savings",
        "VTI",
        "FXAIX",
        "1,250.00",
        "1250.00",
        "138.89",
    ):
        assert private not in logged


def account_dated(detail: str) -> tuple[AsyncAccountModule, Mock]:
    """A page whose first account has this balanceDetail, as raw JSON; the second, which
    keeps the response readable, has no time."""
    dated = f'{{"acctNum": "Z12345678", "acctName": "Individual", "balanceDetail": {detail}}}'
    return transfer_page(body(dated, entry("Z87654321")))


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get_simple_accounts", "get_accounts"])
@pytest.mark.parametrize(
    ("seconds", "time"),
    [
        ("1924995845", datetime(2031, 1, 1, 1, 4, 5, tzinfo=UTC)),
        ("1924995845.5", datetime(2031, 1, 1, 1, 4, 5, 500000, tzinfo=UTC)),
    ],
)
async def test_balances_are_dated_by_fidelitys_own_time(method: str, seconds: str, time: datetime):
    module, _ = account_dated(f'{{"totalAcctVal": 1.00, "asOfDateTime": {seconds}}}')
    module.get_positions = AsyncMock(return_value={})

    accounts = by_number(await getattr(module, method)())

    assert accounts["Z12345678"].balances_as_of == time
    assert accounts["Z87654321"].balances_as_of is None


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value",
    [
        "true",
        '"1924995845"',
        "null",
        "0",
        "-1924995845",
        "1924995845000",
        "1e999",
        "NaN",
        "Infinity",
        "-Infinity",
        "9" * 400,
        "[1924995845]",
    ],
)
async def test_a_time_that_is_no_date_is_none_and_no_error(value: str):
    module, _ = account_dated(f'{{"totalAcctVal": 1.00, "asOfDateTime": {value}}}')

    account = by_number(await module.get_simple_accounts())["Z12345678"]

    assert account.balances_as_of is None
    assert account.total_value == Decimal("1.00")
    assert account.balance_errors == {}


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_balance_details_that_are_no_object_have_no_time():
    module, _ = account_dated("[1924995845]")

    accounts = await module.get_simple_accounts(allow_unreadable_balances=True)

    account = by_number(accounts)["Z12345678"]
    assert account.balances_as_of is None
    assert set(account.balance_errors) == {"total_value", "cash_available_to_withdraw"}
