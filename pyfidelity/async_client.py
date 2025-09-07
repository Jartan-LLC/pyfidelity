"""
Async client for Fidelity API.

Provides a high-level async interface that combines all core modules
into a single, easy-to-use client.
"""

import json
import warnings
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Literal, Optional, Union

from .core.accounts import AsyncAccountModule
from .core.auth import AsyncAuthModule
from .core.browser import AsyncBrowserManager
from .core.trading import AsyncTradingModule
from .exceptions import AuthenticationError, SessionStateError
from .models.account import Account
from .models.order import Order, OrderAction, OrderType
from .models.position import Position
from .models.session import SessionData
from .utils.logging import get_logger

logger = get_logger(__name__)


class FidelityAsyncClient:
    """
    Async client for Fidelity API.

    Provides a high-level interface for all Fidelity operations including
    authentication, account management, and trading.

    Example:
        async with FidelityAsyncClient() as client:
            await client.login(username, password, totp_secret)
            accounts = await client.get_accounts()
            order = await client.place_order("AAPL", 10, "buy", accounts[0].account_number)
    """

    def __init__(self, headless: bool = True, session_file_path: Optional[Path] = None):
        """
        Initialize the async client.

        Args:
            headless: Whether to run browser in headless mode
            profile_path: DEPRECATED - Use session_file_path instead
            session_file_path: Path to save/load session data (JSON file)
        """
        
        # Store session file path for centralized session management
        if isinstance(session_file_path, str):
            # Convert to Path object
            session_file_path = Path(self.session_file_path)
        self.session_file_path = session_file_path
        
        # Initialize browser
        self.browser = AsyncBrowserManager(headless=headless)
        self.auth = AsyncAuthModule(self.browser)
        self.accounts = AsyncAccountModule(self.browser)
        self.trading = AsyncTradingModule(self.browser)

    async def __aenter__(self):
        """Async context manager entry."""
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit."""
        await self.close()

    @classmethod
    async def open(cls, headless: bool = True, session_file_path: Optional[Path] = None) -> "FidelityAsyncClient":
        """
        Async factory method to create and initialize the client.

        Args:
            headless: Whether to run browser in headless mode
            session_file_path: Path to save/load session data (JSON file)

        Returns:
            FidelityAsyncClient: Initialized and ready for login or session restoration
        """
        client = cls(headless=headless, session_file_path=session_file_path)
        await client.__aenter__()
        return client

    async def close(self) -> None:
        """Close the client and cleanup resources."""
        await self.browser.close()

    # Authentication methods

    async def login(
        self,
        username: str,
        password: str,
        save_device: bool = True,
        save_session: bool = False,
    ) -> bool:
        """
        Login to Fidelity.

        Args:
            username: Fidelity username
            password: Fidelity password
            save_device: Whether to save device for future logins
            save_session: Whether to save session after successful login

        Returns:
            True: If login successful
        """
        await self.auth.login(username, password, save_device)
        
        # Optionally save session after successful login
        if save_session:
            await self.save_session()
        
        return True

    async def confirm_2fa(self, save_session: bool = False) -> bool:
        """
        Confirm that 2FA has been completed.

        Args:
            save_session: Whether to save session after successful login

        Returns:
            True: If login successful

        Raises:
            TwoFactorAuthError: If 2FA is still pending
        """
        await self.auth.confirm_2fa()
        if save_session:
            await self.save_session()
        return True
    
    async def submit_2fa(self, code: str, save_device: bool = True, save_session: bool = True) -> bool:
        """
        Submit 2FA code to complete login.

        Returns:
            True: If login successful

        Args:
            code: 2FA verification code (SMS or TOTP)
            save_device: Whether to save device for future logins
            save_session: Whether to save session after successful login
        """
        await self.auth.submit_2fa(code, save_device)
        if save_session:
            await self.save_session()
        return True

    async def logout(self) -> None:
        """Logout and clear session."""
        await self.auth.logout()

    async def validate_session(self) -> bool:
        """
        Check if current session is still valid.

        Returns:
            True: If session is valid
        """
        return await self.auth.validate_session()

    @property
    def is_authenticated(self) -> bool:
        """Check if currently authenticated."""
        return self.auth.is_authenticated

    @property
    def username(self) -> Optional[str]:
        """Get the authenticated username."""
        return self.auth.username

    # Session management methods

    async def save_session(self) -> bool:
        """
        Save current session data and browser state to configured session file.
        
        Returns:
            True if session saved successfully
            
        Raises:
            AuthenticationError: If not authenticated or session_file_path not configured
            SessionValidationError: If session data cannot be saved
        """
        if not self.session_file_path:
            raise AuthenticationError("Cannot save session: session_file_path not configured")
        
        if not self.is_authenticated:
            raise AuthenticationError("Cannot save session: not authenticated")
        
        # Get current session data from auth module
        session_data = await self.auth.get_current_session_data()
        
        # Convert SessionData to dict for JSON serialization (dynamic)
        session_dict = {}
        for field_name, field_value in session_data.__dict__.items():
            if isinstance(field_value, datetime):
                # Convert datetime objects to ISO format strings
                session_dict[field_name] = field_value.isoformat()
            elif field_value is None:
                # Handle None values explicitly
                session_dict[field_name] = None
            else:
                # All other types (str, bool, dict, etc.)
                session_dict[field_name] = field_value
        
        # Ensure directory exists
        self.session_file_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Save to JSON file
        with open(self.session_file_path, 'w') as f:
            json.dump(session_dict, f, indent=2)
        
        return True

    async def load_session(self) -> bool:
        """
        Load session from configured file and delegate restoration to auth module.
        
        Returns:
            True if session loaded and validated successfully
            
        Raises:
            SessionStateError: If session file not found or invalid
        """
        if not self.session_file_path:
            raise SessionStateError("Cannot load session: session_file_path not configured")
        
        if not self.session_file_path.exists():
            raise SessionStateError(f"Session file not found: {self.session_file_path}")
        
        # Load session data from JSON file
        with open(self.session_file_path, 'r') as f:
            session_dict = json.load(f)
        
        # Convert dict back to SessionData (dynamic)
        session_kwargs = {}
        for field_name, field_value in session_dict.items():
            if field_name in ["created_at", "last_validated_at", "expires_at"] and field_value is not None:
                # Convert ISO format strings back to datetime objects
                session_kwargs[field_name] = datetime.fromisoformat(field_value)
            else:
                # All other types (str, bool, dict, None, etc.)
                session_kwargs[field_name] = field_value
        
        session_data = SessionData(**session_kwargs)
        
        # Delegate restoration to auth module
        return await self.auth.restore_from_session(session_data)

    async def validate_session(self) -> bool:
        """
        Validates session authentication.
        
        Returns:
            True if session is valid
        """
        return await self.auth.validate_session()

    async def clear_session(self) -> bool:
        """
        Clear configured session file from disk.
        
        Returns:
            True if session file was cleared successfully
            
        Raises:
            SessionStateError: If session_file_path not configured
        """
        if not self.session_file_path:
            raise SessionStateError("Cannot clear session: session_file_path not configured")
        
        self.session_file_path.unlink(missing_ok=True)
        
        return True

    # Account methods

    async def get_accounts(self) -> List[Account]:
        """
        Get list of all accounts with holdings.

        Returns:
            List of Account objects

        Raises:
            AuthenticationError: If not authenticated
            AccountError: If unable to retrieve accounts
        """
        if not self.is_authenticated:
            raise AuthenticationError("Cannot get accounts: not authenticated")
        return await self.accounts.get_accounts()

    async def get_simple_accounts(self) -> List[Account]:
        """
        Get list of all accounts without holdings.

        Return:
            List of Account objects
        """
        if not self.is_authenticated:
            raise AuthenticationError("Cannot get simple accounts: not authenticated")
        return await self.accounts.get_simple_accounts()

    async def get_positions(self) -> Union[List[Position], Dict[str, List[Position]]]:
        """
        Get positions/holdings for account(s).

        Args:
            account_number: Specific account number (if None, returns all accounts)
            force_refresh: Force refresh from server instead of using cache

        Returns:
            List of Position objects for specific account, or dict of account->positions for all

        Raises:
            AuthenticationError: If not authenticated
            AccountError: If unable to retrieve positions
        """
        if not self.is_authenticated:
            raise AuthenticationError("Cannot get positions: not authenticated")
        return await self.accounts.get_positions()

    # Trading methods

    async def place_order(
        self,
        account_number: str,
        symbol: str,
        quantity: Decimal,
        action: Union[OrderAction, Literal["buy", "sell"]],
        order_type: Union[OrderType, Literal["market", "limit"]],
        limit_price: Decimal = None,
        dry: bool = True,
        extended_hours: bool = False,
        push_penny: bool = True
    ) -> Order:
        """
        Place a trading order.

        Args:
            ...

        Returns:
            Order object with execution details
        """
        if not self.is_authenticated:
            raise AuthenticationError("Cannot place order: not authenticated")

        # Convert string action to enum
        if isinstance(action, str):
            action = OrderAction(action.lower())

        # Convert string order_type to enum
        if isinstance(order_type, str):
            order_type = OrderType(order_type.lower())

        # Create Order object
        order = Order(
            account_number=account_number,
            symbol=symbol,
            quantity=quantity,
            action=action,
            order_type=order_type,
            dry=dry,
            extended_hours=extended_hours,
            push_penny=push_penny,
            limit_price=limit_price,
            created_at=datetime.now(timezone.utc)
            )

        return await self.trading.place_order(order)

    async def get_current_price(self, symbol: str, account_number: Optional[str] = None) -> Decimal:
        """
        Get current stock price for given symbol.

        Args:
            symbol: Stock ticker symbol
            account_number: The account to search with. Will grab and use first account by default.

        Returns:
            Current stock price as Decimal

        Raises:
            AuthenticationError: If not authenticated
            TradingError: If unable to get quote for symbol
            ValidationError: If symbol is invalid
        """
        if not self.is_authenticated:
            raise AuthenticationError("Cannot get current price: not authenticated")
        
        # Get account number
        if not account_number:
            accounts = await self.get_simple_accounts()
            account_number = accounts[0].account_number

        return await self.trading.get_current_price(symbol, account_number)
