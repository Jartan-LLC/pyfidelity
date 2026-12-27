"""Async client for Fidelity API.

Provides a high-level async interface that combines all core modules
into a single, easy-to-use client.
"""

import asyncio
import contextlib
import dataclasses
import json
import os
import tempfile
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from pyfidelity._core.accounts import AsyncAccountModule
from pyfidelity._core.auth import FINGERPRINT_METADATA_KEY, AsyncAuthModule
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.session import SessionData
from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._settings import (
    DEFAULT_ELEMENT_TIMEOUT_MS,
    DEFAULT_PAGE_LOAD_TIMEOUT_MS,
    ClientSettings,
)
from pyfidelity._utils.logging import get_logger
from pyfidelity.exceptions import SessionStateError, ValidationError
from pyfidelity.models.account import Account
from pyfidelity.models.order import Order, OrderResult
from pyfidelity.models.position import Position

logger = get_logger(__name__)


def _require_positive_whole_number(option: str, value: object) -> None:
    # bool is a subclass of int, so True would pass as 1.
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValidationError(f"{option} must be a positive whole number, not {value!r}")


class FidelityAsyncClient:
    """High-level async client for Fidelity API operations.

    Provides a comprehensive interface that orchestrates all Fidelity operations
    including authentication, account management, trading, and session persistence.
    Combines all core modules into a single, easy-to-use client with context
    manager support and automatic resource cleanup.

    Args:
        headless: Whether to run browser in headless mode for automation.
        timezone_id: IANA time zone the browser reports, such as "America/New_York".
        executable_path: Camoufox executable to launch instead of the one in
            Camoufox's cache folder.
        page_load_timeout_ms: Longest one page load may take, in milliseconds;
            see __init__.
        element_timeout_ms: Longest one wait for something on a page may take, in
            milliseconds; see __init__.
        session_file_path: Optional path to save/load session data for persistence.
            A str is converted to a Path; an empty string means no session file.

    Example:
        Restore the saved session, and log in only when there is none to use::

            async with FidelityAsyncClient(session_file_path="session.json") as client:
                if not await client.load_session():
                    try:
                        await client.login("username", "password")
                    except AppNotificationRequiredError:
                        input("Approve the notification, then press Enter")
                        await client.confirm_2fa()
                    except (SMSCodeRequiredError, TOTPCodeRequiredError):
                        await client.submit_2fa(input("Enter the code: "))
                accounts = await client.get_accounts()

        Without `async with`, close the client yourself::

            client = FidelityAsyncClient(session_file_path="session.json")
            try:
                if not await client.load_session():
                    try:
                        await client.login("username", "password")
                    except AppNotificationRequiredError:
                        input("Approve the notification, then press Enter")
                        await client.confirm_2fa()
                    except (SMSCodeRequiredError, TOTPCodeRequiredError):
                        await client.submit_2fa(input("Enter the code: "))
                accounts = await client.get_accounts()
            finally:
                await client.close()
    """

    def __init__(  # noqa: PLR0913 -- keyword-only, one per option a caller can set
        self,
        *,
        headless: bool = True,
        timezone_id: str | None = None,
        executable_path: str | Path | None = None,
        page_load_timeout_ms: int = DEFAULT_PAGE_LOAD_TIMEOUT_MS,
        element_timeout_ms: int = DEFAULT_ELEMENT_TIMEOUT_MS,
        session_file_path: str | Path | None = None,
    ):
        """Initialize the async client with browser and module configuration.

        Args:
            headless: Whether to run browser in headless mode for automation.
            timezone_id: IANA time zone the browser reports, such as
                "America/New_York". None leaves the host's, which is UTC in
                most containers. The session file does not keep it: pass the
                same zone on every run so the device does not appear to move.
            executable_path: Camoufox executable to launch, for a build kept
                outside Camoufox's cache folder, such as one an application
                bundles. Camoufox reads the build's other files from beside it,
                or on macOS from the app bundle's Contents/Resources. None, or
                a blank string, launches the one `python -m camoufox fetch`
                installed; when none was fetched or the fetched one is
                outdated, starting the browser raises BrowserError rather than
                letting Camoufox download one.
            page_load_timeout_ms: Longest one page load may take, in
                milliseconds: a positive whole number, 60000 by default.
                Reloading the trade ticket keeps its own limit of 30 seconds.
            element_timeout_ms: Longest one wait for something on a page may
                take, in milliseconds: a positive whole number, 10000 by
                default. It also limits a request made from inside the page.
                These keep their own limits: the request for the accounts and
                their balances, the positions download, reading whether a box
                is ticked and one click on the trade ticket's limit price
                (30 seconds each), the 2FA page's first appearance (5 seconds)
                and an order's confirmation (45 seconds).
            session_file_path: Optional path to save/load session data (JSON file).
                A str is converted to a Path; an empty string means no session
                file.

        Neither timeout shortens a wait after an order is submitted: from the
        click that places it, a value below the default counts as the default.

        Raises:
            ValidationError: If a timeout is not a positive whole number.
        """
        _require_positive_whole_number("page_load_timeout_ms", page_load_timeout_ms)
        _require_positive_whole_number("element_timeout_ms", element_timeout_ms)

        # Store session file path for centralized session management
        if isinstance(session_file_path, str):
            # Path("") is the working directory, so "" means no session file.
            session_file_path = Path(session_file_path) if session_file_path else None
        self._session_file_path = session_file_path
        # Set once this client loads or saves the session file; close() then
        # saves it again so cookies Fidelity rotated during the run are kept.
        self._session_file_in_use = False

        # Initialize browser
        self._browser = AsyncBrowserManager(
            ClientSettings(
                headless=headless,
                timezone_id=timezone_id,
                executable_path=executable_path,
                page_load_timeout_ms=page_load_timeout_ms,
                element_timeout_ms=element_timeout_ms,
            )
        )
        self._auth = AsyncAuthModule(self._browser)
        self._accounts = AsyncAccountModule(self._browser)
        self._trading = AsyncTradingModule(self._browser)

    async def __aenter__(self) -> Self:
        """Async context manager entry.

        Returns:
            Self for use in async with statements.
        """
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Async context manager exit with automatic cleanup.

        Args:
            exc_type: Exception type if an exception occurred.
            exc_val: Exception value if an exception occurred.
            exc_tb: Exception traceback if an exception occurred.
        """
        await self.close()

    @classmethod
    async def open(  # noqa: PLR0913 -- takes every option __init__ takes
        cls,
        *,
        headless: bool = True,
        timezone_id: str | None = None,
        executable_path: str | Path | None = None,
        page_load_timeout_ms: int = DEFAULT_PAGE_LOAD_TIMEOUT_MS,
        element_timeout_ms: int = DEFAULT_ELEMENT_TIMEOUT_MS,
        session_file_path: str | Path | None = None,
    ) -> "FidelityAsyncClient":
        """Async factory method to create and initialize the client.

        Alternative to using the context manager for cases where explicit
        lifecycle management is preferred.

        Args:
            headless: Whether to run browser in headless mode.
            timezone_id: IANA time zone the browser reports; see __init__.
            executable_path: Camoufox executable to launch; see __init__.
            page_load_timeout_ms: Longest one page load may take, in
                milliseconds; see __init__.
            element_timeout_ms: Longest one wait for something on a page may
                take, in milliseconds; see __init__.
            session_file_path: Optional path to save/load session data (JSON file).
                A str is converted to a Path; an empty string means no session
                file.

        Returns:
            Initialized FidelityAsyncClient ready for login or session restoration.

        Raises:
            ValidationError: If a timeout is not a positive whole number.
        """
        client = cls(
            headless=headless,
            timezone_id=timezone_id,
            executable_path=executable_path,
            page_load_timeout_ms=page_load_timeout_ms,
            element_timeout_ms=element_timeout_ms,
            session_file_path=session_file_path,
        )
        await client.__aenter__()
        return client

    async def close(self) -> None:
        """Close the browser and forget the login.

        Afterwards the client is logged out, even when closing the browser
        fails: is_authenticated is False and username is None. Fidelity is not
        told, so the session may stay valid on its side. Safe to call multiple
        times, and on a client that never logged in.

        If this client loaded or saved its session file and is still
        authenticated, saves the session first. Fidelity rotates device and
        bot-check cookies during a visit; a real browser keeps the new ones,
        and reusing stale ones makes the next login look less familiar.

        Raises:
            BrowserError: If closing the browser fails.
        """
        if (
            self._session_file_in_use
            and self._browser.context is not None
            and self.is_authenticated
        ):
            try:
                await self.save_session()
            except Exception as e:
                # Saving is best-effort: it must not stop the browser closing
                # or replace an exception the caller is already handling.
                logger.warning("Could not save session on close: %s", type(e).__name__)

        try:
            await self._browser.close()
        finally:
            self._auth.clear_authentication()

    # Authentication methods

    async def login(
        self,
        username: str,
        password: str,
        *,
        save_device: bool = True,
        save_session: bool = True,
    ) -> None:
        """Login to Fidelity with comprehensive 2FA support.

        Performs complete login flow including credential validation and
        automatic 2FA detection. May raise specific 2FA exceptions that
        require additional user interaction via submit_2fa() or confirm_2fa().

        Args:
            username: Fidelity username.
            password: Fidelity password.
            save_device: Whether to save device for future logins to reduce 2FA prompts.
            save_session: Whether to save the session after the login, if the
                client has a session_file_path. A save that fails is logged as a
                warning and doesn't raise, as the login succeeded; to know, call
                save_session().

        Raises:
            InvalidCredentialsError: If the username or password is wrong.
            RateLimitedError: If Fidelity is refusing logins. Don't retry in a loop:
                each attempt can extend the block.
            SessionExpiredError: If the login does not give a valid session.
            AuthenticationError: If the login fails in another way.
            AppNotificationRequiredError: If app notification approval is required for 2FA.
            TOTPCodeRequiredError: If TOTP code input is required for 2FA.
            SMSCodeRequiredError: If SMS code is required for 2FA.
            TwoFactorRequiredError: For other 2FA-related errors.
            ValidationError: If username or password validation fails.
            BrowserError: If browser operations fail.
        """
        if not self._session_file_path:
            logger.warning(
                "No session_file_path: this login presents a new device to "
                "Fidelity, and the device cannot be remembered for later runs"
            )
        browser_state, fingerprint = self._saved_device()
        await self._auth.login(
            username,
            password,
            save_device,
            browser_state=browser_state,
            fingerprint=fingerprint,
        )

        if save_session:
            await self._save_after_login()

    async def confirm_2fa(self, *, save_session: bool = True) -> None:
        """Confirm completion of app notification 2FA.

        Call this method after approving the app notification on your device
        to complete the login process.

        Args:
            save_session: Whether to save the session after the login, if the
                client has a session_file_path. A save that fails is logged as a
                warning and doesn't raise, as the login succeeded; to know, call
                save_session().

        Raises:
            SMSCodeRequiredError: If SMS code is required as fallback after app notification timeout.
            SessionExpiredError: If the login does not give a valid session.
            AuthenticationError: If the confirmation fails in another way.
            BrowserError: If browser operations fail.
        """
        await self._auth.confirm_2fa()
        if save_session:
            await self._save_after_login()

    async def submit_2fa(
        self, code: str, *, save_device: bool = True, save_session: bool = True
    ) -> None:
        """Submit 2FA verification code to complete login.

        Use this method to submit SMS or TOTP codes when required during
        the login process.

        Args:
            code: 2FA verification code (6-digit SMS or TOTP code).
            save_device: Whether to save device for future logins to reduce 2FA prompts.
            save_session: Whether to save the session after the login, if the
                client has a session_file_path. A save that fails is logged as a
                warning and doesn't raise, as the login succeeded; to know, call
                save_session().

        Raises:
            ValidationError: If the code is empty.
            SessionExpiredError: If the login does not give a valid session.
            AuthenticationError: If the submission fails in another way.
            BrowserError: If browser operations fail.
        """
        await self._auth.submit_2fa(code, save_device)
        if save_session:
            await self._save_after_login()

    async def _save_after_login(self) -> None:
        """Save the session if there is a file for it; a failure is only logged.

        Fidelity has accepted the login by now. An error would look like a
        refused login and invite another one, which Fidelity rate-limits.
        """
        if not self._session_file_path:
            return
        try:
            await self.save_session()
        except Exception as e:
            logger.warning("Logged in, but could not save the session: %s", type(e).__name__)

    async def validate_session(self) -> bool:
        """Ask Fidelity whether this client is still logged in.

        Loads a page of Fidelity's site in the client's browser.

        Returns:
            True if the client is logged in. False if it isn't: Fidelity ended
            the session, or the client has no open browser because it never
            logged in or was closed. is_authenticated is then False too, and an
            open browser stays open.

        Raises:
            AuthenticationError: If validation fails.
            BrowserError: If browser operations fail.
        """
        return await self._auth.validate_session()

    @property
    def is_authenticated(self) -> bool:
        """Check if currently authenticated with valid session.

        Returns:
            True if authenticated with valid, non-expired session.
        """
        return self._auth.is_authenticated

    @property
    def username(self) -> str | None:
        """Get the authenticated username.

        Returns:
            Username if authenticated, None otherwise.
        """
        return self._auth.username

    @property
    def session_file_path(self) -> Path | None:
        """The file this client saves its session to and loads it from.

        Returns:
            The path given when the client was created, or None without one.
        """
        return self._session_file_path

    # Session management methods

    def _saved_device(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Get the device a fresh login should present: its cookies and fingerprint.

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
        if not self._session_file_path or not self._session_file_path.exists():
            return None, None

        try:
            with self._session_file_path.open() as f:
                saved = json.load(f)
            state = saved["browser_state"]
            now = datetime.now(UTC).timestamp()
            browser_state = {
                "cookies": [
                    cookie
                    for cookie in state.get("cookies", [])
                    if (cookie.get("expires") or -1) > now
                ],
                "origins": state.get("origins", []),
            }
            metadata: dict[str, Any] = saved.get("metadata") or {}
            fingerprint = metadata.get(FINGERPRINT_METADATA_KEY)
            return browser_state, fingerprint
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            logger.warning(
                "Ignoring unreadable session file %s: %s",
                self._session_file_path.name,
                type(e).__name__,
            )
            return None, None

    async def save_session(self) -> None:
        """Save current session data and browser state to configured file.

        Captures complete session state including authentication data and
        browser cookies for later restoration.

        Raises:
            SessionStateError: If not authenticated, or there is no session_file_path.
            AuthenticationError: If reading the session fails in another way.
            BrowserError: If reading the browser's state fails.
        """
        if not self._session_file_path:
            raise SessionStateError("Cannot save session: session_file_path not configured")

        if not self.is_authenticated:
            raise SessionStateError("Cannot save session: not authenticated")

        # Get current session data from auth module
        session_data = await self._auth.get_current_session_data()

        # Convert SessionData to dict for JSON serialization (dynamic)
        session_dict: dict[str, Any] = {}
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

        await asyncio.to_thread(self._write_session_file, self._session_file_path, session_dict)

        self._session_file_in_use = True

    @staticmethod
    def _write_session_file(path: Path, session_dict: dict[str, Any]) -> None:
        """Write `session_dict` to `path`, creating its directory.

        Writes a temporary file and swaps it in, so a crash mid-write leaves the
        previous session intact instead of a truncated file that breaks
        load_session() on every later run.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(session_dict, f, indent=2)
            Path(tmp_path).replace(path)
        except BaseException:
            # Keep the original error, not a cleanup failure
            with contextlib.suppress(OSError):
                Path(tmp_path).unlink()
            raise

    async def load_session(self) -> bool:
        """Restore the saved session, so that no login is needed.

        A session file that is there but can't be read raises. login() still
        works then, and when it saves the session, it replaces the file.

        Returns:
            True if the saved session is restored and logged in. False if there
            is no saved login to use, so log in: either there is no session file,
            as on a first run, which changes nothing in the client; or Fidelity no
            longer accepts the session, which leaves the client logged out with
            its browser closed.

        Raises:
            SessionStateError: If there is no session_file_path.
            AuthenticationError: If the restore fails.
            BrowserError: If browser is already started or browser operations fail.
        """
        if not self._session_file_path:
            raise SessionStateError(
                "Cannot load session: session_file_path not configured", operation="load_session"
            )

        # Not exists(): it is also False for a path it can't look at, and that error
        # must not pass for a first run.
        try:
            saved = await asyncio.to_thread(self._session_file_path.read_text)
        except FileNotFoundError:
            return False
        session_dict = json.loads(saved)

        # Convert dict back to SessionData (dynamic)
        session_kwargs: dict[str, Any] = {}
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
        restored = await self._auth.restore_from_session(session_data)
        if restored:
            self._session_file_in_use = True
        return restored

    async def clear_session(self) -> None:
        """Clear configured session file from disk.

        Removes saved session file to force fresh login on next use. Does nothing
        when there is no file.

        Raises:
            SessionStateError: If there is no session_file_path.
        """
        if not self._session_file_path:
            raise SessionStateError(
                "Cannot clear session: session_file_path not configured", operation="clear_session"
            )

        self._session_file_path.unlink(missing_ok=True)

    # Account methods

    async def get_accounts(self, *, allow_unreadable_balances: bool = False) -> list[Account]:
        """Get comprehensive list of all accounts with complete position data.

        Retrieves all account information including balances and detailed
        position/holdings data for each account.

        Args:
            allow_unreadable_balances: If True, a balance Fidelity reports as
                something other than an amount does not raise: it is None, and
                the account's balance_errors maps its field name to the
                AccountPageChangedError that would have been raised. It does not cover a
                failed request, or a response in which no account has a
                balance field, which raise either way. A balanceDetail that is
                not an object has no balance field, so the option covers it
                only when another account in the response has one.

        Returns:
            List of Account objects with complete account and position information,
            in no guaranteed order.
            A balance is None when Fidelity reports no amount for it; its field
            is then not in the account's balance_errors.

        Raises:
            SessionStateError: If not authenticated.
            SessionExpiredError: If Fidelity sends the account request or the
                positions download to its login page.
            AccountPageChangedError: If a page, response or file no longer has the
                shape pyfidelity reads: among others, when no account has a
                balance field, or, unless allow_unreadable_balances is True, when
                an account's total value or cash available to withdraw is
                something other than a finite amount.
            AccountError: If account or position data cannot be retrieved in
                another way, as on an HTTP error.
            BrowserError: If browser operations fail; BrowserTimeoutError when one
                times out.
        """
        if not self.is_authenticated:
            raise SessionStateError("Cannot get accounts: not authenticated")
        return await self._accounts.get_accounts(
            allow_unreadable_balances=allow_unreadable_balances
        )

    async def get_simple_accounts(
        self, *, allow_unreadable_balances: bool = False
    ) -> list[Account]:
        """Get list of all accounts with basic information only.

        More efficient alternative to get_accounts() when detailed position
        data is not needed. Provides account numbers, names, and balances.

        Args:
            allow_unreadable_balances: As get_accounts() takes it.

        Returns:
            List of Account objects with basic account information and balances,
            in no guaranteed order. Their positions are None: they were not read.
            A balance is None when Fidelity reports no amount for it; its field
            is then not in the account's balance_errors.

        Raises:
            SessionStateError: If not authenticated.
            SessionExpiredError: If Fidelity sends the account request to its
                login page.
            AccountPageChangedError: If the page or its account response no longer
                has the shape pyfidelity reads: among others, when no account has
                a balance field, or, unless allow_unreadable_balances is True,
                when an account's total value or cash available to withdraw is
                something other than a finite amount.
            AccountError: If account data cannot be retrieved in another way, as
                on an HTTP error.
            BrowserError: If browser operations fail; BrowserTimeoutError when one
                times out.
        """
        if not self.is_authenticated:
            raise SessionStateError("Cannot get simple accounts: not authenticated")
        return await self._accounts.get_simple_accounts(
            allow_unreadable_balances=allow_unreadable_balances
        )

    async def get_account_numbers(self) -> list[str]:
        """Get the number of every account, without reading any balance.

        Returns:
            The number of every account Fidelity lists, in no guaranteed order.

        Raises:
            SessionStateError: If not authenticated.
            SessionExpiredError: If Fidelity sends the account request to its
                login page.
            AccountPageChangedError: If the page or its account response no longer
                has the shape pyfidelity reads.
            AccountError: If the account list cannot be retrieved in another way,
                as on an HTTP error.
            BrowserError: If browser operations fail; BrowserTimeoutError when one
                times out.
        """
        if not self.is_authenticated:
            raise SessionStateError("Cannot get account numbers: not authenticated")
        return await self._accounts.get_account_numbers()

    async def get_positions(self) -> dict[str, list[Position]]:
        """Get positions/holdings for all accounts.

        Retrieves detailed position information including quantities, values,
        gains/losses, and cost basis data for all unmanaged accounts.

        Returns:
            Dictionary mapping account numbers to lists of Position objects
            containing complete position data for each account.

        Raises:
            SessionStateError: If not authenticated.
            SessionExpiredError: If Fidelity sends the browser to its login page
                during the download.
            AccountPageChangedError: If the positions file lacks a column
                pyfidelity reads.
            AccountError: If position data cannot be retrieved, downloaded, or parsed.
            BrowserError: If browser operations fail during download;
                BrowserTimeoutError when one times out.
        """
        if not self.is_authenticated:
            raise SessionStateError("Cannot get positions: not authenticated")
        return await self._accounts.get_positions()

    # Trading methods

    async def place_order(self, order: Order) -> OrderResult:
        """Place a trading order with comprehensive validation and execution.

        Handles complete order placement including validation, account selection,
        symbol lookup, order configuration, preview validation, and execution.
        Supports market and limit orders.

        Works on a copy of `order`, so the caller's object is never modified.

        Args:
            order: The order to place. Its `dry` defaults to True: the order is
                previewed and not placed.

        Returns:
            What was done. Its `outcome` is `OrderOutcome.PREVIEWED` for a dry order
            whose preview passed every check a live one must pass, and
            `OrderOutcome.PLACED` once Fidelity confirms a live one. Its `request` is
            the order as asked, with `created_at` set to now if it was None; the
            `entered_` fields hold what went on the trade ticket.

        Raises:
            SessionStateError: If not authenticated.
            ValidationError: If `order` isn't an `Order`, such as an earlier result, a
                field has a wrong type or an invalid value, a limit order has no limit
                price, or a market order is for a stock under $1.00.
            SessionExpiredError: If Fidelity ended the session before the order was
                submitted; nothing was placed.
            OrderRejectedError: If Fidelity's preview refuses the order or shows a
                foreign settlement fee.
            TicketMismatchError: If the trade ticket doesn't list the account, or
                the preview doesn't match the order or can't be read to check.
            TradingError: If placing the order fails in another way.
            BrowserError: If browser operations fail; BrowserTimeoutError when one
                times out. With `dry=False` the order may have been placed: check
                with Fidelity before any retry.
        """
        if not self.is_authenticated:
            raise SessionStateError("Cannot place order: not authenticated")

        if not isinstance(order, Order):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(f"place_order() takes an Order, not {type(order).__name__}")

        # replace() builds a new Order, which checks the types of one changed since it was built.
        request = dataclasses.replace(order, created_at=order.created_at or datetime.now(UTC))
        return await self._trading.place_order(request)

    async def get_current_price(self, symbol: str) -> Decimal:
        """Get current market price for given stock symbol.

        Asks Fidelity's quote service for the symbol's last price. No account is
        selected or listed.

        Args:
            symbol: Stock ticker symbol to quote.

        Returns:
            Current stock price as Decimal, with at least two decimal places.

        Raises:
            SessionStateError: If not authenticated.
            ValidationError: If the symbol is invalid.
            SessionExpiredError: If Fidelity sends a request to its login page.
            TradingPageChangedError: If the trade ticket holds no CSRF token, or
                the quote lacks a field pyfidelity reads.
            TradingError: If Fidelity returns an error, a quote for another symbol
                or no last price, or answers with an HTTP error.
            BrowserError: If browser operations fail; BrowserTimeoutError when one
                times out.
        """
        if not self.is_authenticated:
            raise SessionStateError("Cannot get current price: not authenticated")

        return await self._trading.get_current_price(symbol)
