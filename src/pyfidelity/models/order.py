"""
Order data models for Fidelity API.

Defines data structures for representing trading orders and related information.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, Optional


class OrderAction(Enum):
    """Order action types."""

    BUY = "buy"
    SELL = "sell"


class OrderType(Enum):
    """Order type specifications."""

    MARKET = "market"
    LIMIT = "limit"


@dataclass
class Order:
    """Represents a trading order."""

    # Required fields
    account_number: str
    symbol: str
    quantity: Decimal
    action: OrderAction
    order_type: OrderType
    dry: bool = True  # Default to dry run for safety

    # Optional fields
    extended_hours: bool = (
        False  # Changes market orders to limit orders for extended hours
    )
    push_penny: bool = False  # Changes market orders to limit orders for penny stocks
    limit_price: Optional[Decimal] = None

    # Status
    executed: bool = False

    # Timestamps
    created_at: Optional[datetime] = None
    executed_at: Optional[datetime] = None

    def to_safe_dict(self) -> Dict[str, Any]:
        """
        Return sanitized order data for logging/exceptions.

        Returns:
            Dictionary with sanitized order information that's safe to log
        """
        return {
            "symbol": self.symbol,
            "quantity": str(self.quantity),  # Convert Decimal to string
            "action": self.action.value,
            "order_type": self.order_type.value,
            "account_suffix": (
                self.account_number[-4:]
                if self.account_number and len(self.account_number) > 4
                else self.account_number
            ),
            "dry": self.dry,
            "extended_hours": self.extended_hours,
            "push_penny": self.push_penny,
            "limit_price": str(self.limit_price) if self.limit_price else None,
            "executed": self.executed,
        }
