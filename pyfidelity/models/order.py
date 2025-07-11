"""
Order data models for Fidelity API.

Defines data structures for representing trading orders and related information.
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Optional
from datetime import datetime


class OrderAction(Enum):
    """Order action types."""

    BUY = "buy"
    SELL = "sell"
    BUY_TO_COVER = "buy_to_cover"
    SELL_SHORT = "sell_short"


class OrderType(Enum):
    """Order type specifications."""

    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"
    STOP_LIMIT = "stop_limit"
    TRAILING_STOP = "trailing_stop"
    TRAILING_STOP_LIMIT = "trailing_stop_limit"


class OrderStatus(Enum):
    """Order status types."""

    PENDING = "pending"
    OPEN = "open"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    EXPIRED = "expired"


class TimeInForce(Enum):
    """Time in force specifications."""

    DAY = "day"
    GTC = "gtc"  # Good Till Cancelled
    IOC = "ioc"  # Immediate or Cancel
    FOK = "fok"  # Fill or Kill


@dataclass
class Order:
    """Represents a trading order."""

    # Required fields
    symbol: str
    quantity: Decimal
    action: OrderAction
    order_type: OrderType
    account_number: str

    # Optional fields
    order_id: Optional[str] = None
    limit_price: Optional[Decimal] = None
    stop_price: Optional[Decimal] = None
    time_in_force: TimeInForce = TimeInForce.DAY
    extended_hours: bool = False

    # Status and execution info
    status: OrderStatus = OrderStatus.PENDING
    filled_quantity: Optional[Decimal] = None
    average_fill_price: Optional[Decimal] = None
    commission: Optional[Decimal] = None

    # Timestamps
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    executed_at: Optional[datetime] = None

    def __post_init__(self):
        """Validate and normalize order data after initialization."""
        # Ensure symbol is uppercase
        self.symbol = self.symbol.strip().upper()

        # Ensure account number is uppercase
        self.account_number = self.account_number.strip().upper()

        # Convert string amounts to Decimal if needed
        for field in [
            "quantity",
            "limit_price",
            "stop_price",
            "filled_quantity",
            "average_fill_price",
            "commission",
        ]:
            value = getattr(self, field)
            if value is not None and not isinstance(value, Decimal):
                try:
                    if isinstance(value, str):
                        clean_value = value.replace("$", "").replace(",", "").strip()
                        setattr(self, field, Decimal(clean_value))
                    else:
                        setattr(self, field, Decimal(str(value)))
                except (ValueError, TypeError):
                    if field == "quantity":
                        raise ValueError(f"Invalid quantity value: {value}")
                    setattr(self, field, None)

        # Validate required fields
        if self.quantity <= 0:
            raise ValueError("Quantity must be positive")

        # Validate order type requirements
        if (
            self.order_type in [OrderType.LIMIT, OrderType.STOP_LIMIT]
            and self.limit_price is None
        ):
            raise ValueError(f"{self.order_type.value} orders require a limit price")

        if (
            self.order_type
            in [
                OrderType.STOP,
                OrderType.STOP_LIMIT,
                OrderType.TRAILING_STOP,
                OrderType.TRAILING_STOP_LIMIT,
            ]
            and self.stop_price is None
        ):
            raise ValueError(f"{self.order_type.value} orders require a stop price")

    @property
    def is_buy_order(self) -> bool:
        """Check if this is a buy order."""
        return self.action in [OrderAction.BUY, OrderAction.BUY_TO_COVER]

    @property
    def is_sell_order(self) -> bool:
        """Check if this is a sell order."""
        return self.action in [OrderAction.SELL, OrderAction.SELL_SHORT]

    @property
    def is_filled(self) -> bool:
        """Check if the order is completely filled."""
        return self.status == OrderStatus.FILLED

    @property
    def is_active(self) -> bool:
        """Check if the order is still active."""
        return self.status in [
            OrderStatus.PENDING,
            OrderStatus.OPEN,
            OrderStatus.PARTIALLY_FILLED,
        ]

    @property
    def remaining_quantity(self) -> Decimal:
        """Get the remaining unfilled quantity."""
        if self.filled_quantity is None:
            return self.quantity
        return self.quantity - self.filled_quantity

    @property
    def fill_percentage(self) -> Decimal:
        """Get the percentage of the order that has been filled."""
        if self.filled_quantity is None:
            return Decimal("0")
        return (self.filled_quantity / self.quantity) * 100

    @property
    def estimated_value(self) -> Optional[Decimal]:
        """Get estimated order value based on limit price or last known price."""
        price = self.limit_price or self.average_fill_price
        if price is not None:
            return self.quantity * price
        return None

    @property
    def formatted_quantity(self) -> str:
        """Get formatted quantity string."""
        return (
            f"{self.quantity:,.0f}"
            if self.quantity % 1 == 0
            else f"{self.quantity:,.2f}"
        )

    @property
    def formatted_limit_price(self) -> str:
        """Get formatted limit price string."""
        if self.limit_price is None:
            return "N/A"
        return f"${self.limit_price:.2f}"

    @property
    def formatted_stop_price(self) -> str:
        """Get formatted stop price string."""
        if self.stop_price is None:
            return "N/A"
        return f"${self.stop_price:.2f}"

    def to_dict(self) -> dict:
        """Convert order to dictionary representation."""
        return {
            "order_id": self.order_id,
            "symbol": self.symbol,
            "quantity": float(self.quantity),
            "action": self.action.value,
            "order_type": self.order_type.value,
            "account_number": self.account_number,
            "limit_price": float(self.limit_price) if self.limit_price else None,
            "stop_price": float(self.stop_price) if self.stop_price else None,
            "time_in_force": self.time_in_force.value,
            "extended_hours": self.extended_hours,
            "status": self.status.value,
            "filled_quantity": (
                float(self.filled_quantity) if self.filled_quantity else None
            ),
            "average_fill_price": (
                float(self.average_fill_price) if self.average_fill_price else None
            ),
            "commission": float(self.commission) if self.commission else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "executed_at": self.executed_at.isoformat() if self.executed_at else None,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Order":
        """Create order from dictionary representation."""
        # Handle enum conversions
        action = OrderAction(data["action"])
        order_type = OrderType(data["order_type"])
        time_in_force = TimeInForce(data.get("time_in_force", "day"))
        status = OrderStatus(data.get("status", "pending"))

        # Handle datetime conversions
        created_at = None
        updated_at = None
        executed_at = None

        if data.get("created_at"):
            try:
                created_at = datetime.fromisoformat(data["created_at"])
            except ValueError:
                pass

        if data.get("updated_at"):
            try:
                updated_at = datetime.fromisoformat(data["updated_at"])
            except ValueError:
                pass

        if data.get("executed_at"):
            try:
                executed_at = datetime.fromisoformat(data["executed_at"])
            except ValueError:
                pass

        return cls(
            order_id=data.get("order_id"),
            symbol=data["symbol"],
            quantity=data["quantity"],
            action=action,
            order_type=order_type,
            account_number=data["account_number"],
            limit_price=data.get("limit_price"),
            stop_price=data.get("stop_price"),
            time_in_force=time_in_force,
            extended_hours=data.get("extended_hours", False),
            status=status,
            filled_quantity=data.get("filled_quantity"),
            average_fill_price=data.get("average_fill_price"),
            commission=data.get("commission"),
            created_at=created_at,
            updated_at=updated_at,
            executed_at=executed_at,
        )


@dataclass
class OrderRequest:
    """Represents a request to place an order."""

    symbol: str
    quantity: Decimal
    action: OrderAction
    order_type: OrderType
    account_number: str
    limit_price: Optional[Decimal] = None
    stop_price: Optional[Decimal] = None
    time_in_force: TimeInForce = TimeInForce.DAY
    extended_hours: bool = False
    dry_run: bool = True  # Default to dry run for safety

    def to_order(self) -> Order:
        """Convert order request to an Order object."""
        return Order(
            symbol=self.symbol,
            quantity=self.quantity,
            action=self.action,
            order_type=self.order_type,
            account_number=self.account_number,
            limit_price=self.limit_price,
            stop_price=self.stop_price,
            time_in_force=self.time_in_force,
            extended_hours=self.extended_hours,
            created_at=datetime.now(),
        )
