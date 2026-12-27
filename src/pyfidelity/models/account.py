"""Account data models for Fidelity API.

Defines data structures for representing Fidelity accounts and related information.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from pyfidelity.exceptions import AccountError
from pyfidelity.models.position import Position


@dataclass
class Account:
    """Represents a Fidelity account."""

    # Required fields
    account_number: str
    account_name: str
    # At least two decimal places, as Fidelity's pages show them (1234.50). None,
    # never 0, when Fidelity reports no amount for the balance, or when it could
    # not be read and balance_errors has its field name.
    total_value: Decimal | None
    available_cash: Decimal | None

    # Optional fields
    positions: list[Position] = field(default_factory=list[Position])
    last_updated: datetime | None = None
    # Field name ("total_value", "available_cash") -> the error that left it
    # None. Filled only by get_accounts(allow_unreadable_balances=True) and
    # get_simple_accounts(allow_unreadable_balances=True). An AccountError
    # compares by identity, so Accounts from separate reads compare unequal
    # while either holds one.
    balance_errors: dict[str, AccountError] = field(default_factory=dict[str, AccountError])

    # def __post_init__(self):
    #     """Validate and normalize account data after initialization."""
    #     # Ensure account number is uppercase and clean
    #     self.account_number = self.account_number.strip().upper()

    #     # Convert string amounts to Decimal if needed
    #     for field in [
    #         "balance",
    #         "available_cash",
    #         "buying_power",
    #         "day_change",
    #         "total_gain_loss",
    #         "day_change_percent",
    #         "total_gain_loss_percent",
    #     ]:
    #         value = getattr(self, field)
    #         if value is not None and not isinstance(value, Decimal):
    #             try:
    #                 # Handle string values with currency symbols and commas
    #                 if isinstance(value, str):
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
    #                 setattr(self, field, None)

    # @property
    # def display_name(self) -> str:
    #     """Get display name for the account."""
    #     if self.nickname:
    #         return f"{self.nickname} ({self.account_number})"
    #     return self.account_number

    # @property
    # def formatted_balance(self) -> str:
    #     """Get formatted balance string."""
    #     if self.balance is None:
    #         return "N/A"
    #     return f"${self.balance:,.2f}"

    # @property
    # def formatted_available_cash(self) -> str:
    #     """Get formatted available cash string."""
    #     if self.available_cash is None:
    #         return "N/A"
    #     return f"${self.available_cash:,.2f}"
