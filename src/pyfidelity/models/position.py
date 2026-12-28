"""The position model: a holding of an account, and what kind of holding it is."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum

from pyfidelity._redaction import mask_account, model_repr


class PositionType(Enum):
    """What kind of holding a position is.

    SHORT is untested against a live account's positions download.

    Attributes:
        LONG: Every position that is neither CASH nor SHORT.
        CASH: A core position, which the download marks with ``**``, or a money market fund
            pyfidelity knows.
        SHORT: A position that isn't CASH and has a negative quantity, or that the download
            types as Short.
    """

    LONG = "long"
    CASH = "cash"
    SHORT = "short"


@dataclass(kw_only=True)
class Position:
    """A holding: one row of Fidelity's positions download.

    Amounts are US dollars, and percents are in percent: `Decimal("50.00")` is 50%. A loss or
    a fall is negative.

    An optional number is None when its cell is blank, or when the cell can't be read as a
    finite number; only the second is in `unparsed_fields`.

    A symbol held in both the cash and the margin part of an account gives two positions, in
    the download's order. Nothing tells them apart; add them up by symbol.

    Attributes:
        account_number: The account's number, in capitals and without surrounding spaces.
            Match positions to accounts by this field against `Account.account_number` put in
            the same form, as get_accounts() does.
        account_name: The account's name in the download's own casing, which can differ from
            `Account.account_name`. "" if blank.
        symbol: The symbol in capitals, without the ``**`` that marks a core position. "" if
            blank.
        position_type: Whether the position is long, short or cash.
        description: Fidelity's description of the holding. None if blank.
        quantity: The number of shares; negative for a short position. Blank, so None, for a
            core position.
        last_price: The price per share. Blank, so None, for a core position.
        last_price_change: The change in the price per share, as the download gives it.
        current_value: The value of the whole position.
        todays_gain_loss: Today's gain on the whole position.
        todays_gain_loss_percent: Today's gain, in percent.
        total_gain_loss: The gain on the whole position since purchase.
        total_gain_loss_percent: The gain since purchase, in percent.
        percent_of_account: The position's share of the account's value, in percent.
        total_cost_basis: The cost of the whole position.
        average_cost_basis: The cost per share.
        downloaded_at: When pyfidelity received the download, in UTC; the same for every
            position in it. This isn't a time Fidelity gives, so it doesn't say how old the
            prices are.
        unparsed_fields: The cell's text for each number that couldn't be read, by field name,
            such as "--". {} when every cell was read.
    """

    account_number: str
    account_name: str
    symbol: str
    position_type: PositionType
    description: str | None = None
    quantity: Decimal | None = None
    last_price: Decimal | None = None
    last_price_change: Decimal | None = None
    current_value: Decimal | None = None
    todays_gain_loss: Decimal | None = None
    todays_gain_loss_percent: Decimal | None = None
    total_gain_loss: Decimal | None = None
    total_gain_loss_percent: Decimal | None = None
    percent_of_account: Decimal | None = None
    total_cost_basis: Decimal | None = None
    average_cost_basis: Decimal | None = None
    downloaded_at: datetime
    unparsed_fields: dict[str, str] = field(default_factory=dict[str, str])

    def __repr__(self) -> str:
        """Show the masked account number, the symbol and the position type."""
        return model_repr(
            self,
            self.account_number,
            lambda: {
                "account_number": mask_account(self.account_number),
                "symbol": self.symbol,
                "position_type": self.position_type,
            },
        )
