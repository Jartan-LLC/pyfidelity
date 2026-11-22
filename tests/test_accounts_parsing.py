"""Unit tests for account and position parsing.

Regression coverage for the Fidelity "Move money" redesign, which moved the
transfer page's account dropdown into a pvd-select shadow root. That template
emits indented markup, so option.inner_text() started returning text wrapped in
newlines and every account silently failed to parse, leaving get_accounts()
returning an empty list with no error.

Also covers how the positions CSV parser reads rows and types core (cash)
positions, and how account types follow from nicknames.

These tests run offline - no real browser, no credentials.
"""

from datetime import UTC
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity.config import config
from pyfidelity.core.accounts import AsyncAccountModule
from pyfidelity.exceptions import AccountError, BrowserError
from pyfidelity.models.account import AccountType
from pyfidelity.models.position import Position, PositionType


def parse(text: str) -> tuple[str, str] | None:
    """Call the parser on a module with a stub browser (it touches no browser state)."""
    return AsyncAccountModule(Mock())._parse_account_number_and_nickname(text)


# Whitespace captured from the pvd-select shadow DOM on the "Move money" page;
# account numbers are fakes.
SHADOW_DOM_OPTIONS = [
    (
        "\n              Individual (Z12345678)\n            ",
        ("Z12345678", "Individual"),
    ),
    (
        "\n              Individual (Z87654321)\n            ",
        ("Z87654321", "Individual"),
    ),
]

# The pre-redesign format, which must keep working.
LEGACY_OPTIONS = [
    ("Individual (Z12345678)", ("Z12345678", "Individual")),
    ("ROTH IRA (123456789)", ("123456789", "ROTH IRA")),
]

# Real dropdown entries that are not accounts and must be skipped.
NON_ACCOUNT_OPTIONS = [
    "\n              Select one\n            ",
    "\n              BANK OF AMERICA, N.A. (****0000)\n            ",
    "\n              Add a bank or recipient\n            ",
    "\n              Transfer an account to Fidelity\n            ",
]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(("text", "expected"), SHADOW_DOM_OPTIONS)
def test_parses_shadow_dom_option_text(text: str, expected: tuple[str, str]):
    """Option text wrapped in newlines and indentation still parses."""
    assert parse(text) == expected


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(("text", "expected"), LEGACY_OPTIONS)
def test_parses_legacy_option_text(text: str, expected: tuple[str, str]):
    """The pre-redesign single-line format is unaffected."""
    assert parse(text) == expected


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize("text", NON_ACCOUNT_OPTIONS)
def test_rejects_non_account_options(text: str):
    """Placeholders, linked banks and action entries are not accounts."""
    assert parse(text) is None


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize("text", ["", None])
def test_rejects_empty_option_text(text: str | None):
    """Empty or missing option text is rejected rather than raising."""
    # None is outside the annotation: the test checks the runtime guard.
    assert parse(text) is None  # pyright: ignore[reportArgumentType]


@pytest.mark.unit
@pytest.mark.accounts
def test_balance_selectors_target_description_list():
    """Balances live in a pvd description list, not the pre-redesign table."""
    for key in ("total_account_value", "cash_available_withdraw"):
        selector = config.SELECTORS[key]
        assert "pvd-description-list" in selector, f"{key} is not the current markup"
        assert "pvd-table" not in selector, f"{key} still targets the legacy table"


@pytest.mark.unit
@pytest.mark.accounts
def test_legacy_balance_selectors_retained():
    """The old table selectors stay available for _detect_balance_selectors."""
    for key in ("total_account_value_legacy", "cash_available_withdraw_legacy"):
        assert "pvd-table" in config.SELECTORS[key]


def module_showing(visible_keys: list[str]) -> tuple[AsyncAccountModule, Mock]:
    """An account module whose browser renders only the given balance markup."""
    visible = {config.SELECTORS[key] for key in visible_keys}
    browser = Mock(url="https://example.test/transfer")
    browser.wait_for_selector = AsyncMock()
    browser.is_visible = AsyncMock(side_effect=visible.__contains__)
    return AsyncAccountModule(browser), browser


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_detects_description_list_balances():
    """The current layout resolves to the description-list selectors."""
    module, _ = module_showing(["total_account_value"])

    assert await module._detect_balance_selectors() == (
        config.SELECTORS["total_account_value"],
        config.SELECTORS["cash_available_withdraw"],
    )


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_detects_legacy_table_balances_with_a_single_wait():
    """The legacy layout resolves without first timing out on the current one."""
    module, browser = module_showing(["total_account_value_legacy"])

    assert await module._detect_balance_selectors() == (
        config.SELECTORS["total_account_value_legacy"],
        config.SELECTORS["cash_available_withdraw_legacy"],
    )
    browser.wait_for_selector.assert_awaited_once_with(
        f"{config.SELECTORS['total_account_value']}, "
        f"{config.SELECTORS['total_account_value_legacy']}"
    )


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_missing_balances_raise_account_error():
    """When no known layout renders, the wait failure surfaces as AccountError."""
    module, browser = module_showing([])
    timeout = BrowserError("Browser operation 'wait_for_selector' failed")
    browser.wait_for_selector = AsyncMock(side_effect=timeout)

    with pytest.raises(AccountError) as excinfo:
        await module._detect_balance_selectors()

    assert excinfo.value.__cause__ is timeout
    assert len(excinfo.value.context["tried_selectors"]) == 2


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

    assert position.type is PositionType.CASH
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

    assert position.type is PositionType.LONG


@pytest.mark.unit
@pytest.mark.accounts
def test_unlisted_symbol_with_core_marker_is_long():
    """A trailing "**" alone does not make a position cash.

    No download shows that "**" marks only cash cores, so a core fund missing
    from CASH_SYMBOLS stays long until it is added there.
    """
    (position,) = parse_positions(core_row("XXXXX**"))

    assert position.type is PositionType.LONG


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
        "cost_basis_total": '"$1,000.00"',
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
    assert position.margin is False
    assert position.quantity == Decimal(10)
    assert position.last_price == Decimal("150.00")
    assert position.last_price_change == Decimal("1.00")
    assert position.current_value == Decimal("1500.00")
    assert position.todays_gainloss_dollar == Decimal("-10.00")
    assert position.todays_gainloss_percent == Decimal("-0.67")
    assert position.total_gainloss_dollar == Decimal("500.00")
    assert position.total_gainloss_percent == Decimal("50.00")
    assert position.percent_of_account == Decimal("99.00")
    assert position.cost_basis_total == Decimal("1000.00")
    assert position.average_cost_basis == Decimal("100.00")
    assert position.last_updated is not None
    assert position.last_updated.tzinfo is UTC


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
    assert position.type is PositionType.CASH


@pytest.mark.unit
@pytest.mark.accounts
def test_margin_position_is_flagged():
    """Any Type other than Cash marks the position as held on margin."""
    (position,) = parse_positions(full_row(type="Margin"))

    assert position.margin is True


@pytest.mark.unit
@pytest.mark.accounts
def test_unreadable_amounts_read_as_zero():
    """A filled amount or percent that does not parse reads as 0, unlike a blank one."""
    (position,) = parse_positions(
        full_row(last_price_change="--", todays_gain_percent="n/a", average_cost_basis="")
    )

    assert position.last_price_change == Decimal(0)
    assert position.todays_gainloss_percent == Decimal(0)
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
    """A CSV whose first line is blank has no column names to read."""
    with pytest.raises(AccountError, match="CSV has no fieldnames"):
        AsyncAccountModule(Mock())._parse_positions_csv("\n" + full_row())


@pytest.mark.unit
@pytest.mark.accounts
def test_missing_columns_raise_with_their_names():
    """Every required column absent from the header is named in the error."""
    header = POSITIONS_HEADER.replace("Symbol,", "").replace(",Type", "")

    with pytest.raises(AccountError, match="CSV missing required fields: Symbol, Type") as excinfo:
        AsyncAccountModule(Mock())._parse_positions_csv(header + "\n")

    assert excinfo.value.context["missing_fields"] == ["Symbol", "Type"]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize(
    ("nickname", "expected"),
    [
        ("ROTH IRA", AccountType.ROTH_IRA),
        ("Rollover IRA", AccountType.ROLLOVER_IRA),
        ("SEP IRA", AccountType.SEP_IRA),
        ("SIMPLE IRA", AccountType.SIMPLE_IRA),
        ("Traditional IRA", AccountType.TRADITIONAL_IRA),
        ("IRA", AccountType.TRADITIONAL_IRA),
        ("Joint WROS", AccountType.JOINT),
        ("Family Trust", AccountType.TRUST),
        ("HSA", AccountType.HSA),
        ("Individual", AccountType.INDIVIDUAL),
        ("Brokerage", AccountType.INDIVIDUAL),
        ("Cash Management", AccountType.OTHER),
        ("", AccountType.OTHER),
        # Several keywords: the first in this order wins.
        ("Roth Rollover", AccountType.ROTH_IRA),
        ("Rollover SEP", AccountType.ROLLOVER_IRA),
        ("Rollover Traditional IRA", AccountType.ROLLOVER_IRA),
        ("SEP SIMPLE", AccountType.SEP_IRA),
        ("Individual IRA", AccountType.TRADITIONAL_IRA),
        ("Joint IRA", AccountType.TRADITIONAL_IRA),
        ("Joint Trust", AccountType.JOINT),
        ("Trust HSA", AccountType.TRUST),
        ("Trust Brokerage", AccountType.TRUST),
        ("HSA Brokerage", AccountType.HSA),
    ],
)
def test_account_type_from_nickname(nickname: str, expected: AccountType):
    """The nickname's keywords, in any case, decide the account type."""
    assert AsyncAccountModule(Mock())._determine_account_type(nickname) is expected
