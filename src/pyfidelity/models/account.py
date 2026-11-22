"""Account data models for Fidelity API.

Defines data structures for representing Fidelity accounts and related information.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import Enum

from pyfidelity.exceptions import AccountError
from pyfidelity.models.position import Position


class AccountType(Enum):
    """Types of Fidelity accounts."""

    INDIVIDUAL = "individual"
    JOINT = "joint"
    ROTH_IRA = "roth_ira"
    TRADITIONAL_IRA = "traditional_ira"
    ROLLOVER_IRA = "rollover_ira"
    SEP_IRA = "sep_ira"
    SIMPLE_IRA = "simple_ira"
    TRUST = "trust"
    CORPORATE = "corporate"
    PARTNERSHIP = "partnership"
    HSA = "hsa"
    COVERDELL_ESA = "coverdell_esa"
    UTMA_UGMA = "utma_ugma"
    OTHER = "other"


@dataclass
class Account:
    """Represents a Fidelity account."""

    # Required fields
    account_number: str
    account_name: str
    account_type: AccountType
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
    # def is_retirement_account(self) -> bool:
    #     """Check if this is a retirement account."""
    #     retirement_types = {
    #         AccountType.ROTH_IRA,
    #         AccountType.TRADITIONAL_IRA,
    #         AccountType.ROLLOVER_IRA,
    #         AccountType.SEP_IRA,
    #         AccountType.SIMPLE_IRA,
    #     }
    #     return self.account_type in retirement_types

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

    # def to_dict(self) -> dict:
    #     """Convert account to dictionary representation."""
    #     return {
    #         "account_number": self.account_number,
    #         "nickname": self.nickname,
    #         "account_type": self.account_type.value if self.account_type else None,
    #         "balance": float(self.balance) if self.balance else None,
    #         "available_cash": (
    #             float(self.available_cash) if self.available_cash else None
    #         ),
    #         "buying_power": float(self.buying_power) if self.buying_power else None,
    #         "day_change": float(self.day_change) if self.day_change else None,
    #         "day_change_percent": (
    #             float(self.day_change_percent) if self.day_change_percent else None
    #         ),
    #         "total_gain_loss": (
    #             float(self.total_gain_loss) if self.total_gain_loss else None
    #         ),
    #         "total_gain_loss_percent": (
    #             float(self.total_gain_loss_percent)
    #             if self.total_gain_loss_percent
    #             else None
    #         ),
    #         "last_updated": (
    #             self.last_updated.isoformat() if self.last_updated else None
    #         ),
    #     }

    # @classmethod
    # def from_dict(cls, data: dict) -> "Account":
    #     """Create account from dictionary representation."""
    #     # Handle account_type conversion
    #     account_type = None
    #     if data.get("account_type"):
    #         try:
    #             account_type = AccountType(data["account_type"])
    #         except ValueError:
    #             account_type = AccountType.OTHER

    #     # Handle datetime conversion
    #     last_updated = None
    #     if data.get("last_updated"):
    #         try:
    #             last_updated = datetime.fromisoformat(data["last_updated"])
    #         except ValueError:
    #             pass

    #     return cls(
    #         account_number=data["account_number"],
    #         nickname=data.get("nickname"),
    #         account_type=account_type,
    #         balance=data.get("balance"),
    #         available_cash=data.get("available_cash"),
    #         buying_power=data.get("buying_power"),
    #         day_change=data.get("day_change"),
    #         day_change_percent=data.get("day_change_percent"),
    #         total_gain_loss=data.get("total_gain_loss"),
    #         total_gain_loss_percent=data.get("total_gain_loss_percent"),
    #         last_updated=last_updated,
    #     )
