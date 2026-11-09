"""Unit tests for account and position parsing.

Regression coverage for the Fidelity "Move money" redesign, which moved the
transfer page's account dropdown into a pvd-select shadow root. That template
emits indented markup, so option.inner_text() started returning text wrapped in
newlines and every account silently failed to parse, leaving get_accounts()
returning an empty list with no error.

Also covers how the positions CSV parser types core (cash) positions.

These tests run offline - no real browser, no credentials.
"""

from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity.config import config
from pyfidelity.core.accounts import AsyncAccountModule
from pyfidelity.exceptions import AccountError, BrowserError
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
