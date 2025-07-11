"""
Async client for Fidelity API.

Provides a high-level async interface that combines all core modules
into a single, easy-to-use client.
"""

from typing import Optional, List, Dict, Union
from decimal import Decimal

from ..core.browser import AsyncBrowserManager
from ..core.auth import AsyncAuthModule
from ..core.accounts import AsyncAccountModule
from ..core.trading import AsyncTradingModule
from ..models.account import Account, AccountSummary
from ..models.order import Order, OrderRequest, OrderAction, OrderType
from ..models.position import Position
from ..exceptions import AuthenticationError, FidelityAPIError
from ..utils.logging import get_logger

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
    
    def __init__(
        self,
        headless: bool = True,
        profile_path: Optional[str] = None
    ):
        """
        Initialize the async client.
        
        Args:
            headless: Whether to run browser in headless mode
            profile_path: Path to save/load browser session data
        """
        self.browser = AsyncBrowserManager(headless=headless, profile_path=profile_path)
        self.auth = AsyncAuthModule(self.browser)
        self.accounts = AsyncAccountModule(self.browser)
        self.trading = AsyncTradingModule(self.browser)
        
        logger.info("FidelityAsyncClient initialized")
    
    async def __aenter__(self):
        """Async context manager entry."""
        await self.browser.start()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit."""
        await self.close()
    
    async def close(self) -> None:
        """Close the client and cleanup resources."""
        await self.browser.close()
        logger.info("FidelityAsyncClient closed")
    
    # Authentication methods
    
    async def login(
        self,
        username: str,
        password: str,
        totp_secret: Optional[str] = None,
        save_device: bool = True
    ) -> bool:
        """
        Login to Fidelity.
        
        Args:
            username: Fidelity username
            password: Fidelity password
            totp_secret: TOTP secret for 2FA (optional)
            save_device: Whether to save device for future logins
            
        Returns:
            True if login successful
            
        Raises:
            AuthenticationError: If login fails
            TwoFactorAuthError: If 2FA is required but not provided
        """
        return await self.auth.login(username, password, totp_secret, save_device)
    
    async def login_with_sms_code(
        self,
        sms_code: str,
        save_device: bool = True
    ) -> bool:
        """
        Complete login with SMS 2FA code.
        
        Args:
            sms_code: SMS verification code
            save_device: Whether to save device
            
        Returns:
            True if login successful
            
        Raises:
            TwoFactorAuthError: If code is invalid
        """
        return await self.auth.login_with_sms_code(sms_code, save_device)
    
    async def logout(self) -> None:
        """Logout and clear session."""
        await self.auth.logout()
    
    async def check_session(self) -> bool:
        """
        Check if current session is still valid.
        
        Returns:
            True if session is valid
        """
        return await self.auth.check_session()
    
    @property
    def is_authenticated(self) -> bool:
        """Check if currently authenticated."""
        return self.auth.is_authenticated
    
    @property
    def username(self) -> Optional[str]:
        """Get the authenticated username."""
        return self.auth.username
    
    # Account methods
    
    async def get_accounts(self, force_refresh: bool = False) -> List[Account]:
        """
        Get list of all accounts.
        
        Args:
            force_refresh: Force refresh from server instead of using cache
            
        Returns:
            List of Account objects
            
        Raises:
            AuthenticationError: If not authenticated
            AccountError: If unable to retrieve accounts
        """
        self._ensure_authenticated()
        return await self.accounts.get_accounts(force_refresh)
    
    async def get_account(self, account_number: str) -> Account:
        """
        Get a specific account by account number.
        
        Args:
            account_number: Account number to retrieve
            
        Returns:
            Account object
            
        Raises:
            AuthenticationError: If not authenticated
            AccountNotFoundError: If account not found
        """
        self._ensure_authenticated()
        return await self.accounts.get_account(account_number)
    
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
            AuthenticationError: If not authenticated
            AccountError: If unable to retrieve positions
        """
        self._ensure_authenticated()
        return await self.accounts.get_positions(account_number, force_refresh)
    
    async def get_account_summary(self) -> AccountSummary:
        """
        Get summary across all accounts.
        
        Returns:
            AccountSummary object
            
        Raises:
            AuthenticationError: If not authenticated
            AccountError: If unable to retrieve summary
        """
        self._ensure_authenticated()
        return await self.accounts.get_account_summary()
    
    # Trading methods
    
    async def place_order(
        self,
        symbol: str,
        quantity: Union[int, float, Decimal],
        action: Union[str, OrderAction],
        account_number: str,
        order_type: Union[str, OrderType] = OrderType.MARKET,
        limit_price: Optional[Union[float, Decimal]] = None,
        stop_price: Optional[Union[float, Decimal]] = None,
        extended_hours: bool = False,
        dry_run: bool = True
    ) -> Order:
        """
        Place a trading order.
        
        Args:
            symbol: Stock symbol (e.g., "AAPL")
            quantity: Number of shares
            action: "buy" or "sell" (or OrderAction enum)
            account_number: Account to trade in
            order_type: Order type (default: market)
            limit_price: Limit price for limit orders
            stop_price: Stop price for stop orders
            extended_hours: Enable extended hours trading
            dry_run: If True, preview only (default for safety)
            
        Returns:
            Order object with execution details
            
        Raises:
            AuthenticationError: If not authenticated
            InvalidOrderError: If order parameters are invalid
            TradingError: If order placement fails
        """
        self._ensure_authenticated()
        
        # Convert string action to enum
        if isinstance(action, str):
            action = OrderAction(action.lower())
        
        # Convert string order_type to enum
        if isinstance(order_type, str):
            order_type = OrderType(order_type.lower())
        
        # Create order request
        order_request = OrderRequest(
            symbol=symbol,
            quantity=Decimal(str(quantity)),
            action=action,
            order_type=order_type,
            account_number=account_number,
            limit_price=Decimal(str(limit_price)) if limit_price else None,
            stop_price=Decimal(str(stop_price)) if stop_price else None,
            extended_hours=extended_hours,
            dry_run=dry_run
        )
        
        return await self.trading.place_order(order_request)
    
    async def buy(
        self,
        symbol: str,
        quantity: Union[int, float, Decimal],
        account_number: str,
        limit_price: Optional[Union[float, Decimal]] = None,
        extended_hours: bool = False,
        dry_run: bool = True
    ) -> Order:
        """
        Place a buy order (convenience method).
        
        Args:
            symbol: Stock symbol
            quantity: Number of shares to buy
            account_number: Account to trade in
            limit_price: Limit price (if None, uses market order)
            extended_hours: Enable extended hours trading
            dry_run: If True, preview only (default for safety)
            
        Returns:
            Order object
        """
        order_type = OrderType.LIMIT if limit_price else OrderType.MARKET
        return await self.place_order(
            symbol=symbol,
            quantity=quantity,
            action=OrderAction.BUY,
            account_number=account_number,
            order_type=order_type,
            limit_price=limit_price,
            extended_hours=extended_hours,
            dry_run=dry_run
        )
    
    async def sell(
        self,
        symbol: str,
        quantity: Union[int, float, Decimal],
        account_number: str,
        limit_price: Optional[Union[float, Decimal]] = None,
        extended_hours: bool = False,
        dry_run: bool = True
    ) -> Order:
        """
        Place a sell order (convenience method).
        
        Args:
            symbol: Stock symbol
            quantity: Number of shares to sell
            account_number: Account to trade in
            limit_price: Limit price (if None, uses market order)
            extended_hours: Enable extended hours trading
            dry_run: If True, preview only (default for safety)
            
        Returns:
            Order object
        """
        order_type = OrderType.LIMIT if limit_price else OrderType.MARKET
        return await self.place_order(
            symbol=symbol,
            quantity=quantity,
            action=OrderAction.SELL,
            account_number=account_number,
            order_type=order_type,
            limit_price=limit_price,
            extended_hours=extended_hours,
            dry_run=dry_run
        )
    
    # Utility methods
    
    def _ensure_authenticated(self) -> None:
        """Ensure the client is authenticated."""
        if not self.is_authenticated:
            raise AuthenticationError("Not authenticated. Please login first.")
    
    async def get_quote(self, symbol: str) -> Optional[Decimal]:
        """
        Get current quote for a symbol (requires navigating to trading page).
        
        Args:
            symbol: Stock symbol
            
        Returns:
            Current price or None if not available
            
        Note:
            This is a utility method that navigates to the trading page to get a quote.
            It's not the most efficient for just getting quotes, but works with the
            existing browser automation.
        """
        self._ensure_authenticated()
        
        try:
            # Navigate to trading page
            await self.browser.goto("/ftgw/digital/trade-equity/index/orderEntry")
            
            # Enter symbol and get quote
            await self.browser.fill('input[label="Symbol"]', symbol)
            await self.browser.page.keyboard.press("Enter")
            
            # Wait for quote panel
            await self.browser.wait_for_selector("#quote-panel", timeout=5000)
            
            # Get last price
            price_text = await self.browser.get_text("//span[@class='last-price']")
            price_clean = price_text.replace("$", "").replace(",", "").strip()
            return Decimal(price_clean)
            
        except Exception as e:
            logger.warning(f"Could not get quote for {symbol}: {e}")
            return None
