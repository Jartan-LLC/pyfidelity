"""The position model: a holding of an account, and what kind of holding it is."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum

from pyfidelity._redaction import mask_account, model_repr


class PositionType(Enum):
    """What kind of holding a position is.

    No short position has been seen on a live account, so SHORT follows what the positions
    download is expected to hold.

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

    # def __post_init__(self):
    #     """Validate and normalize position data after initialization."""
    #     # Ensure symbol is uppercase and clean
    #     self.symbol = self.symbol.strip().upper()

    #     # Ensure account number is uppercase
    #     self.account_number = self.account_number.strip().upper()

    #     # Convert string amounts to Decimal if needed
    #     for field in [
    #         "quantity",
    #         "last_price",
    #         "market_value",
    #         "cost_basis",
    #         "average_cost",
    #         "unrealized_gain_loss",
    #         "unrealized_gain_loss_percent",
    #         "day_change",
    #         "day_change_percent",
    #     ]:
    #         value = getattr(self, field)
    #         if value is not None and not isinstance(value, Decimal):
    #             try:
    #                 if isinstance(value, str):
    #                     # Handle string values with currency symbols, commas, and percentages
    #                     clean_value = (
    #                         value.replace("$", "")
    #                         .replace(",", "")
    #                         .replace("%", "")
    #                         .strip()
    #                     )
    #                     setattr(self, field, Decimal(clean_value))
    #                 else:
    #                     setattr(self, field, Decimal(str(value)))
    #             except (ValueError, TypeError):
    #                 if field == "quantity":
    #                     raise ValueError(f"Invalid quantity value: {value}")
    #                 setattr(self, field, None)

    #     # Validate required fields
    #     if self.quantity < 0 and self.position_type != PositionType.SHORT:
    #         raise ValueError("Quantity cannot be negative for long positions")

    #     # Calculate derived values if possible
    #     self._calculate_derived_values()

    # def _calculate_derived_values(self):
    #     """Calculate derived values from available data."""
    #     # Calculate market value if not provided
    #     if self.market_value is None and self.last_price is not None:
    #         self.market_value = abs(self.quantity) * self.last_price

    #     # Calculate average cost if not provided
    #     if (
    #         self.average_cost is None
    #         and self.cost_basis is not None
    #         and self.quantity != 0
    #     ):
    #         self.average_cost = self.cost_basis / abs(self.quantity)

    #     # Calculate unrealized gain/loss if not provided
    #     if (
    #         self.unrealized_gain_loss is None
    #         and self.market_value is not None
    #         and self.cost_basis is not None
    #     ):
    #         self.unrealized_gain_loss = self.market_value - self.cost_basis

    #     # Calculate unrealized gain/loss percentage if not provided
    #     if (
    #         self.unrealized_gain_loss_percent is None
    #         and self.unrealized_gain_loss is not None
    #         and self.cost_basis is not None
    #         and self.cost_basis != 0
    #     ):
    #         self.unrealized_gain_loss_percent = (
    #             self.unrealized_gain_loss / self.cost_basis
    #         ) * 100

    # @property
    # def is_profitable(self) -> Optional[bool]:
    #     """Check if the position is currently profitable."""
    #     if self.unrealized_gain_loss is None:
    #         return None
    #     return self.unrealized_gain_loss > 0

    # @property
    # def is_cash_position(self) -> bool:
    #     """Check if this is a cash position."""
    #     return self.position_type == PositionType.CASH or self.symbol in [
    #         "SPAXX",
    #         "FDRXX",
    #         "FDVXX",
    #     ]

    # @property
    # def is_short_position(self) -> bool:
    #     """Check if this is a short position."""
    #     return self.position_type == PositionType.SHORT or self.quantity < 0

    # @property
    # def absolute_quantity(self) -> Decimal:
    #     """Get the absolute quantity (always positive)."""
    #     return abs(self.quantity)

    # @property
    # def formatted_quantity(self) -> str:
    #     """Get formatted quantity string."""
    #     return (
    #         f"{self.quantity:,.0f}"
    #         if self.quantity % 1 == 0
    #         else f"{self.quantity:,.2f}"
    #     )

    # @property
    # def formatted_last_price(self) -> str:
    #     """Get formatted last price string."""
    #     if self.last_price is None:
    #         return "N/A"
    #     return f"${self.last_price:.2f}"

    # @property
    # def formatted_market_value(self) -> str:
    #     """Get formatted market value string."""
    #     if self.market_value is None:
    #         return "N/A"
    #     return f"${self.market_value:,.2f}"

    # @property
    # def formatted_cost_basis(self) -> str:
    #     """Get formatted cost basis string."""
    #     if self.cost_basis is None:
    #         return "N/A"
    #     return f"${self.cost_basis:,.2f}"

    # @property
    # def formatted_unrealized_gain_loss(self) -> str:
    #     """Get formatted unrealized gain/loss string."""
    #     if self.unrealized_gain_loss is None:
    #         return "N/A"
    #     sign = "+" if self.unrealized_gain_loss >= 0 else ""
    #     return f"{sign}${self.unrealized_gain_loss:,.2f}"

    # @property
    # def formatted_unrealized_gain_loss_percent(self) -> str:
    #     """Get formatted unrealized gain/loss percentage string."""
    #     if self.unrealized_gain_loss_percent is None:
    #         return "N/A"
    #     sign = "+" if self.unrealized_gain_loss_percent >= 0 else ""
    #     return f"{sign}{self.unrealized_gain_loss_percent:.2f}%"

    # @property
    # def formatted_day_change(self) -> str:
    #     """Get formatted day change string."""
    #     if self.day_change is None:
    #         return "N/A"
    #     sign = "+" if self.day_change >= 0 else ""
    #     return f"{sign}${self.day_change:,.2f}"

    # @property
    # def formatted_day_change_percent(self) -> str:
    #     """Get formatted day change percentage string."""
    #     if self.day_change_percent is None:
    #         return "N/A"
    #     sign = "+" if self.day_change_percent >= 0 else ""
    #     return f"{sign}{self.day_change_percent:.2f}%"

    # def to_dict(self) -> dict:
    #     """Convert position to dictionary representation."""
    #     return {
    #         "symbol": self.symbol,
    #         "quantity": float(self.quantity),
    #         "account_number": self.account_number,
    #         "last_price": float(self.last_price) if self.last_price else None,
    #         "market_value": float(self.market_value) if self.market_value else None,
    #         "cost_basis": float(self.cost_basis) if self.cost_basis else None,
    #         "average_cost": float(self.average_cost) if self.average_cost else None,
    #         "unrealized_gain_loss": (
    #             float(self.unrealized_gain_loss) if self.unrealized_gain_loss else None
    #         ),
    #         "unrealized_gain_loss_percent": (
    #             float(self.unrealized_gain_loss_percent)
    #             if self.unrealized_gain_loss_percent
    #             else None
    #         ),
    #         "day_change": float(self.day_change) if self.day_change else None,
    #         "day_change_percent": (
    #             float(self.day_change_percent) if self.day_change_percent else None
    #         ),
    #         "position_type": self.position_type.value,
    #         "description": self.description,
    #         "downloaded_at": (
    #             self.downloaded_at.isoformat() if self.downloaded_at else None
    #         ),
    #     }

    # @classmethod
    # def from_dict(cls, data: dict) -> "Position":
    #     """Create position from dictionary representation."""
    #     # Handle position_type conversion
    #     position_type = PositionType.LONG
    #     if data.get("position_type"):
    #         try:
    #             position_type = PositionType(data["position_type"])
    #         except ValueError:
    #             position_type = PositionType.OTHER

    #     # Handle datetime conversion
    #     downloaded_at = None
    #     if data.get("downloaded_at"):
    #         try:
    #             downloaded_at = datetime.fromisoformat(data["downloaded_at"])
    #         except ValueError:
    #             pass

    #     return cls(
    #         symbol=data["symbol"],
    #         quantity=data["quantity"],
    #         account_number=data["account_number"],
    #         last_price=data.get("last_price"),
    #         market_value=data.get("market_value"),
    #         cost_basis=data.get("cost_basis"),
    #         average_cost=data.get("average_cost"),
    #         unrealized_gain_loss=data.get("unrealized_gain_loss"),
    #         unrealized_gain_loss_percent=data.get("unrealized_gain_loss_percent"),
    #         day_change=data.get("day_change"),
    #         day_change_percent=data.get("day_change_percent"),
    #         position_type=position_type,
    #         description=data.get("description"),
    #         downloaded_at=downloaded_at,
    #     )
