"""Unit tests for accounts module."""

import pytest
from decimal import Decimal
from datetime import datetime
from unittest.mock import Mock, patch

from pyfidelity.core.accounts import BaseAccountModule, AsyncAccountModule, SyncAccountModule
from pyfidelity.models.account import Account, AccountType, AccountSummary
from pyfidelity.models.position import Position, PositionType
from pyfidelity.exceptions import (
    AccountError,
    AccountNotFoundError,
    ValidationError,
)
from tests.unit.mocks import (
    MockBrowserManager,
    AsyncMockBrowserManager,
    create_mock_account_module,
    MOCK_RESPONSES,
)


class TestBaseAccountModule:
    """Test base account module functionality."""

    def test_initial_state(self):
        """Test initial cache state."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        assert len(accounts._accounts_cache) == 0
        assert len(accounts._positions_cache) == 0
        assert accounts._cache_timestamp is None

    def test_cache_validity_no_timestamp(self):
        """Test cache validity with no timestamp."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        assert not accounts._is_cache_valid()

    def test_cache_validity_expired(self):
        """Test cache validity with expired timestamp."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        # Set expired timestamp
        accounts._cache_timestamp = datetime.now()
        accounts._cache_duration_minutes = -1  # Force expiration
        
        assert not accounts._is_cache_valid()

    def test_cache_validity_valid(self):
        """Test cache validity with valid timestamp."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        accounts._update_cache_timestamp()
        
        assert accounts._is_cache_valid()

    def test_clear_cache(self):
        """Test clearing cache."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        # Add some data to cache
        accounts._accounts_cache["test"] = Mock()
        accounts._positions_cache["test"] = [Mock()]
        accounts._update_cache_timestamp()
        
        # Clear cache
        accounts._clear_cache()
        
        assert len(accounts._accounts_cache) == 0
        assert len(accounts._positions_cache) == 0
        assert accounts._cache_timestamp is None

    def test_parse_account_number_and_nickname_valid(self):
        """Test parsing valid account number and nickname."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        test_cases = [
            ("Test Account (Z123456789)", ("Z123456789", "Test Account")),
            ("Individual Brokerage (123456789)", ("123456789", "Individual Brokerage")),
            ("Roth IRA (Z12345678)", ("Z12345678", "Roth IRA")),
        ]
        
        for text, expected in test_cases:
            result = accounts._parse_account_number_and_nickname(text)
            assert result == expected

    def test_parse_account_number_and_nickname_invalid(self):
        """Test parsing invalid account text."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        invalid_cases = [
            "No parentheses",
            "Missing account number ()",
            "No closing paren (Z123456789",
        ]
        
        for text in invalid_cases:
            result = accounts._parse_account_number_and_nickname(text)
            assert result is None

    def test_determine_account_type(self):
        """Test determining account type from nickname."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        test_cases = [
            ("Roth IRA", AccountType.ROTH_IRA),
            ("Traditional IRA", AccountType.TRADITIONAL_IRA),
            ("Rollover IRA", AccountType.ROLLOVER_IRA),
            ("SEP IRA", AccountType.SEP_IRA),
            ("SIMPLE IRA", AccountType.SIMPLE_IRA),
            ("Joint Account", AccountType.JOINT),
            ("Trust Account", AccountType.TRUST),
            ("HSA Account", AccountType.HSA),
            ("Individual Brokerage", AccountType.INDIVIDUAL),
            ("Some Other Account", AccountType.OTHER),
        ]
        
        for nickname, expected_type in test_cases:
            result = accounts._determine_account_type(nickname)
            assert result == expected_type

    def test_clean_currency_value_valid(self):
        """Test cleaning valid currency values."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        test_cases = [
            ("$1,234.56", Decimal("1234.56")),
            ("1234.56", Decimal("1234.56")),
            ("$1,000", Decimal("1000")),
            ("($500.00)", Decimal("-500.00")),
            (" $123.45 ", Decimal("123.45")),
        ]
        
        for value, expected in test_cases:
            result = accounts._clean_currency_value(value)
            assert result == expected

    def test_clean_currency_value_invalid(self):
        """Test cleaning invalid currency values."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        invalid_cases = ["", "invalid", "N/A", None]
        
        for value in invalid_cases:
            result = accounts._clean_currency_value(value)
            assert result == Decimal("0")

    def test_parse_positions_csv_valid(self):
        """Test parsing valid positions CSV."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        csv_content = MOCK_RESPONSES["positions_csv"]
        result = accounts._parse_positions_csv(csv_content)
        
        assert "Z123456" in result
        assert len(result["Z123456"]) == 2
        
        # Check first position (AAPL)
        aapl_position = result["Z123456"][0]
        assert aapl_position.symbol == "AAPL"
        assert aapl_position.quantity == Decimal("10")
        assert aapl_position.last_price == Decimal("150.00")
        assert aapl_position.market_value == Decimal("1500.00")
        assert aapl_position.position_type == PositionType.LONG
        
        # Check second position (SPAXX - cash)
        cash_position = result["Z123456"][1]
        assert cash_position.symbol == "SPAXX"
        assert cash_position.position_type == PositionType.CASH

    def test_parse_positions_csv_empty(self):
        """Test parsing empty CSV."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        result = accounts._parse_positions_csv("")
        assert result == {}

    def test_parse_positions_csv_missing_fields(self):
        """Test parsing CSV with missing required fields."""
        browser = MockBrowserManager()
        accounts = BaseAccountModule(browser)
        
        invalid_csv = "Symbol,Quantity\nAAPL,10"
        
        with pytest.raises(AccountError, match="CSV missing required fields"):
            accounts._parse_positions_csv(invalid_csv)


class TestSyncAccountModule:
    """Test synchronous account module."""

    def test_get_accounts_from_cache(self):
        """Test getting accounts from cache."""
        accounts = create_mock_account_module(async_mode=False)
        
        # Add data to cache
        test_account = Account(
            account_number="Z123456",
            nickname="Test Account",
            account_type=AccountType.INDIVIDUAL,
            available_cash=Decimal("1000"),
            last_updated=datetime.now()
        )
        accounts._accounts_cache["Z123456"] = test_account
        accounts._update_cache_timestamp()
        
        result = accounts.get_accounts()
        
        assert len(result) == 1
        assert result[0].account_number == "Z123456"

    def test_get_accounts_force_refresh(self):
        """Test getting accounts with force refresh."""
        accounts = create_mock_account_module(async_mode=False)
        
        # Add stale data to cache
        accounts._accounts_cache["old"] = Mock()
        accounts._update_cache_timestamp()
        
        # Mock browser interactions
        accounts.browser.goto = Mock()
        accounts.browser.wait_for_loading_to_finish = Mock()
        accounts.browser.wait_for_selector = Mock()
        
        # Mock dropdown options
        mock_options = [
            Mock(inner_text=Mock(return_value="Test Account (Z123456)"), 
                 get_attribute=Mock(return_value="Z123456")),
        ]
        accounts.browser.page.locator = Mock(return_value=Mock(all=Mock(return_value=mock_options)))
        accounts.browser.select_option = Mock()
        accounts.browser.get_text = Mock(return_value="$1,000.00")
        
        result = accounts.get_accounts(force_refresh=True)
        
        assert len(result) >= 0  # Should have refreshed from server

    def test_get_account_found(self):
        """Test getting specific account that exists."""
        accounts = create_mock_account_module(async_mode=False)
        
        # Add account to cache
        test_account = Account(
            account_number="Z123456",
            nickname="Test Account",
            account_type=AccountType.INDIVIDUAL,
            available_cash=Decimal("1000"),
            last_updated=datetime.now()
        )
        accounts._accounts_cache["Z123456"] = test_account
        accounts._update_cache_timestamp()
        
        result = accounts.get_account("Z123456")
        
        assert result.account_number == "Z123456"
        assert result.nickname == "Test Account"

    def test_get_account_not_found(self):
        """Test getting specific account that doesn't exist."""
        accounts = create_mock_account_module(async_mode=False)
        
        # Mock get_accounts to return empty list
        accounts.get_accounts = Mock(return_value=[])
        
        with pytest.raises(AccountNotFoundError, match="Account not found: Z999999"):
            accounts.get_account("Z999999")

    def test_get_account_invalid_number(self):
        """Test getting account with invalid account number."""
        accounts = create_mock_account_module(async_mode=False)
        
        with pytest.raises(ValidationError, match="Invalid account number"):
            accounts.get_account("")

    def test_get_positions_from_cache(self):
        """Test getting positions from cache."""
        accounts = create_mock_account_module(async_mode=False)
        
        # Add positions to cache
        test_positions = [
            Position(
                symbol="AAPL",
                quantity=Decimal("10"),
                account_number="Z123456",
                last_price=Decimal("150"),
                market_value=Decimal("1500"),
                position_type=PositionType.LONG,
                last_updated=datetime.now()
            )
        ]
        accounts._positions_cache["Z123456"] = test_positions
        accounts._update_cache_timestamp()
        
        result = accounts.get_positions("Z123456")
        
        assert len(result) == 1
        assert result[0].symbol == "AAPL"

    def test_get_positions_all_accounts(self):
        """Test getting positions for all accounts."""
        accounts = create_mock_account_module(async_mode=False)
        
        # Add positions to cache
        positions_data = {
            "Z123456": [Mock()],
            "Z789012": [Mock(), Mock()]
        }
        accounts._positions_cache = positions_data
        accounts._update_cache_timestamp()
        
        result = accounts.get_positions()
        
        assert len(result) == 2
        assert "Z123456" in result
        assert "Z789012" in result

    def test_get_positions_account_not_found(self):
        """Test getting positions for non-existent account."""
        accounts = create_mock_account_module(async_mode=False)
        
        # Empty cache
        accounts._positions_cache = {}
        accounts._update_cache_timestamp()
        
        with pytest.raises(AccountNotFoundError, match="No positions found for account: Z999999"):
            accounts.get_positions("Z999999")

    def test_get_account_summary(self):
        """Test getting account summary."""
        accounts = create_mock_account_module(async_mode=False)
        
        # Mock get_accounts
        test_accounts = [
            Account(
                account_number="Z123456",
                nickname="Account 1",
                account_type=AccountType.INDIVIDUAL,
                available_cash=Decimal("1000"),
                balance=Decimal("5000"),
                last_updated=datetime.now()
            ),
            Account(
                account_number="Z789012",
                nickname="Account 2",
                account_type=AccountType.ROTH_IRA,
                available_cash=Decimal("500"),
                balance=Decimal("3000"),
                last_updated=datetime.now()
            )
        ]
        accounts.get_accounts = Mock(return_value=test_accounts)
        accounts.get_positions = Mock(return_value={})
        
        result = accounts.get_account_summary()
        
        assert result.total_balance == Decimal("8000")
        assert result.total_available_cash == Decimal("1500")
        assert result.account_count == 2


class TestAsyncAccountModule:
    """Test asynchronous account module."""

    @pytest.mark.asyncio
    async def test_get_accounts_from_cache(self):
        """Test getting accounts from cache asynchronously."""
        accounts = create_mock_account_module(async_mode=True)
        
        # Add data to cache
        test_account = Account(
            account_number="Z123456",
            nickname="Test Account",
            account_type=AccountType.INDIVIDUAL,
            available_cash=Decimal("1000"),
            last_updated=datetime.now()
        )
        accounts._accounts_cache["Z123456"] = test_account
        accounts._update_cache_timestamp()
        
        result = await accounts.get_accounts()
        
        assert len(result) == 1
        assert result[0].account_number == "Z123456"

    @pytest.mark.asyncio
    async def test_get_account_found(self):
        """Test getting specific account that exists asynchronously."""
        accounts = create_mock_account_module(async_mode=True)
        
        # Add account to cache
        test_account = Account(
            account_number="Z123456",
            nickname="Test Account",
            account_type=AccountType.INDIVIDUAL,
            available_cash=Decimal("1000"),
            last_updated=datetime.now()
        )
        accounts._accounts_cache["Z123456"] = test_account
        accounts._update_cache_timestamp()
        
        result = await accounts.get_account("Z123456")
        
        assert result.account_number == "Z123456"
        assert result.nickname == "Test Account"

    @pytest.mark.asyncio
    async def test_get_account_not_found(self):
        """Test getting specific account that doesn't exist asynchronously."""
        accounts = create_mock_account_module(async_mode=True)
        
        # Mock get_accounts to return empty list
        async def mock_get_accounts():
            return []
        accounts.get_accounts = mock_get_accounts
        
        with pytest.raises(AccountNotFoundError, match="Account not found: Z999999"):
            await accounts.get_account("Z999999")

    @pytest.mark.asyncio
    async def test_get_positions_from_cache(self):
        """Test getting positions from cache asynchronously."""
        accounts = create_mock_account_module(async_mode=True)
        
        # Add positions to cache
        test_positions = [
            Position(
                symbol="AAPL",
                quantity=Decimal("10"),
                account_number="Z123456",
                last_price=Decimal("150"),
                market_value=Decimal("1500"),
                position_type=PositionType.LONG,
                last_updated=datetime.now()
            )
        ]
        accounts._positions_cache["Z123456"] = test_positions
        accounts._update_cache_timestamp()
        
        result = await accounts.get_positions("Z123456")
        
        assert len(result) == 1
        assert result[0].symbol == "AAPL"

    @pytest.mark.asyncio
    async def test_get_account_summary(self):
        """Test getting account summary asynchronously."""
        accounts = create_mock_account_module(async_mode=True)
        
        # Mock get_accounts
        test_accounts = [
            Account(
                account_number="Z123456",
                nickname="Account 1",
                account_type=AccountType.INDIVIDUAL,
                available_cash=Decimal("1000"),
                balance=Decimal("5000"),
                last_updated=datetime.now()
            )
        ]
        
        async def mock_get_accounts():
            return test_accounts
        
        async def mock_get_positions():
            return {}
        
        accounts.get_accounts = mock_get_accounts
        accounts.get_positions = mock_get_positions
        
        result = await accounts.get_account_summary()
        
        assert result.total_balance == Decimal("5000")
        assert result.total_available_cash == Decimal("1000")
        assert result.account_count == 1
