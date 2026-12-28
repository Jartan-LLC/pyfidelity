"""An order to place, and what came of placing it."""

from dataclasses import dataclass, fields
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from pyfidelity._redaction import mask_account, model_repr
from pyfidelity.exceptions import ValidationError


class OrderAction(Enum):
    """Whether an order buys or sells.

    Attributes:
        BUY: Buy shares of the symbol.
        SELL: Sell shares the account holds.
    """

    BUY = "buy"
    SELL = "sell"


class OrderType(Enum):
    """Whether an order is a market or a limit order.

    Attributes:
        MARKET: Trade at the market's price, without a limit.
        LIMIT: Trade at the order's `limit_price` or better.
    """

    MARKET = "market"
    LIMIT = "limit"


@dataclass(kw_only=True)
class Order:
    """An order to place: what `place_order()` is asked for, never what came of it.

    `quantity`, `action`, `order_type` and `limit_price` take only the types they are annotated
    with, never a string, an int or a float. A string becomes an enum with `OrderAction("buy")`.
    Whether the values can be traded is checked by `place_order()`.

    Raises:
        ValidationError: If one of those four has a value of another type.

    Attributes:
        account_number: The number of the account to trade in.
        symbol: The symbol to trade.
        quantity: The number of shares. `place_order()` refuses zero, a negative number and
            more than 1,000,000.
        action: Whether to buy or sell.
        order_type: Whether to place a market or a limit order.
        dry: Whether to stop after Fidelity's preview. Only False places the order.
        limit_price: The limit price per share in US dollars. A limit order needs it, above 0
            and at most 10,000,000; `place_order()` refuses a market order that has one.
        created_at: When the order was created. If None, `place_order()` puts the current time
            in its result's `request`.
    """

    account_number: str
    symbol: str
    quantity: Decimal
    action: OrderAction
    order_type: OrderType
    dry: bool = True
    limit_price: Decimal | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        """Check the types of the fields the class docstring names.

        Raises:
            ValidationError: If one has a value of a type it doesn't take.
        """
        self._check_type("quantity", self.quantity, Decimal)
        self._check_type("action", self.action, OrderAction)
        self._check_type("order_type", self.order_type, OrderType)
        if self.limit_price is not None:
            self._check_type("limit_price", self.limit_price, Decimal)

    @staticmethod
    def _check_type(field: str, value: object, expected: type) -> None:
        if not isinstance(value, expected):
            raise ValidationError(
                f"Order.{field} must be {expected.__name__}, not {type(value).__name__}"
            )

    def __repr__(self) -> str:
        """Show what to_safe_dict() returns."""
        return model_repr(self, self.account_number, self.to_safe_dict)

    def to_safe_dict(self) -> dict[str, Any]:
        """Return the order as logs and errors may show it.

        Returns:
            Every field but `created_at`, by name, the numbers and enums as text. The account
            number is masked (``***5678``) under `account_suffix`, which is None if it isn't
            a string.
        """
        # mask_account() returns a short list whole, full number included.
        account_is_text = isinstance(self.account_number, str)  # pyright: ignore[reportUnnecessaryIsInstance]
        return {
            "symbol": self.symbol,
            "quantity": str(self.quantity),
            "action": self.action.value,
            "order_type": self.order_type.value,
            "account_suffix": mask_account(self.account_number) if account_is_text else None,
            "dry": self.dry,
            "limit_price": None if self.limit_price is None else str(self.limit_price),
        }


class OrderOutcome(Enum):
    """What came of an order.

    Attributes:
        PREVIEWED: A dry order: Fidelity's preview passed every check a live order must pass,
            and nothing was placed.
        PLACED: Fidelity confirmed that it received the order.
    """

    PREVIEWED = "previewed"
    PLACED = "placed"


@dataclass(kw_only=True, frozen=True)
class OrderResult:
    """What `place_order()` did with an order.

    Attributes:
        request: The order as asked, with `created_at` filled in.
        outcome: Whether the order was only previewed or was placed.
        entered_order_type: The order type entered on the trade ticket.
        entered_limit_price: The limit price entered on the trade ticket, in US dollars. It
            equals the one asked for, but may lack its trailing zeros. None for a market order.
        placed_at: When pyfidelity saw Fidelity's confirmation, in UTC. None if the order was
            only previewed.
        confirmation_number: Fidelity's confirmation number. None if the order was only
            previewed, or was placed and the page showed no number that can be told for certain.
    """

    request: Order
    outcome: OrderOutcome
    entered_order_type: OrderType
    entered_limit_price: Decimal | None
    placed_at: datetime | None
    confirmation_number: str | None

    def __repr__(self) -> str:
        """Show every field, the request as its own repr shows it."""
        account_number = getattr(self.request, "account_number", None)
        return model_repr(
            self, account_number, lambda: {f.name: getattr(self, f.name) for f in fields(self)}
        )
