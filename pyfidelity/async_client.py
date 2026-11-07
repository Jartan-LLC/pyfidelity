"""
Async client for Fidelity API.

Provides a high-level async interface that combines all core modules
into a single, easy-to-use client.
"""

import json
import os
import tempfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Literal, Optional, Tuple, Union

from .core.accounts import AsyncAccountModule
from .core.auth import FINGERPRINT_METADATA_KEY, AsyncAuthModule
from .core.browser import AsyncBrowserManager
from .core.trading import AsyncTradingModule
from .exceptions import AuthenticationError
from .models.account import Account
from .models.order import Order, OrderAction, OrderType
from .models.position import Position
from .models.session import SessionData
from .utils.logging import get_logger

logger = get_logger(__name__)


class FidelityAsyncClient:
    """
    High-level async client for Fidelity API operations.

    Provides a comprehensive interface that orchestrates all Fidelity operations
    including authentication, account management, trading, and session persistence.
    Combines all core modules into a single, easy-to-use client with context
    manager support and automatic resource cleanup.

    Args:
        headless: Whether to run browser in headless mode for automation.
        session_file_path: Optional path to save/load session data for persistence.
            A str is converted to a Path; an empty string means no session file.
        timezone_id: IANA time zone the browser reports, such as "America/New_York".
        executable_path: Camoufox executable to launch instead of the one in
            Camoufox's cache folder.

    Attributes:
        browser: AsyncBrowserManager instance for browser operations
        auth: AsyncAuthModule instance for authentication
        accounts: AsyncAccountModule instance for account operations
        trading: AsyncTradingModule instance for trading operations
        session_file_path: Path for session data persistence

    Example:
        # Basic usage with context manager
        async with FidelityAsyncClient(headless=True) as client:
            await client.login("username", "password")
            accounts = await client.get_accounts()

        # With session persistence
        client = FidelityAsyncClient(session_file_path=Path("session.json"))
        await client.load_session()  # Restore previous session
        if not client.is_authenticated:
            await client.login("username", "password", save_session=True)
    """

    def __init__(
        self,
        headless: bool = True,
        session_file_path: Optional[Union[str, Path]] = None,
        timezone_id: Optional[str] = None,
        executable_path: Optional[Union[str, Path]] = None,
    ):
        """
        Initialize the async client with browser and module configuration.

        Args:
            headless: Whether to run browser in headless mode for automation.
            session_file_path: Optional path to save/load session data (JSON file).
                A str is converted to a Path; an empty string means no session
                file.
            timezone_id: IANA time zone the browser reports, such as
                "America/New_York". None leaves the host's, which is UTC in
                most containers. The session file does not keep it: pass the
                same zone on every run so the device does not appear to move.
            executable_path: Camoufox executable to launch, for a build kept
                outside Camoufox's cache folder, such as one an application
                bundles. None, or a blank string, launches the build
                `python -m camoufox fetch` installed (or the one
                CAMOUFOX_EXECUTABLE_PATH names); when there is none, starting
                the browser raises BrowserError rather than downloading one.
        """

        # Store session file path for centralized session management
        if isinstance(session_file_path, str):
            # Path("") is the working directory, so "" means no session file.
            session_file_path = Path(session_file_path) if session_file_path else None
        self.session_file_path = session_file_path
        # Set once this client loads or saves the session file; close() then
        # saves it again so cookies Fidelity rotated during the run are kept.
        self._session_file_in_use = False

        # Initialize browser
        self.browser = AsyncBrowserManager(
            headless=headless,
            timezone_id=timezone_id,
            executable_path=executable_path,
        )
        self.auth = AsyncAuthModule(self.browser)
        self.accounts = AsyncAccountModule(self.browser)
        self.trading = AsyncTradingModule(self.browser)

    async def __aenter__(self):
        """
        Async context manager entry.

        Returns:
            Self for use in async with statements.
        """
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """
        Async context manager exit with automatic cleanup.

        Args:
            exc_type: Exception type if an exception occurred.
            exc_val: Exception value if an exception occurred.
            exc_tb: Exception traceback if an exception occurred.
        """
        await self.close()

    @classmethod
    async def open(
        cls,
        headless: bool = True,
        session_file_path: Optional[Union[str, Path]] = None,
        timezone_id: Optional[str] = None,
        executable_path: Optional[Union[str, Path]] = None,
    ) -> "FidelityAsyncClient":
        """
        Async factory method to create and initialize the client.

        Alternative to using the context manager for cases where explicit
        lifecycle management is preferred.

        Args:
            headless: Whether to run browser in headless mode.
            session_file_path: Optional path to save/load session data (JSON file).
                A str is converted to a Path; an empty string means no session
                file.
            timezone_id: IANA time zone the browser reports; see __init__.
            executable_path: Camoufox executable to launch; see __init__.

        Returns:
            Initialized FidelityAsyncClient ready for login or session restoration.
        """
        client = cls(
            headless=headless,
            session_file_path=session_file_path,
            timezone_id=timezone_id,
            executable_path=executable_path,
        )
        await client.__aenter__()
        return client

    async def close(self) -> None:
        """
        Close the client and cleanup all resources.

        Closes browser instances and cleans up all allocated resources.
        Safe to call multiple times.

        If this client loaded or saved its session file and is still
        authenticated, saves the session first. Fidelity rotates device and
        bot-check cookies during a visit; a real browser keeps the new ones,
        and reusing stale ones makes the next login look less familiar.
        """
        if (
            self._session_file_in_use
            and self.browser.context is not None
            and self.is_authenticated
        ):
            try:
                await self.save_session()
            except Exception as e:
                # Saving is best-effort: it must not stop the browser closing
                # or replace an exception the caller is already handling.
                logger.warning(f"Could not save session on close: {e!r}")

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
        Login to Fidelity with comprehensive 2FA support.

        Performs complete login flow including credential validation and
        automatic 2FA detection. May raise specific 2FA exceptions that
        require additional user interaction via submit_2fa() or confirm_2fa().

        Args:
            username: Fidelity username.
            password: Fidelity password.
            save_device: Whether to save device for future logins to reduce 2FA prompts.
            save_session: Whether to automatically save session after successful login.

        Returns:
            True if login successful and session established.

        Raises:
            AuthenticationError: If username/password is incorrect, rate limited, or authentication fails.
            AppNotificationRequired: If app notification approval is required for 2FA.
            TOTPCodeRequired: If TOTP code input is required for 2FA.
            SMSCodeRequired: If SMS code is required for 2FA.
            TwoFactorRequired: For other 2FA-related errors.
            ValidationError: If username or password validation fails.
            BrowserError: If browser operations fail.
        """
        if not self.session_file_path:
            logger.warning(
                "No session_file_path: this login presents a new device to "
                "Fidelity, and the device cannot be remembered for later runs"
            )
        browser_state, fingerprint = self._saved_device()
        await self.auth.login(
            username,
            password,
            save_device,
            browser_state=browser_state,
            fingerprint=fingerprint,
        )

        # Optionally save session after successful login
        if save_session:
            await self.save_session()

        return True

    async def confirm_2fa(self, save_session: bool = False) -> bool:
        """
        Confirm completion of app notification 2FA.

        Call this method after approving the app notification on your device
        to complete the login process.

        Args:
            save_session: Whether to automatically save session after successful login.

        Returns:
            True if login successful and session established.

        Raises:
            SMSCodeRequired: If SMS code is required as fallback after app notification timeout.
            TwoFactorRequired: If 2FA confirmation fails or times out.
            AuthenticationError: If session validation fails after confirmation.
        """
        await self.auth.confirm_2fa()
        if save_session:
            await self.save_session()
        return True

    async def submit_2fa(
        self, code: str, save_device: bool = True, save_session: bool = True
    ) -> bool:
        """
        Submit 2FA verification code to complete login.

        Use this method to submit SMS or TOTP codes when required during
        the login process.

        Args:
            code: 2FA verification code (6-digit SMS or TOTP code).
            save_device: Whether to save device for future logins to reduce 2FA prompts.
            save_session: Whether to automatically save session after successful login.

        Returns:
            True if login successful and session established.

        Raises:
            TwoFactorRequired: If code is incorrect or 2FA submission fails.
            AuthenticationError: If session validation fails after code submission.
            ValidationError: If code format is invalid.
        """
        await self.auth.submit_2fa(code, save_device)
        if save_session:
            await self.save_session()
        return True

    async def logout(self) -> None:
        """
        Logout and clear authentication state.

        Clears authentication state and closes browser session.
        Does not perform actual logout navigation on Fidelity website.
        """
        await self.auth.logout()

    async def validate_session(self) -> bool:
        """
        Validate current session authentication status.

        Performs comprehensive session validation by checking authentication
        indicators and session cookies.

        Returns:
            True if session is valid and authenticated.

        Raises:
            AuthenticationError: If session is invalid, expired, missing required cookies, or validation fails.
            BrowserError: If browser operations fail.
        """
        return await self.auth.validate_session()

    @property
    def is_authenticated(self) -> bool:
        """
        Check if currently authenticated with valid session.

        Returns:
            True if authenticated with valid, non-expired session.
        """
        return self.auth.is_authenticated

    @property
    def username(self) -> Optional[str]:
        """
        Get the authenticated username.

        Returns:
            Username if authenticated, None otherwise.
        """
        return self.auth.username

    # Session management methods

    def _saved_device(self) -> Tuple[Optional[dict], Optional[dict]]:
        """
        Get the device a fresh login should present: its cookies and fingerprint.

        A real browser keeps its persistent cookies after a session ends, so
        Fidelity recognizes it as a returning device. Logging in from an empty
        cookie jar, or with a new fingerprint, looks like a new device every
        time, and Fidelity rate-limits those logins. Mirrors a browser restart:
        keeps unexpired persistent cookies and local storage from the session
        file, drops session cookies (expires == -1), including the stale login
        itself, and reuses the saved Camoufox fingerprint.

        Returns:
            (Playwright storage state, Camoufox fingerprint); either is None when
            the session file lacks it. Both are None if there is no usable
            session file. An unreadable file is logged and ignored so it never
            blocks a login.
        """
        if not self.session_file_path or not self.session_file_path.exists():
            return None, None

        try:
            with open(self.session_file_path, "r") as f:
                saved = json.load(f)
            state = saved["browser_state"]
            now = datetime.now(timezone.utc).timestamp()
            browser_state = {
                "cookies": [
                    cookie
                    for cookie in state.get("cookies", [])
                    if (cookie.get("expires") or -1) > now
                ],
                "origins": state.get("origins", []),
            }
            fingerprint = (saved.get("metadata") or {}).get(FINGERPRINT_METADATA_KEY)
            return browser_state, fingerprint
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            logger.warning(
                f"Ignoring unreadable session file {self.session_file_path}: {e!r}"
            )
            return None, None

    async def save_session(self) -> bool:
        """
        Save current session data and browser state to configured file.

        Captures complete session state including authentication data and
        browser cookies for later restoration.

        Returns:
            True if session saved successfully.

        Raises:
            AuthenticationError: If not authenticated, session_file_path not configured, or session state is invalid.
        """
        if not self.session_file_path:
            raise AuthenticationError(
                "Cannot save session: session_file_path not configured"
            )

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

        # Write a temporary file and swap it in, so a crash mid-write leaves the
        # previous session intact instead of a truncated file that breaks
        # load_session() on every later run.
        fd, tmp_path = tempfile.mkstemp(
            dir=self.session_file_path.parent,
            prefix=f".{self.session_file_path.name}.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(session_dict, f, indent=2)
            os.replace(tmp_path, self.session_file_path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass  # Keep the original error, not a cleanup failure
            raise

        self._session_file_in_use = True
        return True

    async def load_session(self) -> bool:
        """
        Load and restore session from configured file.

        Loads previously saved session data and restores browser state
        to resume authenticated session without re-login.

        Returns:
            True if session loaded and validated successfully.

        Raises:
            AuthenticationError: If session_file_path not configured, session file not found, restored session is invalid/expired, or validation fails.
            BrowserError: If browser is already started or browser operations fail.
        """
        if not self.session_file_path:
            raise AuthenticationError(
                "Cannot load session: session_file_path not configured",
                operation="load_session",
                context={"session_state_error": True},
            )

        if not self.session_file_path.exists():
            raise AuthenticationError(
                f"Session file not found: {self.session_file_path}",
                operation="load_session",
                context={"session_state_error": True, "file_not_found": True},
            )

        # Load session data from JSON file
        with open(self.session_file_path, "r") as f:
            session_dict = json.load(f)

        # Convert dict back to SessionData (dynamic)
        session_kwargs = {}
        for field_name, field_value in session_dict.items():
            if (
                field_name in ["created_at", "last_validated_at", "expires_at"]
                and field_value is not None
            ):
                # Convert ISO format strings back to datetime objects
                session_kwargs[field_name] = datetime.fromisoformat(field_value)
            else:
                # All other types (str, bool, dict, None, etc.)
                session_kwargs[field_name] = field_value

        session_data = SessionData(**session_kwargs)

        # Delegate restoration to auth module
        restored = await self.auth.restore_from_session(session_data)
        if restored:
            self._session_file_in_use = True
        return restored

    async def clear_session(self) -> bool:
        """
        Clear configured session file from disk.

        Removes saved session file to force fresh login on next use.

        Returns:
            True if session file was cleared successfully.

        Raises:
            AuthenticationError: If session_file_path not configured.
        """
        if not self.session_file_path:
            raise AuthenticationError(
                "Cannot clear session: session_file_path not configured",
                operation="clear_session",
                context={"session_state_error": True},
            )

        self.session_file_path.unlink(missing_ok=True)

        return True

    # Account methods

    async def get_accounts(
        self, *, allow_unreadable_balances: bool = False
    ) -> List[Account]:
        """
        Get comprehensive list of all accounts with complete position data.

        Retrieves all account information including balances, account types,
        and detailed position/holdings data for each account.

        Args:
            allow_unreadable_balances: If True, a balance that stays empty or is
                not a finite amount does not raise: it is None, and the
                account's balance_errors maps its field name to the AccountError
                that would have been raised. Every account is returned.

        Returns:
            List of Account objects with complete account and position information.
            A balance is None when Fidelity shows no amount for it (e.g. "--");
            its field is then not in the account's balance_errors.
            A balance that shows no amount is re-read first, as
            AsyncAccountModule.get_simple_accounts() describes.

        Raises:
            AuthenticationError: If not authenticated.
            AccountError: If account or position data cannot be retrieved or parsed,
                including, unless allow_unreadable_balances is True, when an
                account's total value or available cash stays empty or is not a
                finite amount (context: account_number, field, text).
            BrowserError: If browser operations fail.
        """
        if not self.is_authenticated:
            raise AuthenticationError("Cannot get accounts: not authenticated")
        return await self.accounts.get_accounts(
            allow_unreadable_balances=allow_unreadable_balances
        )

    async def get_simple_accounts(
        self, *, allow_unreadable_balances: bool = False
    ) -> List[Account]:
        """
        Get list of all accounts with basic information only.

        More efficient alternative to get_accounts() when detailed position
        data is not needed. Provides account numbers, names, types, and balances.

        Args:
            allow_unreadable_balances: As get_accounts() takes it.

        Returns:
            List of Account objects with basic account information and balances.
            A balance is None when Fidelity shows no amount for it (e.g. "--");
            its field is then not in the account's balance_errors.
            A balance that shows no amount is re-read first, as
            AsyncAccountModule.get_simple_accounts() describes.

        Raises:
            AuthenticationError: If not authenticated.
            AccountError: If account data cannot be retrieved or parsed,
                including, unless allow_unreadable_balances is True, when an
                account's total value or available cash stays empty or is not a
                finite amount (context: account_number, field, text).
            BrowserError: If browser operations fail.
        """
        if not self.is_authenticated:
            raise AuthenticationError("Cannot get simple accounts: not authenticated")
        return await self.accounts.get_simple_accounts(
            allow_unreadable_balances=allow_unreadable_balances
        )

    async def get_account_numbers(self) -> List[str]:
        """
        Get the number of every account, without reading any balance.

        Returns:
            Account numbers in the order get_simple_accounts() returns accounts.

        Raises:
            AuthenticationError: If not authenticated.
            AccountError: If the account list cannot be retrieved or parsed.
            BrowserError: If browser operations fail.
        """
        if not self.is_authenticated:
            raise AuthenticationError("Cannot get account numbers: not authenticated")
        return await self.accounts.get_account_numbers()

    async def get_positions(self) -> Dict[str, List[Position]]:
        """
        Get positions/holdings for all accounts.

        Retrieves detailed position information including quantities, values,
        gains/losses, and cost basis data for all unmanaged accounts.

        Returns:
            Dictionary mapping account numbers to lists of Position objects
            containing complete position data for each account.

        Raises:
            AuthenticationError: If not authenticated.
            AccountError: If position data cannot be retrieved, downloaded, or parsed.
            BrowserError: If browser operations fail during download.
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
        push_penny: bool = True,
    ) -> Order:
        """
        Place a trading order with comprehensive validation and execution.

        Handles complete order placement including validation, account selection,
        symbol lookup, order configuration, preview validation, and execution.
        Supports market and limit orders, extended hours trading, and penny stock handling.

        Args:
            account_number: Account number to place order in.
            symbol: Stock ticker symbol to trade.
            quantity: Number of shares to trade.
            action: Order action - "buy"/"sell" or OrderAction enum.
            order_type: Order type - "market"/"limit" or OrderType enum.
            limit_price: Limit price for limit orders (required for limit orders).
            dry: Whether to simulate order without actual execution (default True).
            extended_hours: Whether to enable extended hours trading.
            push_penny: Whether to automatically convert market orders to limit for penny stocks.

        Returns:
            Order object updated with execution details and timestamps.

        Raises:
            AuthenticationError: If not authenticated.
            TradingError: If trading operation fails (invalid order, insufficient funds, restricted account, execution failure, etc).
            ValidationError: If order parameters are invalid.
            BrowserError: If browser operations fail.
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
            created_at=datetime.now(timezone.utc),
        )

        return await self.trading.place_order(order)

    async def get_current_price(
        self, symbol: str, account_number: Optional[str] = None
    ) -> Decimal:
        """
        Get current market price for given stock symbol.

        Retrieves real-time stock price quote from Fidelity trading interface.
        Uses first available account if account_number not specified.

        Args:
            symbol: Stock ticker symbol to quote.
            account_number: Account number to use for quote lookup. Uses first account if None.

        Returns:
            Current stock price as Decimal.

        Raises:
            AuthenticationError: If not authenticated.
            TradingError: If unable to get quote for symbol.
            ValidationError: If symbol or account number is invalid.
            AccountError: If account_number is not specified and no account can
                be listed. No balance is read, so an unreadable one does not
                raise.
            BrowserError: If browser operations fail.
        """
        if not self.is_authenticated:
            raise AuthenticationError("Cannot get current price: not authenticated")

        # Get account number
        if not account_number:
            account_number = (await self.accounts.get_account_numbers())[0]

        return await self.trading.get_current_price(symbol, account_number)
