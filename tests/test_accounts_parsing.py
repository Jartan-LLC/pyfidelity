"""Unit tests for how the positions CSV parser types core (cash) positions.

These tests run offline - no real browser, no credentials.
"""

from decimal import Decimal
from unittest.mock import Mock

import pytest

from pyfidelity.core.accounts import AsyncAccountModule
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
