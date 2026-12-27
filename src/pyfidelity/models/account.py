"""Account data models for Fidelity API.

Defines data structures for representing Fidelity accounts and related information.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from pyfidelity._redaction import mask_account, model_repr
from pyfidelity.exceptions import AccountError
from pyfidelity.models.position import Position


@dataclass(kw_only=True)
class Account:
    """A Fidelity account with its balances and, when they were read, its positions.

    Balances are US dollars, with at least two decimal places. A balance is None, never 0,
    when Fidelity gives no amount for it or when the amount couldn't be read; only the second
    is in `balance_errors`.

    An error compares by identity, so accounts from two reads compare unequal while either
    holds one in `balance_errors`.

    Attributes:
        account_number: The number, as Fidelity lists it.
        account_name: The name Fidelity shows, in Fidelity's casing: the nickname, if the user
            set one. "" if Fidelity gives none.
        total_value: The account's total value (Fidelity's `totalAcctVal`). Negative if
            Fidelity reports it so.
        cash_available_to_withdraw: Cash that can leave the account now (Fidelity's
            `totalAcctCashToWithdraw`). This isn't buying power: it can be lower than the cash
            available to trade.
        balances_as_of: The time Fidelity gives for the balances (its `asOfDateTime`), in UTC.
            None if the response has no such time, or it isn't one.
        positions: The holdings the positions download lists for the account; [] when it lists
            none. None when they weren't read: in accounts from `get_simple_accounts()`, and in
            managed accounts, which the download skips.
        balance_errors: The error for each balance that couldn't be read, by field name
            ("total_value", "cash_available_to_withdraw"). Filled only with
            `allow_unreadable_balances=True`; {} when both balances were read.
    """

    account_number: str
    account_name: str
    total_value: Decimal | None
    cash_available_to_withdraw: Decimal | None
    balances_as_of: datetime | None = None
    positions: list[Position] | None = None
    balance_errors: dict[str, AccountError] = field(default_factory=dict[str, AccountError])

    def __repr__(self) -> str:
        """Show the masked account number only."""
        return model_repr(
            self,
            self.account_number,
            lambda: {"account_number": mask_account(self.account_number)},
        )

    # def __post_init__(self):
    #     """Validate and normalize account data after initialization."""
    #     # Ensure account number is uppercase and clean
    #     self.account_number = self.account_number.strip().upper()

    #     # Convert string amounts to Decimal if needed
    #     for field in [
    #         "balance",
    #         "cash_available_to_withdraw",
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
    # def formatted_cash_available_to_withdraw(self) -> str:
    #     """Get formatted available cash string."""
    #     if self.cash_available_to_withdraw is None:
    #         return "N/A"
    #     return f"${self.cash_available_to_withdraw:,.2f}"
