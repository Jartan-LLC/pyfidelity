"""Unit tests for how the positions CSV is downloaded, what its parser makes of each cell
and row, and for the fields the account and position models no longer have.

These tests run offline - no real browser, no credentials.
"""

import dataclasses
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
DOWNLOADED_AT = datetime(2031, 1, 2, 3, 4, 5, tzinfo=UTC)


def parse_file(*lines: str) -> dict[str, list[Position]]:
    """What the parser makes of a file of these lines, header included."""
    module = AsyncAccountModule(Mock())
    return module._parse_positions_csv("\n".join(lines), downloaded_at=DOWNLOADED_AT)


def core_row(symbol: str, value: str = "$62.90") -> str:
    """A core position row: Fidelity leaves Quantity and Last Price blank."""
    return f"Z12345678,Individual,{symbol},HELD IN MONEY MARKET,,,,{value},,,,,1.00%,,,Cash"


def parse_positions(*rows: str) -> list[Position]:
    """The positions parsed from a CSV of the given rows, for one fake account."""
    return parse_file(POSITIONS_HEADER, *rows)["Z12345678"]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    ("cell", "symbol"),
    [
        ("FCASH**", "FCASH"),
        ("SPAXX**", "SPAXX"),
        ("FDRXX**", "FDRXX"),
        ("FDVXX**", "FDVXX"),
        # A core fund pyfidelity doesn't list: the marker says it is one.
        ("FZFXX**", "FZFXX"),
        # A money market held outside the core, without the core marker.
        ("SPAXX", "SPAXX"),
    ],
)
def test_core_and_money_market_positions_are_cash(cell: str, symbol: str):
    """Core positions and known money markets are cash, and the symbol loses its marker."""
    (position,) = parse_positions(core_row(cell))

    assert position.position_type is PositionType.CASH
    assert position.symbol == symbol


@pytest.mark.unit
@pytest.mark.accounts
def test_core_position_blank_quantity_and_price_stay_unset():
    """A core row's blank Quantity and Last Price stay None; its value is kept."""
    (position,) = parse_positions(core_row("SPAXX**", value='"$1,234.56"'))

    assert position.quantity is None
    assert position.last_price is None
    assert position.current_value == Decimal("1234.56")
    assert position.unparsed_fields == {}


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
    assert position.account_name == "Individual"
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
    assert position.downloaded_at == DOWNLOADED_AT
    assert position.unparsed_fields == {}


@pytest.mark.unit
@pytest.mark.accounts
def test_position_identifiers_are_normalised():
    """The account number and the symbol are trimmed and in capitals; the name keeps its casing."""
    (position,) = parse_positions(
        full_row(account_number=" z12345678 ", account_name=" my Brokerage ", symbol=" spaxx** ")
    )

    assert position.account_number == "Z12345678"
    assert position.account_name == "my Brokerage"
    assert position.symbol == "SPAXX"
    assert position.position_type is PositionType.CASH


@pytest.mark.unit
@pytest.mark.accounts
def test_only_one_core_marker_is_removed():
    (position,) = parse_positions(full_row(symbol="ABC****"))

    assert position.symbol == "ABC**"


@pytest.mark.unit
@pytest.mark.accounts
def test_blank_texts_keep_the_position():
    """A row without a symbol, name or description is still a holding."""
    (position,) = parse_positions(full_row(symbol=" ", account_name="", description="  "))

    assert position.symbol == ""
    assert position.account_name == ""
    assert position.description is None
    assert position.quantity == Decimal(10)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    ("cells", "position_type"),
    [
        pytest.param({"type": "Cash"}, PositionType.LONG, id="cash-account"),
        pytest.param({"type": "Margin"}, PositionType.LONG, id="margin"),
        pytest.param({"type": "Shorts"}, PositionType.LONG, id="unknown-text"),
        pytest.param({"type": ""}, PositionType.LONG, id="blank"),
        pytest.param({"type": "Cash", "quantity": "--"}, PositionType.LONG, id="unreadable"),
        pytest.param({"type": "Cash", "quantity": "-5"}, PositionType.SHORT, id="negative"),
        pytest.param({"type": " short ", "quantity": ""}, PositionType.SHORT, id="short-blank"),
        pytest.param(
            {"type": " short ", "quantity": "--"}, PositionType.SHORT, id="short-unreadable"
        ),
        pytest.param({"type": " short ", "quantity": "5"}, PositionType.SHORT, id="short-positive"),
        pytest.param(
            {"type": "Short", "symbol": "FZFXX**", "quantity": "-5"},
            PositionType.CASH,
            id="core-first",
        ),
    ],
)
def test_the_first_rule_that_fits_gives_the_type(
    cells: dict[str, str], position_type: PositionType
):
    """Core is cash; then a negative quantity or a Type of Short is short; the rest is long."""
    (position,) = parse_positions(full_row(**cells))

    assert position.position_type is position_type


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize("quantity", ["-5", "5"])
def test_a_short_position_keeps_the_sign_of_its_quantity(quantity: str):
    (position,) = parse_positions(full_row(type="Short", quantity=quantity))

    assert position.quantity == Decimal(quantity)


@pytest.mark.unit
@pytest.mark.accounts
def test_one_symbol_in_two_rows_gives_two_positions():
    """A symbol held in both the cash and the margin part isn't merged."""
    positions = parse_positions(
        full_row(quantity="10", type="Cash"), full_row(quantity="3", type="Margin")
    )

    assert [(p.symbol, p.quantity) for p in positions] == [("AAPL", 10), ("AAPL", 3)]


# The full_row() column of every number -> the Position field it fills.
AMOUNT_FIELDS = {
    "quantity": "quantity",
    "last_price": "last_price",
    "last_price_change": "last_price_change",
    "current_value": "current_value",
    "todays_gain_dollar": "todays_gain_loss",
    "total_gain_dollar": "total_gain_loss",
    "total_cost_basis": "total_cost_basis",
    "average_cost_basis": "average_cost_basis",
}
PERCENT_FIELDS = {
    "todays_gain_percent": "todays_gain_loss_percent",
    "total_gain_percent": "total_gain_loss_percent",
    "percent_of_account": "percent_of_account",
}


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(("column", "field"), [*AMOUNT_FIELDS.items(), *PERCENT_FIELDS.items()])
@pytest.mark.parametrize(
    ("cell", "unparsed"), [(" -- ", "--"), (" n/a ", "n/a"), ("", None), ("   ", None)]
)
def test_a_cell_without_a_number_is_none_and_touches_nothing_else(
    column: str, field: str, cell: str, unparsed: str | None
):
    """Only text that can't be read is in unparsed_fields; a blank cell isn't a failure."""
    (full,) = parse_positions(full_row())
    assert getattr(full, field) is not None

    (position,) = parse_positions(full_row(**{column: cell}))

    unparsed_fields = {} if unparsed is None else {field: unparsed}
    assert position == dataclasses.replace(
        full, **{field: None, "unparsed_fields": unparsed_fields}
    )


NUMBER_FORMS = [
    ("10", "10"),
    ("1234.5", "1234.5"),
    ("0", "0"),
    ("+10.50", "10.50"),
    ("-10.50", "-10.50"),
    ("(10.50)", "-10.50"),
    (".5", "0.5"),
    ("-.5", "-0.5"),
    ("1,234", "1234"),
    ("+1,234,567.89", "1234567.89"),
    ("  7.00  ", "7.00"),
    # Longer than the decimal context's precision: any arithmetic would round it.
    ("(12345678901234567890123456789012345.678)", "-12345678901234567890123456789012345.678"),
]


def read_cell(column: str, cell: str) -> Position:
    (position,) = parse_positions(full_row(**{column: f'"{cell}"'}))
    return position


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    ("cell", "number"),
    [
        *NUMBER_FORMS,
        ("$10.00", "10.00"),
        ("+$10.00", "10.00"),
        ("$+10.00", "10.00"),
        ("-$10.00", "-10.00"),
        ("$-10.00", "-10.00"),
        ("($10.00)", "-10.00"),
        ("$1,234.56", "1234.56"),
    ],
)
def test_an_amount_keeps_its_exact_value(cell: str, number: str):
    position = read_cell("current_value", cell)

    # As text: == doesn't see lost trailing zeros.
    assert str(position.current_value) == number
    assert position.unparsed_fields == {}


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    ("cell", "number"),
    [
        *NUMBER_FORMS,
        ("+1,234.56%", "1234.56"),
        ("(2.10%)", "-2.10"),
        ("-0.67%", "-0.67"),
        ("50.00%", "50.00"),
    ],
)
def test_a_percent_keeps_its_exact_value(cell: str, number: str):
    position = read_cell("total_gain_percent", cell)

    assert str(position.total_gain_loss_percent) == number
    assert position.unparsed_fields == {}


NOT_NUMBERS = [
    "1,5",
    "1,2345",
    "1234,567",
    ",123",
    "1,,234",
    "(-5)",
    "(+5)",
    "(5",
    "5)",
    "()",
    "--5",
    "5-",
    "1e5",
    "1_000",
    "1 000",
    "1.2.3",
    ".",
    "-",
    "\u0661\u0662",
    "NaN",
    "Infinity",
    "-Infinity",
]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize("cell", [*NOT_NUMBERS, "5%", "$$5", "$5$", "$-$5", "$(5)", "$"])
def test_an_amount_in_any_other_form_is_unreadable(cell: str):
    position = read_cell("current_value", cell)

    assert position.current_value is None
    assert position.unparsed_fields == {"current_value": cell}


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize("cell", [*NOT_NUMBERS, "$5", "5%%", "%5", "(5)%", "%"])
def test_a_percent_in_any_other_form_is_unreadable(cell: str):
    position = read_cell("total_gain_percent", cell)

    assert position.total_gain_loss_percent is None
    assert position.unparsed_fields == {"total_gain_loss_percent": cell}


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    "row",
    [
        pytest.param(full_row(account_number=""), id="blank"),
        pytest.param(full_row(account_number="   "), id="spaces"),
        pytest.param(full_row(account_number="The data and information"), id="disclaimer"),
        pytest.param(full_row(account_number="Brokerage services are"), id="brokerage"),
        pytest.param(full_row(account_number="Date downloaded 11/16/2026"), id="date"),
        pytest.param(full_row(account_number="Fidelity Crypto is"), id="crypto"),
        pytest.param(full_row(symbol="Pending activity"), id="pending"),
        pytest.param(full_row(symbol=" Pending activity "), id="pending-in-spaces"),
        pytest.param(full_row(account_number="Y12345678"), id="managed"),
        pytest.param(full_row(account_number=" y12345678"), id="managed-in-another-form"),
        # Text Fidelity may cut into cells at its commas: these rows aren't checked.
        pytest.param("The data and information", id="disclaimer-alone"),
        pytest.param(full_row(account_number="Brokerage services") + ",and,more", id="long"),
        pytest.param("Y12345678,Managed", id="managed-cut-short"),
        pytest.param("Z12345678,Individual,Pending activity", id="pending-cut-short"),
    ],
)
def test_non_position_rows_are_skipped(row: str):
    """Blank, disclaimer, pending-activity and managed-account rows yield no position."""
    positions = parse_file(POSITIONS_HEADER, row, full_row())

    assert list(positions) == ["Z12345678"]
    assert [p.symbol for p in positions["Z12345678"]] == ["AAPL"]


@pytest.mark.unit
@pytest.mark.accounts
def test_positions_are_grouped_by_account_in_csv_order():
    """Positions are keyed by account number, in the order the CSV lists them."""
    rows = [
        full_row(symbol="AAPL"),
        full_row(account_number="123456789", symbol="MSFT"),
        full_row(symbol="SPAXX**"),
    ]

    positions = parse_file(POSITIONS_HEADER, *rows)

    assert {account: [p.symbol for p in held] for account, held in positions.items()} == {
        "Z12345678": ["AAPL", "SPAXX"],
        "123456789": ["MSFT"],
    }


@pytest.mark.unit
@pytest.mark.accounts
def test_header_case_is_ignored():
    """Columns match their names whatever their casing."""
    (position,) = parse_file(POSITIONS_HEADER.upper(), full_row())["Z12345678"]

    assert position.quantity == Decimal(10)
    assert position.average_cost_basis == Decimal("100.00")


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    ("row", "message"),
    [
        pytest.param("Z12345678,Planted,PLNTD", "Line 3 .* cut off", id="cut-off"),
        pytest.param(full_row(symbol="PLNTD").removesuffix(",Cash"), "Line 3 .* cut off", id="one"),
        pytest.param(
            full_row(symbol="PLNTD", current_value="$1,500.00"),
            "Line 3 .* may have moved a column",
            id="unquoted-comma",
        ),
        pytest.param(
            full_row(
                symbol="PLNTD", current_value="$1,500.00", total_cost_basis="$1000.00", type=""
            ),
            "Line 3 .* may have moved a column",
            id="unquoted-comma-and-blank-type",
        ),
        pytest.param(
            "Z12345678,Individual,FCASH**,HELD IN MONEY MARKET,,,,$1,234.56,,,,,1.00%,,,",
            "Line 3 .* may have moved a column",
            id="core-row-unquoted-comma",
        ),
        pytest.param(
            full_row(symbol="PLNTD", current_value="$1,500.00", average_cost_basis="", type=""),
            "Line 3 .* may have moved a column",
            id="unquoted-comma-and-blank-average-cost-and-type",
        ),
        pytest.param(
            "Z12345678,Individual,FCASH**,HELD IN MONEY MARKET,,,,$1,234.56,,,,,,,,",
            "Line 3 .* may have moved a column",
            id="split-dollar-amount-only",
        ),
    ],
)
def test_a_damaged_position_row_raises_with_its_line_and_none_of_its_text(row: str, message: str):
    """Its values can't be trusted to sit under their columns."""
    with pytest.raises(AccountError, match=message) as excinfo:
        parse_file(POSITIONS_HEADER, full_row(), row)

    error = excinfo.value
    assert not isinstance(error, PageChangedError)
    assert error.context["line"] == 3
    assert error.__cause__ is None
    for text in ("Z12345678", "Planted", "PLNTD", "FCASH", "500.00", "234.56"):
        assert text not in f"{error} {error.context}"


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    ("row", "field", "value", "unparsed"),
    [
        pytest.param(
            full_row(quantity="10", last_price="150.00"),
            "last_price",
            Decimal("150.00"),
            {},
            id="price-without-dollar-sign",
        ),
        pytest.param(
            full_row(last_price="98.50%"),
            "last_price",
            None,
            {"last_price": "98.50%"},
            id="price-as-a-percent",
        ),
    ],
)
def test_a_number_that_only_looks_like_a_split_is_no_shifted_row(
    row: str, field: str, value: Decimal | None, unparsed: dict[str, str]
):
    """A quantity before a price without `$`, or a bond priced as a percent, is read as it is."""
    (position,) = parse_positions(row)

    assert getattr(position, field) == value
    assert position.unparsed_fields == unparsed
    assert position.average_cost_basis == Decimal("100.00")


@pytest.mark.unit
@pytest.mark.accounts
def test_blank_cells_beyond_the_last_column_are_accepted():
    """A line that ends in commas has every value under its column."""
    (position,) = parse_positions(full_row() + ", ,")

    assert position.average_cost_basis == Decimal("100.00")


@pytest.mark.unit
@pytest.mark.accounts
def test_a_column_the_parser_does_not_read_may_be_missing_from_a_row():
    (position,) = parse_file(POSITIONS_HEADER + ",New Column", full_row())["Z12345678"]

    assert position.symbol == "AAPL"


@pytest.mark.unit
@pytest.mark.accounts
def test_csv_without_header_raises():
    """A CSV whose first line is blank has no column names to read. A failed download
    looks the same, so it isn't reported as a page change."""
    with pytest.raises(AccountError, match="positions download has no header row") as excinfo:
        parse_file("", full_row())

    assert not isinstance(excinfo.value, PageChangedError)


@pytest.mark.unit
@pytest.mark.accounts
def test_missing_columns_raise_with_their_names():
    """Every required column absent from the header is named in the error."""
    header = POSITIONS_HEADER.replace("Symbol,", "").replace(",Type", "")

    with pytest.raises(
        AccountPageChangedError, match="positions download lacks the columns: Symbol, Type"
    ) as excinfo:
        parse_file(header, "")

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
