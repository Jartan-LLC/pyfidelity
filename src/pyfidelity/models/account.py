"""The account model: an account's number, name, balances and positions."""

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
    when Fidelity gives no amount for it, when the account comes from the positions download
    alone, or when the amount couldn't be read; only the last is in `balance_errors`.

    An error compares by identity, so accounts from two reads compare unequal while either
    holds one in `balance_errors`.

    Attributes:
        account_number: The number, as Fidelity lists it; for an account known only from the
            positions download, in capitals and without surrounding spaces.
        account_name: The name Fidelity shows, in Fidelity's casing: the nickname, if the user
            set one. "" if Fidelity gives none.
        total_value: The account's total value. Negative if Fidelity reports it so.
        cash_available_to_withdraw: Cash that can leave the account now. This isn't buying
            power: it can be lower than the cash available to trade.
        balances_as_of: The time Fidelity gives for the balances, in UTC.
            None if the response has no such time, it isn't one, or the account comes from the
            positions download alone.
        positions: The holdings the positions download lists for the account; [] when it lists
            none. None when they weren't read: in accounts from `get_simple_accounts()`, and in
            managed accounts, which the download skips.
        balance_errors: The error for each balance that couldn't be read, by field name
            ("total_value", "cash_available_to_withdraw"). Filled only with
            `allow_unreadable_balances=True`; {} when both balances were read or none were
            reported.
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
