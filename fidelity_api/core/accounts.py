"""
Account management module for Fidelity API.

Handles account listing, details, holdings, and balance information.
"""

import asyncio
import csv
import os
import re
from typing import List, Dict, Optional, Union
from decimal import Decimal
from datetime import datetime

from ..config import config
from ..exceptions import (
    AccountError,
    AccountNotFoundError,
    BrowserError,
    ValidationError
)
from ..models.account import Account, AccountType, AccountSummary
from ..models.position import Position, PositionType, PortfolioSummary
from ..utils.logging import get_logger
from ..utils.validators import validate_account_number
from ..utils.retry import retry_with_backoff
from .browser import AsyncBrowserManager, SyncBrowserManager

logger = get_logger(__name__)


class BaseAccountModule:
    """Base account module with common functionality."""
    
    def __init__(self, browser_manager: Union[AsyncBrowserManager, SyncBrowserManager]):
        self.browser = browser_manager
        self._accounts_cache: Dict[str, Account] = {}
        self._positions_cache: Dict[str, List[Position]] = {}
        self._cache_timestamp: Optional[datetime] = None
        self._cache_duration_minutes = 5  # Cache for 5 minutes
    
    def _is_cache_valid(self) -> bool:
        """Check if the cache is still valid."""
        if not self._cache_timestamp:
            return False
        
        cache_age = datetime.now() - self._cache_timestamp
        return cache_age.total_seconds() < (self._cache_duration_minutes * 60)
    
    def _clear_cache(self) -> None:
        """Clear the accounts and positions cache."""
        self._accounts_cache.clear()
        self._positions_cache.clear()
        self._cache_timestamp = None
        logger.debug("Account cache cleared")
    
    def _update_cache_timestamp(self) -> None:
        """Update the cache timestamp."""
        self._cache_timestamp = datetime.now()
    
    def _parse_account_number_and_nickname(self, text: str) -> Optional[tuple]:
        """Parse account number and nickname from dropdown text."""
        # Regex to match account number in parentheses
        account_match = re.search(r'(?<=\()(Z|\d)\d{6,}(?=\))', text)
        # Regex to match nickname before parentheses
        nickname_match = re.search(r'^.+?(?=\()', text)
        
        if account_match and nickname_match:
            return account_match.group(0), nickname_match.group(0).strip()
        return None
    
    def _determine_account_type(self, nickname: str) -> AccountType:
        """Determine account type from nickname."""
        nickname_lower = nickname.lower()
        
        if 'roth' in nickname_lower:
            return AccountType.ROTH_IRA
        elif 'traditional' in nickname_lower or 'ira' in nickname_lower:
            return AccountType.TRADITIONAL_IRA
        elif 'rollover' in nickname_lower:
            return AccountType.ROLLOVER_IRA
        elif 'sep' in nickname_lower:
            return AccountType.SEP_IRA
        elif 'simple' in nickname_lower:
            return AccountType.SIMPLE_IRA
        elif 'joint' in nickname_lower:
            return AccountType.JOINT
        elif 'trust' in nickname_lower:
            return AccountType.TRUST
        elif 'hsa' in nickname_lower:
            return AccountType.HSA
        elif 'individual' in nickname_lower or 'brokerage' in nickname_lower:
            return AccountType.INDIVIDUAL
        else:
            return AccountType.OTHER
    
    def _clean_currency_value(self, value: str) -> Decimal:
        """Clean and convert currency string to Decimal."""
        if not value:
            return Decimal('0')
        
        # Remove currency symbols, commas, and whitespace
        clean_value = value.replace('$', '').replace(',', '').replace(' ', '').strip()
        
        # Handle negative values in parentheses
        if clean_value.startswith('(') and clean_value.endswith(')'):
            clean_value = '-' + clean_value[1:-1]
        
        try:
            return Decimal(clean_value)
        except Exception:
            logger.warning(f"Could not parse currency value: {value}")
            return Decimal('0')


class AsyncAccountModule(BaseAccountModule):
    """Async account management module."""
    
    def __init__(self, browser_manager: AsyncBrowserManager):
        super().__init__(browser_manager)
    
    @retry_with_backoff(max_attempts=3)
    async def get_accounts(self, force_refresh: bool = False) -> List[Account]:
        """
        Get list of all accounts.
        
        Args:
            force_refresh: Force refresh from server instead of using cache
            
        Returns:
            List of Account objects
            
        Raises:
            AccountError: If unable to retrieve accounts
        """
        if not force_refresh and self._is_cache_valid() and self._accounts_cache:
            logger.debug("Returning cached accounts")
            return list(self._accounts_cache.values())
        
        logger.info("Fetching accounts from server")
        
        try:
            # Navigate to transfers page to get account list
            await self.browser.goto(config.TRANSFER_URL)
            await self.browser.wait_for_loading_to_finish()
            
            # Get account dropdown options
            from_selector = config.SELECTORS["from_dropdown"]
            await self.browser.wait_for_selector(from_selector)
            
            # Get all options from the dropdown
            options = await self.browser.page.locator(f"{from_selector} option").all()
            
            accounts = []
            for option in options:
                option_text = await option.inner_text()
                parsed = self._parse_account_number_and_nickname(option_text)
                
                if parsed:
                    account_number, nickname = parsed
                    account_type = self._determine_account_type(nickname)
                    
                    # Get withdrawal balance by selecting this account
                    option_value = await option.get_attribute("value")
                    if option_value:
                        await self.browser.select_option(from_selector, option_value)
                        await asyncio.sleep(0.1)  # Wait for balance to update
                        
                        # Get the available balance
                        try:
                            balance_text = await self.browser.get_text(
                                "tr.pvd-table__row:nth-child(2) > td:nth-child(2)"
                            )
                            available_cash = self._clean_currency_value(balance_text)
                        except Exception:
                            available_cash = None
                    else:
                        available_cash = None
                    
                    account = Account(
                        account_number=account_number,
                        nickname=nickname,
                        account_type=account_type,
                        available_cash=available_cash,
                        last_updated=datetime.now()
                    )
                    
                    accounts.append(account)
                    self._accounts_cache[account_number] = account
            
            self._update_cache_timestamp()
            logger.info(f"Retrieved {len(accounts)} accounts")
            return accounts
            
        except Exception as e:
            logger.error(f"Failed to get accounts: {e}")
            raise AccountError(f"Failed to retrieve accounts: {e}") from e
    
    async def get_account(self, account_number: str) -> Account:
        """
        Get a specific account by account number.
        
        Args:
            account_number: Account number to retrieve
            
        Returns:
            Account object
            
        Raises:
            AccountNotFoundError: If account not found
            ValidationError: If account number is invalid
        """
        try:
            account_number = validate_account_number(account_number)
        except ValidationError as e:
            raise ValidationError(f"Invalid account number: {e}") from e
        
        # Check cache first
        if self._is_cache_valid() and account_number in self._accounts_cache:
            return self._accounts_cache[account_number]
        
        # Get all accounts and find the requested one
        accounts = await self.get_accounts()
        
        for account in accounts:
            if account.account_number == account_number:
                return account
        
        raise AccountNotFoundError(f"Account not found: {account_number}")
    
    @retry_with_backoff(max_attempts=3)
    async def get_positions(
        self, 
        account_number: Optional[str] = None,
        force_refresh: bool = False
    ) -> Union[List[Position], Dict[str, List[Position]]]:
        """
        Get positions/holdings for account(s).
        
        Args:
            account_number: Specific account number (if None, returns all accounts)
            force_refresh: Force refresh from server instead of using cache
            
        Returns:
            List of Position objects for specific account, or dict of account->positions for all
            
        Raises:
            AccountError: If unable to retrieve positions
            AccountNotFoundError: If specific account not found
        """
        if account_number:
            try:
                account_number = validate_account_number(account_number)
            except ValidationError as e:
                raise ValidationError(f"Invalid account number: {e}") from e
        
        # Check cache
        if not force_refresh and self._is_cache_valid() and self._positions_cache:
            if account_number:
                if account_number in self._positions_cache:
                    return self._positions_cache[account_number]
                else:
                    raise AccountNotFoundError(f"Account not found: {account_number}")
            else:
                return self._positions_cache.copy()
        
        logger.info("Fetching positions from server")
        
        try:
            # Navigate to positions page
            await self.browser.goto(config.POSITIONS_URL)
            await self.browser.wait_for_loading_to_finish()
            await asyncio.sleep(1)  # Additional wait for positions to load
            await self.browser.wait_for_loading_to_finish()
            
            # Download positions CSV
            positions_data = await self._download_positions_csv()
            
            # Parse positions from CSV data
            all_positions = self._parse_positions_csv(positions_data)
            
            # Update cache
            self._positions_cache = all_positions
            self._update_cache_timestamp()
            
            logger.info(f"Retrieved positions for {len(all_positions)} accounts")
            
            if account_number:
                if account_number in all_positions:
                    return all_positions[account_number]
                else:
                    raise AccountNotFoundError(f"No positions found for account: {account_number}")
            else:
                return all_positions
                
        except Exception as e:
            logger.error(f"Failed to get positions: {e}")
            raise AccountError(f"Failed to retrieve positions: {e}") from e
    
    async def _download_positions_csv(self) -> str:
        """Download positions CSV and return content."""
        try:
            # Try new UI first
            try:
                await self.browser.click('button[name="Available Actions"]', timeout=8000)
                
                async with self.browser.page.expect_download() as download_info:
                    await self.browser.click('menuitem[name="Download"]')
                download = await download_info.value
                
            except Exception:
                # Fall back to old UI
                async with self.browser.page.expect_download() as download_info:
                    await self.browser.click('button[aria-label="Download Positions"]', timeout=8000)
                download = await download_info.value
            
            # Read the downloaded file
            csv_content = await download.read_text()
            return csv_content
            
        except Exception as e:
            raise AccountError(f"Failed to download positions CSV: {e}") from e
    
    def _parse_positions_csv(self, csv_content: str) -> Dict[str, List[Position]]:
        """Parse positions from CSV content."""
        positions_by_account = {}
        
        try:
            # Parse CSV
            csv_reader = csv.DictReader(csv_content.splitlines())
            
            # Verify required fields
            required_fields = [
                "Account Number", "Account Name", "Symbol", "Description",
                "Quantity", "Last Price", "Current Value"
            ]
            
            if not all(field in csv_reader.fieldnames for field in required_fields):
                raise AccountError("CSV missing required fields")
            
            for row in csv_reader:
                # Skip empty rows
                if not row.get("Account Number"):
                    continue
                
                # Skip disclaimer rows
                if "and" in row["Account Number"]:
                    break
                
                # Skip managed accounts (start with 'Y')
                if row["Account Number"].startswith('Y'):
                    continue
                
                account_number = row["Account Number"].strip().upper()
                symbol = row["Symbol"].strip().upper()
                
                # Parse values
                try:
                    quantity = self._clean_currency_value(row["Quantity"])
                    last_price = self._clean_currency_value(row["Last Price"])
                    market_value = self._clean_currency_value(row["Current Value"])
                except Exception:
                    continue  # Skip rows with invalid data
                
                # Determine position type
                position_type = PositionType.CASH if symbol in ['SPAXX', 'FDRXX', 'FDVXX'] else PositionType.LONG
                
                # Create position
                position = Position(
                    symbol=symbol,
                    quantity=quantity,
                    account_number=account_number,
                    last_price=last_price,
                    market_value=market_value,
                    position_type=position_type,
                    description=row.get("Description", "").strip(),
                    last_updated=datetime.now()
                )
                
                # Add to account's positions
                if account_number not in positions_by_account:
                    positions_by_account[account_number] = []
                
                positions_by_account[account_number].append(position)
            
            return positions_by_account
            
        except Exception as e:
            raise AccountError(f"Failed to parse positions CSV: {e}") from e
    
    async def get_account_summary(self) -> AccountSummary:
        """
        Get summary across all accounts.
        
        Returns:
            AccountSummary object
            
        Raises:
            AccountError: If unable to retrieve summary
        """
        try:
            accounts = await self.get_accounts()
            positions_by_account = await self.get_positions()
            
            total_balance = Decimal('0')
            total_available_cash = Decimal('0')
            account_count = len(accounts)
            
            # Sum up balances
            for account in accounts:
                if account.balance:
                    total_balance += account.balance
                if account.available_cash:
                    total_available_cash += account.available_cash
            
            # Calculate totals from positions if balance not available from accounts
            if total_balance == 0:
                for positions in positions_by_account.values():
                    for position in positions:
                        if position.market_value:
                            total_balance += position.market_value
            
            return AccountSummary(
                total_balance=total_balance,
                total_available_cash=total_available_cash,
                total_day_change=Decimal('0'),  # Would need additional data
                total_day_change_percent=Decimal('0'),
                total_gain_loss=Decimal('0'),  # Would need cost basis data
                total_gain_loss_percent=Decimal('0'),
                account_count=account_count,
                last_updated=datetime.now()
            )
            
        except Exception as e:
            logger.error(f"Failed to get account summary: {e}")
            raise AccountError(f"Failed to retrieve account summary: {e}") from e


class SyncAccountModule(BaseAccountModule):
    """Sync account management module."""
    
    def __init__(self, browser_manager: SyncBrowserManager):
        super().__init__(browser_manager)
    
    def get_accounts(self, force_refresh: bool = False) -> List[Account]:
        """
        Get list of all accounts.
        
        Args:
            force_refresh: Force refresh from server instead of using cache
            
        Returns:
            List of Account objects
            
        Raises:
            AccountError: If unable to retrieve accounts
        """
        if not force_refresh and self._is_cache_valid() and self._accounts_cache:
            logger.debug("Returning cached accounts")
            return list(self._accounts_cache.values())
        
        logger.info("Fetching accounts from server")
        
        try:
            # Navigate to transfers page to get account list
            self.browser.goto(config.TRANSFER_URL)
            self.browser.wait_for_loading_to_finish()
            
            # Get account dropdown options
            from_selector = config.SELECTORS["from_dropdown"]
            self.browser.wait_for_selector(from_selector)
            
            # Get all options from the dropdown
            options = self.browser.page.locator(f"{from_selector} option").all()
            
            accounts = []
            for option in options:
                option_text = option.inner_text()
                parsed = self._parse_account_number_and_nickname(option_text)
                
                if parsed:
                    account_number, nickname = parsed
                    account_type = self._determine_account_type(nickname)
                    
                    # Get withdrawal balance by selecting this account
                    option_value = option.get_attribute("value")
                    if option_value:
                        self.browser.select_option(from_selector, option_value)
                        import time
                        time.sleep(0.1)  # Wait for balance to update
                        
                        # Get the available balance
                        try:
                            balance_text = self.browser.get_text(
                                "tr.pvd-table__row:nth-child(2) > td:nth-child(2)"
                            )
                            available_cash = self._clean_currency_value(balance_text)
                        except Exception:
                            available_cash = None
                    else:
                        available_cash = None
                    
                    account = Account(
                        account_number=account_number,
                        nickname=nickname,
                        account_type=account_type,
                        available_cash=available_cash,
                        last_updated=datetime.now()
                    )
                    
                    accounts.append(account)
                    self._accounts_cache[account_number] = account
            
            self._update_cache_timestamp()
            logger.info(f"Retrieved {len(accounts)} accounts")
            return accounts
            
        except Exception as e:
            logger.error(f"Failed to get accounts: {e}")
            raise AccountError(f"Failed to retrieve accounts: {e}") from e
    
    def get_account(self, account_number: str) -> Account:
        """
        Get a specific account by account number.
        
        Args:
            account_number: Account number to retrieve
            
        Returns:
            Account object
            
        Raises:
            AccountNotFoundError: If account not found
            ValidationError: If account number is invalid
        """
        try:
            account_number = validate_account_number(account_number)
        except ValidationError as e:
            raise ValidationError(f"Invalid account number: {e}") from e
        
        # Check cache first
        if self._is_cache_valid() and account_number in self._accounts_cache:
            return self._accounts_cache[account_number]
        
        # Get all accounts and find the requested one
        accounts = self.get_accounts()
        
        for account in accounts:
            if account.account_number == account_number:
                return account
        
        raise AccountNotFoundError(f"Account not found: {account_number}")
    
    def get_positions(
        self, 
        account_number: Optional[str] = None,
        force_refresh: bool = False
    ) -> Union[List[Position], Dict[str, List[Position]]]:
        """
        Get positions/holdings for account(s).
        
        Args:
            account_number: Specific account number (if None, returns all accounts)
            force_refresh: Force refresh from server instead of using cache
            
        Returns:
            List of Position objects for specific account, or dict of account->positions for all
            
        Raises:
            AccountError: If unable to retrieve positions
            AccountNotFoundError: If specific account not found
        """
        if account_number:
            try:
                account_number = validate_account_number(account_number)
            except ValidationError as e:
                raise ValidationError(f"Invalid account number: {e}") from e
        
        # Check cache
        if not force_refresh and self._is_cache_valid() and self._positions_cache:
            if account_number:
                if account_number in self._positions_cache:
                    return self._positions_cache[account_number]
                else:
                    raise AccountNotFoundError(f"Account not found: {account_number}")
            else:
                return self._positions_cache.copy()
        
        logger.info("Fetching positions from server")
        
        try:
            # Navigate to positions page
            self.browser.goto(config.POSITIONS_URL)
            self.browser.wait_for_loading_to_finish()
            import time
            time.sleep(1)  # Additional wait for positions to load
            self.browser.wait_for_loading_to_finish()
            
            # Download positions CSV
            positions_data = self._download_positions_csv()
            
            # Parse positions from CSV data
            all_positions = self._parse_positions_csv(positions_data)
            
            # Update cache
            self._positions_cache = all_positions
            self._update_cache_timestamp()
            
            logger.info(f"Retrieved positions for {len(all_positions)} accounts")
            
            if account_number:
                if account_number in all_positions:
                    return all_positions[account_number]
                else:
                    raise AccountNotFoundError(f"No positions found for account: {account_number}")
            else:
                return all_positions
                
        except Exception as e:
            logger.error(f"Failed to get positions: {e}")
            raise AccountError(f"Failed to retrieve positions: {e}") from e
    
    def _download_positions_csv(self) -> str:
        """Download positions CSV and return content."""
        try:
            # Try new UI first
            try:
                self.browser.click('button[name="Available Actions"]', timeout=8000)
                
                with self.browser.page.expect_download() as download_info:
                    self.browser.click('menuitem[name="Download"]')
                download = download_info.value
                
            except Exception:
                # Fall back to old UI
                with self.browser.page.expect_download() as download_info:
                    self.browser.click('button[aria-label="Download Positions"]', timeout=8000)
                download = download_info.value
            
            # Read the downloaded file
            csv_content = download.read_text()
            return csv_content
            
        except Exception as e:
            raise AccountError(f"Failed to download positions CSV: {e}") from e
    
    def _parse_positions_csv(self, csv_content: str) -> Dict[str, List[Position]]:
        """Parse positions from CSV content."""
        positions_by_account = {}
        
        try:
            # Parse CSV
            csv_reader = csv.DictReader(csv_content.splitlines())
            
            # Verify required fields
            required_fields = [
                "Account Number", "Account Name", "Symbol", "Description",
                "Quantity", "Last Price", "Current Value"
            ]
            
            if not all(field in csv_reader.fieldnames for field in required_fields):
                raise AccountError("CSV missing required fields")
            
            for row in csv_reader:
                # Skip empty rows
                if not row.get("Account Number"):
                    continue
                
                # Skip disclaimer rows
                if "and" in row["Account Number"]:
                    break
                
                # Skip managed accounts (start with 'Y')
                if row["Account Number"].startswith('Y'):
                    continue
                
                account_number = row["Account Number"].strip().upper()
                symbol = row["Symbol"].strip().upper()
                
                # Parse values
                try:
                    quantity = self._clean_currency_value(row["Quantity"])
                    last_price = self._clean_currency_value(row["Last Price"])
                    market_value = self._clean_currency_value(row["Current Value"])
                except Exception:
                    continue  # Skip rows with invalid data
                
                # Determine position type
                position_type = PositionType.CASH if symbol in ['SPAXX', 'FDRXX', 'FDVXX'] else PositionType.LONG
                
                # Create position
                position = Position(
                    symbol=symbol,
                    quantity=quantity,
                    account_number=account_number,
                    last_price=last_price,
                    market_value=market_value,
                    position_type=position_type,
                    description=row.get("Description", "").strip(),
                    last_updated=datetime.now()
                )
                
                # Add to account's positions
                if account_number not in positions_by_account:
                    positions_by_account[account_number] = []
                
                positions_by_account[account_number].append(position)
            
            return positions_by_account
            
        except Exception as e:
            raise AccountError(f"Failed to parse positions CSV: {e}") from e
    
    def get_account_summary(self) -> AccountSummary:
        """
        Get summary across all accounts.
        
        Returns:
            AccountSummary object
            
        Raises:
            AccountError: If unable to retrieve summary
        """
        try:
            accounts = self.get_accounts()
            positions_by_account = self.get_positions()
            
            total_balance = Decimal('0')
            total_available_cash = Decimal('0')
            account_count = len(accounts)
            
            # Sum up balances
            for account in accounts:
                if account.balance:
                    total_balance += account.balance
                if account.available_cash:
                    total_available_cash += account.available_cash
            
            # Calculate totals from positions if balance not available from accounts
            if total_balance == 0:
                for positions in positions_by_account.values():
                    for position in positions:
                        if position.market_value:
                            total_balance += position.market_value
            
            return AccountSummary(
                total_balance=total_balance,
                total_available_cash=total_available_cash,
                total_day_change=Decimal('0'),  # Would need additional data
                total_day_change_percent=Decimal('0'),
                total_gain_loss=Decimal('0'),  # Would need cost basis data
                total_gain_loss_percent=Decimal('0'),
                account_count=account_count,
                last_updated=datetime.now()
            )
            
        except Exception as e:
            logger.error(f"Failed to get account summary: {e}")
            raise AccountError(f"Failed to retrieve account summary: {e}") from e
