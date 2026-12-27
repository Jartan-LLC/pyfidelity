"""
Account integration tests.

Tests account functionality using the top-level FidelityAsyncClient methods.
"""

from datetime import datetime
from decimal import Decimal

import pytest

from pyfidelity import (
    Account,
    FidelityAsyncClient,
    Position,
    PositionType,
)

pytestmark = pytest.mark.integration


def validate_account_data(account: Account) -> list[str]:
    """Validate basic account data structure and return any errors."""
    errors: list[str] = []

    # Check required fields exist and are not None
    if not account.account_number:
        errors.append("account_number is missing or empty")
    if not account.account_name:
        errors.append("account_name is missing or empty")

    # Check field types
    if not isinstance(account.account_number, str):
        errors.append("account_number should be string")
    if not isinstance(account.account_name, str):
        errors.append("account_name should be string")
    # A balance is None when Fidelity reports no amount for it.
    if not isinstance(account.total_value, (Decimal, type(None))):
        errors.append("total_value should be Decimal or None")
    if not isinstance(account.cash_available_to_withdraw, (Decimal, type(None))):
        errors.append("cash_available_to_withdraw should be Decimal or None")

    # Positions are None in a managed account, which the download skips.
    if not isinstance(account.positions, (list, type(None))):
        errors.append("positions should be a list or None")

    return errors


def validate_position_data(position: Position) -> list[str]:
    """Validate basic position data structure and return any errors."""
    errors: list[str] = []

    # Check required fields exist and are not None
    if not position.account_number:
        errors.append("account_number is missing or empty")
    if not position.account_name:
        errors.append("account_name is missing or empty")
    if not position.symbol:
        errors.append("symbol is missing or empty")
    if position.position_type is None:
        errors.append("position_type is missing")

    # Check field types
    if not isinstance(position.account_number, str):
        errors.append("account_number should be string")
    if not isinstance(position.account_name, str):
        errors.append("account_name should be string")
    if not isinstance(position.symbol, str):
        errors.append("symbol should be string")
    if not isinstance(position.position_type, PositionType):
        errors.append("position_type should be PositionType enum")

    return errors


@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_accounts(client: FidelityAsyncClient):
    """Test client.get_accounts() returns valid account data."""
    accounts = await client.get_accounts()

    # Should return a list
    assert isinstance(accounts, list), "get_accounts() should return a list"

    # Should have at least one account
    assert len(accounts) > 0, "Should have at least one account"

    # Each account should be valid
    for i, account in enumerate(accounts):
        assert isinstance(account, Account), f"Account {i} should be Account instance"

        errors = validate_account_data(account)
        assert not errors, f"Account {i} validation errors: {', '.join(errors)}"


@pytest.mark.accounts
@pytest.mark.asyncio
async def test_get_positions(client: FidelityAsyncClient):
    """Test client.get_positions() returns valid position data."""
    positions = await client.get_positions()

    # Should return a dict of account_number -> list of positions
    assert isinstance(positions, dict), "get_positions() should return a dict"

    # Should have at least one account with positions
    assert len(positions) > 0, "Should have at least one account with positions"

    # Validate each account's positions
    for account_number, account_positions in positions.items():
        assert isinstance(account_number, str), f"Account number {account_number} should be string"
        assert isinstance(account_positions, list), (
            f"Positions for {account_number} should be a list"
        )

        # Validate each position
        for i, position in enumerate(account_positions):
            assert isinstance(position, Position), (
                f"Position {i} in {account_number} should be Position instance"
            )

            errors = validate_position_data(position)
            assert not errors, (
                f"Position {i} in {account_number} validation errors: {', '.join(errors)}"
            )

            # Position should belong to the correct account
            assert position.account_number == account_number, (
                f"Position {i} account_number mismatch"
            )


@pytest.mark.accounts
@pytest.mark.asyncio
async def test_account_data_structure(client: FidelityAsyncClient):
    """Validate returned account objects have required fields."""
    accounts = await client.get_accounts()

    for account in accounts:
        # Test account number format (should be alphanumeric)
        assert account.account_number.replace("-", "").isalnum(), (
            f"Invalid account number format: {account.account_number}"
        )

        # Test that total_value and cash_available_to_withdraw, where shown, are non-negative
        assert account.total_value is None or account.total_value >= 0, (
            f"Total value should be non-negative: {account.total_value}"
        )
        assert (
            account.cash_available_to_withdraw is None or account.cash_available_to_withdraw >= 0
        ), (
            f"Cash available to withdraw should be non-negative: {account.cash_available_to_withdraw}"
        )

        # Test that balances_as_of is set if present
        if account.balances_as_of:
            assert isinstance(account.balances_as_of, datetime), "balances_as_of should be datetime"


@pytest.mark.accounts
@pytest.mark.asyncio
async def test_position_data_structure(client: FidelityAsyncClient):
    """Validate returned position objects have required fields."""
    positions = await client.get_positions()

    for account_positions in positions.values():
        for position in account_positions:
            # Test symbol format (should be uppercase letters/numbers)
            assert position.symbol.isupper(), f"Symbol should be uppercase: {position.symbol}"
            assert position.symbol.isalnum(), f"Invalid symbol format: {position.symbol}"

            # Test position type is valid
            assert position.position_type in PositionType, (
                f"Invalid position type: {position.position_type}"
            )

            # Test numeric fields are Decimal if present
            numeric_fields = [
                "quantity",
                "last_price",
                "current_value",
                "total_cost_basis",
                "average_cost_basis",
            ]
            for field_name in numeric_fields:
                field_value = getattr(position, field_name)
                if field_value is not None:
                    assert isinstance(field_value, Decimal), (
                        f"{field_name} should be Decimal: {field_value}"
                    )

            # Test percentage fields are Decimal if present
            percent_fields = [
                "todays_gain_loss_percent",
                "total_gain_loss_percent",
                "percent_of_account",
            ]
            for field_name in percent_fields:
                field_value = getattr(position, field_name)
                if field_value is not None:
                    assert isinstance(field_value, Decimal), (
                        f"{field_name} should be Decimal: {field_value}"
                    )


@pytest.mark.accounts
@pytest.mark.asyncio
async def test_accounts_have_positions(client: FidelityAsyncClient):
    """Verify accounts contain their position data correctly."""
    accounts = await client.get_accounts()
    positions = await client.get_positions()

    # Create a mapping of account numbers from accounts list
    account_numbers = {account.account_number for account in accounts}

    # Verify that positions dict contains data for accounts we retrieved
    for account_number in positions:
        assert account_number in account_numbers, (
            f"Position data for unknown account: {account_number}"
        )

    # Verify that accounts have their positions populated
    for account in accounts:
        if account.account_number in positions:
            expected_positions = positions[account.account_number]
            assert account.positions is not None, "get_accounts() should fill positions"
            assert len(account.positions) == len(expected_positions), (
                f"Account {account.account_number} position count mismatch"
            )

            # Verify positions match
            for i, (account_pos, expected_pos) in enumerate(
                zip(account.positions, expected_positions, strict=False)
            ):
                assert account_pos.symbol == expected_pos.symbol, (
                    f"Position {i} symbol mismatch in {account.account_number}"
                )
                assert account_pos.account_number == account.account_number, (
                    f"Position {i} account_number mismatch"
                )


@pytest.mark.accounts
@pytest.mark.asyncio
async def test_account_consistency(client: FidelityAsyncClient):
    """Test that account data is consistent between calls."""
    # Get accounts twice
    accounts1 = await client.get_accounts()
    accounts2 = await client.get_accounts()

    # Should have same number of accounts
    assert len(accounts1) == len(accounts2), "Account count should be consistent"

    # Account numbers should be the same
    account_numbers1 = {acc.account_number for acc in accounts1}
    account_numbers2 = {acc.account_number for acc in accounts2}
    assert account_numbers1 == account_numbers2, "Account numbers should be consistent"

    # Account names should be the same
    for acc1 in accounts1:
        acc2 = next(acc for acc in accounts2 if acc.account_number == acc1.account_number)
        assert acc1.account_name == acc2.account_name, (
            f"Account name changed for {acc1.account_number}"
        )
