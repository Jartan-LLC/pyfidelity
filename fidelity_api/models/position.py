"""
Position data models for Fidelity API.

Defines data structures for representing stock positions and holdings.
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Optional
from datetime import datetime


class PositionType(Enum):
    """Types of positions."""

    LONG = "long"
    SHORT = "short"
    CASH = "cash"
    OPTION = "option"
    MUTUAL_FUND = "mutual_fund"
    ETF = "etf"
    BOND = "bond"
    OTHER = "other"


@dataclass
class Position:
    """Represents a position/holding in an account."""

    # Required fields
    symbol: str
    quantity: Decimal
    account_number: str

    # Price and value information
    last_price: Optional[Decimal] = None
    market_value: Optional[Decimal] = None
    cost_basis: Optional[Decimal] = None
    average_cost: Optional[Decimal] = None

    # Gain/loss information
    unrealized_gain_loss: Optional[Decimal] = None
    unrealized_gain_loss_percent: Optional[Decimal] = None
    day_change: Optional[Decimal] = None
    day_change_percent: Optional[Decimal] = None

    # Position details
    position_type: PositionType = PositionType.LONG
    description: Optional[str] = None

    # Timestamps
    last_updated: Optional[datetime] = None

    def __post_init__(self):
        """Validate and normalize position data after initialization."""
        # Ensure symbol is uppercase and clean
        self.symbol = self.symbol.strip().upper()

        # Ensure account number is uppercase
        self.account_number = self.account_number.strip().upper()

        # Convert string amounts to Decimal if needed
        for field in [
            "quantity",
            "last_price",
            "market_value",
            "cost_basis",
            "average_cost",
            "unrealized_gain_loss",
            "unrealized_gain_loss_percent",
            "day_change",
            "day_change_percent",
        ]:
            value = getattr(self, field)
            if value is not None and not isinstance(value, Decimal):
                try:
                    if isinstance(value, str):
                        # Handle string values with currency symbols, commas, and percentages
                        clean_value = (
                            value.replace("$", "")
                            .replace(",", "")
                            .replace("%", "")
                            .strip()
                        )
                        setattr(self, field, Decimal(clean_value))
                    else:
                        setattr(self, field, Decimal(str(value)))
                except (ValueError, TypeError):
                    if field == "quantity":
                        raise ValueError(f"Invalid quantity value: {value}")
                    setattr(self, field, None)

        # Validate required fields
        if self.quantity < 0 and self.position_type != PositionType.SHORT:
            raise ValueError("Quantity cannot be negative for long positions")

        # Calculate derived values if possible
        self._calculate_derived_values()

    def _calculate_derived_values(self):
        """Calculate derived values from available data."""
        # Calculate market value if not provided
        if self.market_value is None and self.last_price is not None:
            self.market_value = abs(self.quantity) * self.last_price

        # Calculate average cost if not provided
        if (
            self.average_cost is None
            and self.cost_basis is not None
            and self.quantity != 0
        ):
            self.average_cost = self.cost_basis / abs(self.quantity)

        # Calculate unrealized gain/loss if not provided
        if (
            self.unrealized_gain_loss is None
            and self.market_value is not None
            and self.cost_basis is not None
        ):
            self.unrealized_gain_loss = self.market_value - self.cost_basis

        # Calculate unrealized gain/loss percentage if not provided
        if (
            self.unrealized_gain_loss_percent is None
            and self.unrealized_gain_loss is not None
            and self.cost_basis is not None
            and self.cost_basis != 0
        ):
            self.unrealized_gain_loss_percent = (
                self.unrealized_gain_loss / self.cost_basis
            ) * 100

    @property
    def is_profitable(self) -> Optional[bool]:
        """Check if the position is currently profitable."""
        if self.unrealized_gain_loss is None:
            return None
        return self.unrealized_gain_loss > 0

    @property
    def is_cash_position(self) -> bool:
        """Check if this is a cash position."""
        return self.position_type == PositionType.CASH or self.symbol in [
            "SPAXX",
            "FDRXX",
            "FDVXX",
        ]

    @property
    def is_short_position(self) -> bool:
        """Check if this is a short position."""
        return self.position_type == PositionType.SHORT or self.quantity < 0

    @property
    def absolute_quantity(self) -> Decimal:
        """Get the absolute quantity (always positive)."""
        return abs(self.quantity)

    @property
    def formatted_quantity(self) -> str:
        """Get formatted quantity string."""
        return (
            f"{self.quantity:,.0f}"
            if self.quantity % 1 == 0
            else f"{self.quantity:,.2f}"
        )

    @property
    def formatted_last_price(self) -> str:
        """Get formatted last price string."""
        if self.last_price is None:
            return "N/A"
        return f"${self.last_price:.2f}"

    @property
    def formatted_market_value(self) -> str:
        """Get formatted market value string."""
        if self.market_value is None:
            return "N/A"
        return f"${self.market_value:,.2f}"

    @property
    def formatted_cost_basis(self) -> str:
        """Get formatted cost basis string."""
        if self.cost_basis is None:
            return "N/A"
        return f"${self.cost_basis:,.2f}"

    @property
    def formatted_unrealized_gain_loss(self) -> str:
        """Get formatted unrealized gain/loss string."""
        if self.unrealized_gain_loss is None:
            return "N/A"
        sign = "+" if self.unrealized_gain_loss >= 0 else ""
        return f"{sign}${self.unrealized_gain_loss:,.2f}"

    @property
    def formatted_unrealized_gain_loss_percent(self) -> str:
        """Get formatted unrealized gain/loss percentage string."""
        if self.unrealized_gain_loss_percent is None:
            return "N/A"
        sign = "+" if self.unrealized_gain_loss_percent >= 0 else ""
        return f"{sign}{self.unrealized_gain_loss_percent:.2f}%"

    @property
    def formatted_day_change(self) -> str:
        """Get formatted day change string."""
        if self.day_change is None:
            return "N/A"
        sign = "+" if self.day_change >= 0 else ""
        return f"{sign}${self.day_change:,.2f}"

    @property
    def formatted_day_change_percent(self) -> str:
        """Get formatted day change percentage string."""
        if self.day_change_percent is None:
            return "N/A"
        sign = "+" if self.day_change_percent >= 0 else ""
        return f"{sign}{self.day_change_percent:.2f}%"

    def to_dict(self) -> dict:
        """Convert position to dictionary representation."""
        return {
            "symbol": self.symbol,
            "quantity": float(self.quantity),
            "account_number": self.account_number,
            "last_price": float(self.last_price) if self.last_price else None,
            "market_value": float(self.market_value) if self.market_value else None,
            "cost_basis": float(self.cost_basis) if self.cost_basis else None,
            "average_cost": float(self.average_cost) if self.average_cost else None,
            "unrealized_gain_loss": (
                float(self.unrealized_gain_loss) if self.unrealized_gain_loss else None
            ),
            "unrealized_gain_loss_percent": (
                float(self.unrealized_gain_loss_percent)
                if self.unrealized_gain_loss_percent
                else None
            ),
            "day_change": float(self.day_change) if self.day_change else None,
            "day_change_percent": (
                float(self.day_change_percent) if self.day_change_percent else None
            ),
            "position_type": self.position_type.value,
            "description": self.description,
            "last_updated": (
                self.last_updated.isoformat() if self.last_updated else None
            ),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Position":
        """Create position from dictionary representation."""
        # Handle position_type conversion
        position_type = PositionType.LONG
        if data.get("position_type"):
            try:
                position_type = PositionType(data["position_type"])
            except ValueError:
                position_type = PositionType.OTHER

        # Handle datetime conversion
        last_updated = None
        if data.get("last_updated"):
            try:
                last_updated = datetime.fromisoformat(data["last_updated"])
            except ValueError:
                pass

        return cls(
            symbol=data["symbol"],
            quantity=data["quantity"],
            account_number=data["account_number"],
            last_price=data.get("last_price"),
            market_value=data.get("market_value"),
            cost_basis=data.get("cost_basis"),
            average_cost=data.get("average_cost"),
            unrealized_gain_loss=data.get("unrealized_gain_loss"),
            unrealized_gain_loss_percent=data.get("unrealized_gain_loss_percent"),
            day_change=data.get("day_change"),
            day_change_percent=data.get("day_change_percent"),
            position_type=position_type,
            description=data.get("description"),
            last_updated=last_updated,
        )


@dataclass
class PortfolioSummary:
    """Summary of all positions across accounts."""

    total_market_value: Decimal
    total_cost_basis: Decimal
    total_unrealized_gain_loss: Decimal
    total_unrealized_gain_loss_percent: Decimal
    total_day_change: Decimal
    total_day_change_percent: Decimal
    position_count: int
    last_updated: datetime

    @property
    def formatted_total_market_value(self) -> str:
        """Get formatted total market value string."""
        return f"${self.total_market_value:,.2f}"

    @property
    def formatted_total_cost_basis(self) -> str:
        """Get formatted total cost basis string."""
        return f"${self.total_cost_basis:,.2f}"

    @property
    def formatted_total_unrealized_gain_loss(self) -> str:
        """Get formatted total unrealized gain/loss string."""
        sign = "+" if self.total_unrealized_gain_loss >= 0 else ""
        return f"{sign}${self.total_unrealized_gain_loss:,.2f}"

    @property
    def formatted_total_unrealized_gain_loss_percent(self) -> str:
        """Get formatted total unrealized gain/loss percentage string."""
        sign = "+" if self.total_unrealized_gain_loss_percent >= 0 else ""
        return f"{sign}{self.total_unrealized_gain_loss_percent:.2f}%"
