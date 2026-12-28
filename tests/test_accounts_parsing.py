"""Unit tests for how the positions CSV is downloaded, how its parser reads rows and
types core (cash) positions, and for the fields the account and position models no longer have.

These tests run offline - no real browser, no credentials.
"""

from datetime import UTC, datetime
from decimal import Decimal
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock, Mock, call

import pytest

import pyfidelity
import pyfidelity.models
import pyfidelity.models.account
from pyfidelity._core.accounts import AsyncAccountModule
from pyfidelity._pages import accounts as accounts_page
from pyfidelity.exceptions import (
    AccountError,
    AccountPageChangedError,
    BrowserError,
    BrowserTimeoutError,
    PageChangedError,
)
from pyfidelity.models.account import Account
from pyfidelity.models.position import Position, PositionType

POSITIONS_HEADER = (
    "Account Number,Account Name,Symbol,Description,Quantity,Last Price,"
    "Last Price Change,Current Value,Today's Gain/Loss Dollar,"
    "Today's Gain/Loss Percent,Total Gain/Loss Dollar,Total Gain/Loss Percent,"
    "Percent Of Account,Cost Basis Total,Average Cost Basis,Type"
)


def core_row(symbol: str, value: str = "$62.90") -> str:
    """A core position row: Fidelity leaves Quantity and Last Price blank."""
    return f"Z12345678,Individual,{symbol},HELD IN MONEY MARKET,,,,{value},,,,,1.00%,,,Cash"


def parse_positions(*rows: str) -> list[Position]:
    """The positions parsed from a CSV of the given rows, for one fake account."""
    module = AsyncAccountModule(Mock())
    csv_content = "\n".join([POSITIONS_HEADER, *rows])
    return module._parse_positions_csv(csv_content)["Z12345678"]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    "symbol",
    [
        "FCASH**",
        "SPAXX**",
        "FDRXX**",
        "FDVXX**",
        # A money market held outside the core, without the core marker.
        "SPAXX",
    ],
)
def test_core_and_money_market_positions_are_cash(symbol: str):
    """Core positions, money-market cores included, are typed as cash."""
    (position,) = parse_positions(core_row(symbol))

    assert position.position_type is PositionType.CASH
    assert position.symbol == symbol


@pytest.mark.unit
@pytest.mark.accounts
def test_security_position_is_long():
    """A held security is typed long."""
    row = (
        "Z12345678,Individual,AAPL,APPLE INC,10,$150.00,+$1.00,$1500.00,"
        "+$10.00,+0.67%,+$500.00,+50.00%,99.00%,$1000.00,$100.00,Cash"
    )
    (position,) = parse_positions(row)

    assert position.position_type is PositionType.LONG


@pytest.mark.unit
@pytest.mark.accounts
def test_unlisted_symbol_with_core_marker_is_long():
    """A trailing "**" alone does not make a position cash.

    No download shows that "**" marks only cash cores, so a core fund missing
    from CASH_SYMBOLS stays long until it is added there.
    """
    (position,) = parse_positions(core_row("XXXXX**"))

    assert position.position_type is PositionType.LONG


@pytest.mark.unit
@pytest.mark.accounts
def test_core_position_blank_quantity_and_price_stay_unset():
    """A core row's blank Quantity and Last Price stay None; its value is kept."""
    (position,) = parse_positions(core_row("SPAXX**", value='"$1,234.56"'))

    assert position.quantity is None
    assert position.last_price is None
    assert position.current_value == Decimal("1234.56")


def full_row(**overrides: str) -> str:
    """A security row with every column filled, any column replaced by keyword."""
    columns = {
        "account_number": "Z12345678",
        "account_name": "Individual",
        "symbol": "AAPL",
        "description": "  APPLE INC  ",
        "quantity": "10",
        "last_price": "$150.00",
        "last_price_change": "+$1.00",
        "current_value": '"$1,500.00"',
        "todays_gain_dollar": "($10.00)",
        "todays_gain_percent": "-0.67%",
        "total_gain_dollar": "+$500.00",
        "total_gain_percent": "+50.00%",
        "percent_of_account": "99.00%",
        "total_cost_basis": '"$1,000.00"',
        "average_cost_basis": "$100.00",
        "type": "Cash",
    }
    columns.update(overrides)
    return ",".join(columns.values())


@pytest.mark.unit
@pytest.mark.accounts
def test_position_reads_every_column():
    """Each CSV column lands in its Position field, amounts and percents as Decimal."""
    (position,) = parse_positions(full_row())

    assert position.account_number == "Z12345678"
    assert position.account_name == "INDIVIDUAL"
    assert position.symbol == "AAPL"
    assert position.description == "APPLE INC"
    assert position.quantity == Decimal(10)
    assert position.last_price == Decimal("150.00")
    assert position.last_price_change == Decimal("1.00")
    assert position.current_value == Decimal("1500.00")
    assert position.todays_gain_loss == Decimal("-10.00")
    assert position.todays_gain_loss_percent == Decimal("-0.67")
    assert position.total_gain_loss == Decimal("500.00")
    assert position.total_gain_loss_percent == Decimal("50.00")
    assert position.percent_of_account == Decimal("99.00")
    assert position.total_cost_basis == Decimal("1000.00")
    assert position.average_cost_basis == Decimal("100.00")
    assert position.downloaded_at.tzinfo is UTC
    assert position.unparsed_fields == {}


@pytest.mark.unit
@pytest.mark.accounts
def test_position_identifiers_are_stripped_and_uppercased():
    """Account number, account name and symbol are normalised; the type stays cash."""
    (position,) = parse_positions(
        full_row(account_number="Z12345678 ", account_name="my brokerage", symbol=" spaxx** ")
    )

    assert position.account_number == "Z12345678"
    assert position.account_name == "MY BROKERAGE"
    assert position.symbol == "SPAXX**"
    assert position.position_type is PositionType.CASH


@pytest.mark.unit
@pytest.mark.accounts
def test_unreadable_amounts_read_as_zero():
    """A filled amount or percent that does not parse reads as 0, unlike a blank one."""
    (position,) = parse_positions(
        full_row(last_price_change="--", todays_gain_percent="n/a", average_cost_basis="")
    )

    assert position.last_price_change == Decimal(0)
    assert position.todays_gain_loss_percent == Decimal(0)
    assert position.average_cost_basis is None


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    "row",
    [
        pytest.param(full_row(account_number=""), id="blank"),
        pytest.param(full_row(account_number="The data and information"), id="disclaimer"),
        pytest.param(full_row(account_number="Brokerage services are"), id="brokerage"),
        pytest.param(full_row(account_number="Date downloaded 11/16/2026"), id="date"),
        pytest.param(full_row(account_number="Fidelity Crypto is"), id="crypto"),
        pytest.param(full_row(symbol="Pending activity"), id="pending"),
        pytest.param(full_row(account_number="Y12345678"), id="managed"),
    ],
)
def test_non_position_rows_are_skipped(row: str):
    """Blank, disclaimer, pending-activity and managed-account rows yield no position."""
    module = AsyncAccountModule(Mock())

    positions = module._parse_positions_csv("\n".join([POSITIONS_HEADER, row, full_row()]))

    assert list(positions) == ["Z12345678"]
    assert [p.symbol for p in positions["Z12345678"]] == ["AAPL"]


@pytest.mark.unit
@pytest.mark.accounts
def test_positions_are_grouped_by_account_in_csv_order():
    """Positions are keyed by account number, in the order the CSV lists them."""
    module = AsyncAccountModule(Mock())
    rows = [
        full_row(symbol="AAPL"),
        full_row(account_number="123456789", symbol="MSFT"),
        full_row(symbol="SPAXX**"),
    ]

    positions = module._parse_positions_csv("\n".join([POSITIONS_HEADER, *rows]))

    assert {account: [p.symbol for p in held] for account, held in positions.items()} == {
        "Z12345678": ["AAPL", "SPAXX**"],
        "123456789": ["MSFT"],
    }


@pytest.mark.unit
@pytest.mark.accounts
def test_header_case_is_ignored():
    """Columns match their names whatever their casing."""
    (position,) = AsyncAccountModule(Mock())._parse_positions_csv(
        "\n".join([POSITIONS_HEADER.upper(), full_row()])
    )["Z12345678"]

    assert position.quantity == Decimal(10)
    assert position.average_cost_basis == Decimal("100.00")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize("csv_content", ["", "  \n "])
def test_empty_csv_has_no_positions(csv_content: str):
    """An empty download parses to no positions rather than raising."""
    assert AsyncAccountModule(Mock())._parse_positions_csv(csv_content) == {}


@pytest.mark.unit
@pytest.mark.accounts
def test_csv_without_header_raises():
    """A CSV whose first line is blank has no column names to read. A failed download
    looks the same, so it isn't reported as a page change."""
    with pytest.raises(AccountError, match="CSV has no fieldnames") as excinfo:
        AsyncAccountModule(Mock())._parse_positions_csv("\n" + full_row())

    assert not isinstance(excinfo.value, PageChangedError)


@pytest.mark.unit
@pytest.mark.accounts
def test_missing_columns_raise_with_their_names():
    """Every required column absent from the header is named in the error."""
    header = POSITIONS_HEADER.replace("Symbol,", "").replace(",Type", "")

    with pytest.raises(
        AccountPageChangedError, match="CSV missing required fields: Symbol, Type"
    ) as excinfo:
        AsyncAccountModule(Mock())._parse_positions_csv(header + "\n")

    assert excinfo.value.context["missing_fields"] == ["Symbol", "Type"]


def browser_whose_actions_click_fails_with(error: BrowserError) -> Mock:
    """A browser on the positions page. A plain click on Available Actions raises `error`,
    a forced one passes, and the download after it stops the test."""

    async def click(selector: str, *, force: bool = False) -> None:
        if selector == accounts_page.AVAILABLE_ACTIONS_BUTTON and not force:
            raise error

    return Mock(
        url=accounts_page.POSITIONS_URL,
        goto=AsyncMock(),
        wait_for_loading=AsyncMock(),
        wait_for_selector=AsyncMock(),
        is_visible=AsyncMock(return_value=True),
        click=AsyncMock(side_effect=click),
        expect_download=AsyncMock(side_effect=BrowserError("the download was reached")),
    )


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_a_positions_click_that_times_out_is_forced():
    browser = browser_whose_actions_click_fails_with(BrowserTimeoutError("click timed out"))

    with pytest.raises(BrowserError, match="the download was reached"):
        await AsyncAccountModule(browser).download_positions_csv()

    button = accounts_page.AVAILABLE_ACTIONS_BUTTON
    assert browser.click.await_args_list == [call(button), call(button, force=True)]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_a_positions_click_that_fails_otherwise_is_not_forced():
    error = BrowserError("page crashed")
    browser = browser_whose_actions_click_fails_with(error)

    with pytest.raises(BrowserError) as excinfo:
        await AsyncAccountModule(browser).download_positions_csv()

    assert excinfo.value is error
    browser.click.assert_awaited_once_with(accounts_page.AVAILABLE_ACTIONS_BUTTON)
    browser.expect_download.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.accounts
def test_account_has_no_account_type():
    """An Account given an account_type is refused."""
    required: dict[str, Any] = {
        "account_number": "Z12345678",
        "account_name": "Individual",
        "total_value": Decimal(1),
        "cash_available_to_withdraw": None,
    }
    removed: dict[str, Any] = {"account_type": "individual"}
    Account(**required)

    with pytest.raises(TypeError, match="account_type"):
        Account(**required, **removed)


@pytest.mark.unit
@pytest.mark.accounts
def test_position_has_no_margin_flag():
    """A Position given a margin flag is refused."""
    required: dict[str, Any] = {
        "account_number": "Z12345678",
        "account_name": "INDIVIDUAL",
        "symbol": "AAPL",
        "position_type": PositionType.LONG,
        "downloaded_at": datetime(2031, 1, 2, tzinfo=UTC),
    }
    removed: dict[str, Any] = {"margin": False}
    Position(**required)

    with pytest.raises(TypeError, match="margin"):
        Position(**required, **removed)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize("module", [pyfidelity, pyfidelity.models, pyfidelity.models.account])
def test_account_type_enum_is_gone(module: ModuleType):
    """No module offers AccountType, by attribute or by star import."""
    assert not hasattr(module, "AccountType")
    assert "AccountType" not in getattr(module, "__all__", [])
