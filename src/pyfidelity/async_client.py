"""Async client for Fidelity API.

Provides a high-level async interface that combines all core modules
into a single, easy-to-use client.
"""

import dataclasses
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from pyfidelity._core.accounts import AsyncAccountModule
from pyfidelity._core.auth import AsyncAuthModule
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.session import SessionFile, lasting_device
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
            A leading "~" or "~user" is expanded to that home folder; an empty
            string means no session file.
            The file is a live login: whoever has it can use the account, trading
            included, until Fidelity ends the session. Store it like a password, and
            keep it out of version control, CI caches and shared folders.
            clear_session() deletes it from disk but doesn't end the session at
            Fidelity.

    Example:
        Restore the saved session, and log in only when there is none to use::

            async def finish_by_sms(client):
                if await client.request_sms_code():
                    await client.submit_2fa(input("SMS code: "))
                else:  # approved after all: no text was sent
                    await client.confirm_2fa()

            async with FidelityAsyncClient(session_file_path="session.json") as client:
                if not await client.load_session():
                    try:
                        await client.login("username", "password")
                    except AppNotificationRequiredError:
                        try:
                            await client.confirm_2fa()
                        except TwoFactorRequiredError:  # not approved: ask for a text instead
                            await finish_by_sms(client)
                    except SMSCodeRequiredError:
                        await finish_by_sms(client)
                    except TOTPCodeRequiredError:
                        await client.submit_2fa(input("Authenticator code: "))
                accounts = await client.get_accounts()

        Without `async with`, close the client yourself::

            async def finish_by_sms(client):
                if await client.request_sms_code():
                    await client.submit_2fa(input("SMS code: "))
                else:  # approved after all: no text was sent
                    await client.confirm_2fa()

            client = FidelityAsyncClient(session_file_path="session.json")
            try:
                if not await client.load_session():
                    try:
                        await client.login("username", "password")
                    except AppNotificationRequiredError:
                        try:
                            await client.confirm_2fa()
                        except TwoFactorRequiredError:  # not approved: ask for a text instead
                            await finish_by_sms(client)
                    except SMSCodeRequiredError:
                        await finish_by_sms(client)
                    except TOTPCodeRequiredError:
                        await client.submit_2fa(input("Authenticator code: "))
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
                A leading "~" or "~user" is expanded to that home folder; any
                other path is used as given. An empty string means no session
                file.
                The file is a live login: whoever has it can use the account, trading
                included, until Fidelity ends the session. Store it like a password, and
                keep it out of version control, CI caches and shared folders.
                clear_session() deletes it from disk but doesn't end the session at
                Fidelity.

        Neither timeout shortens a wait after an order is submitted: from the
        click that places it, a value below the default counts as the default.

        Raises:
            ValidationError: If a timeout is not a positive whole number.
        """
        _require_positive_whole_number("page_load_timeout_ms", page_load_timeout_ms)
        _require_positive_whole_number("element_timeout_ms", element_timeout_ms)

        # Path("") is the working directory, so "" means no session file.
        self._session_file = SessionFile(session_file_path) if session_file_path else None
        # Whether the current session is to be kept in the file. close() then saves
        # it again, so cookies Fidelity rotated during the run are kept.
        self._keep_session = False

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

    async def close(self) -> None:
        """Close the browser and forget the login.

        Afterwards the client is logged out, even when closing the browser
        fails: is_authenticated is False and username is None. Fidelity is not
        told, so the session may stay valid on its side. Safe to call multiple
        times, and on a client that never logged in.

        Saves the session first if the client is logged in and the session is
        kept in the session file: load_session() restored it, save_session()
        saved it, or the login was to save it. A login's save that failed is
        thus tried once more. After clear_session(), or a login with
        save_session=False, nothing is written until the session is saved again.
        A save that fails here is logged as a warning.

        Fidelity rotates device and bot-check cookies during a visit; a real
        browser keeps the new ones, and reusing stale ones makes the next login
        look less familiar.

        Raises:
            BrowserError: If closing the browser fails.
        """
        await self._save_before_closing()
        try:
            await self._browser.close()
        finally:
            self._auth.clear_authentication()

    async def _save_before_closing(self) -> None:
        """Save the session before its browser closes, if it is kept in the file."""
        if self._keep_session and self._browser.context is not None and self.is_authenticated:
            try:
                await self.save_session()
            except Exception as e:
                # Saving is best-effort: it must not stop the browser closing
                # or replace an exception the caller is already handling.
                logger.warning("Could not save session on close: %s", type(e).__name__)

    # Authentication methods

    async def login(
        self,
        username: str,
        password: str,
        *,
        save_device: bool = True,
        save_session: bool = True,
    ) -> None:
        """Log in to Fidelity.

        If Fidelity wants a second factor, raises the TwoFactorRequiredError subclass
        that says which, and keeps the browser open on that page for confirm_2fa(),
        request_sms_code() or submit_2fa(). Offered an app notification, login() sends it.
        It never asks for a code by SMS: request_sms_code() does.

        A page pyfidelity doesn't know is reported only after it has lasted
        page_load_timeout_ms, as it may still be loading until then.

        Works on a client in any state, such as after an expired session or a failed
        2FA. An open browser is replaced by a new one that Fidelity sees as the same
        device, and an earlier login ends. If the client is logged in and its session
        is kept in the session file, the session is saved first, as close() does; a
        save that fails is logged as a warning. When the login fails with anything but
        a 2FA request, the client is logged out and has no browser. A refused username
        or password (ValidationError) changes nothing.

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
            AppNotificationRequiredError: If Fidelity sent a notification to its app.
                Call confirm_2fa(), which waits for you to approve it.
            AppNotificationFailedError: If the notification ended without an approval.
                It can't be approved any more: call request_sms_code(), or log in again.
            SMSCodeRequiredError: If a code by SMS is the way in. Call request_sms_code(),
                then pass the code to submit_2fa().
            TOTPCodeRequiredError: If Fidelity wants an authenticator app's code. Pass it
                to submit_2fa().
            LoginPageChangedError: If Fidelity shows a page pyfidelity doesn't know, such
                as a locked account. Don't retry: log in with a normal browser to see
                what the page wants.
            SessionExpiredError: If the login does not give a valid session.
            AuthenticationError: If the login fails in another way.
            ValidationError: If the username or password is empty.
            BrowserTimeoutError: If a page or an element takes too long, or the page still
                offers to send the notification after the click. The notification may
                then have been sent.
            BrowserError: If browser operations fail in another way.
        """
        username, password = await self._auth.check_credentials(username, password)
        await self._save_before_closing()
        browser_state, fingerprint = await self._login_device()
        await self._auth.login(
            username,
            password,
            save_device,
            browser_state=browser_state,
            fingerprint=fingerprint,
        )

        await self._keep_after_login(save_session)

    async def confirm_2fa(self, *, timeout_ms: int = 120_000, save_session: bool = True) -> None:
        """Wait until the app notification is approved, and finish the login.

        Call it right after login() raised AppNotificationRequiredError, and approve the
        notification on your device meanwhile. It clicks nothing and never asks for an SMS.
        On a client that is already logged in it only saves the session.

        After a TwoFactorRequiredError or a BrowserError the browser stays open, so you can
        call it again, or request_sms_code(). Any other failure closes the browser: log in
        again.

        Args:
            timeout_ms: How long to wait while Fidelity shows the notification as pending,
                in milliseconds. Zero or less looks once. Fidelity ends a notification
                after about 4.5 minutes. Calling again waits again, for the same one.
            save_session: Whether to save the session after the login, if the
                client has a session_file_path. A save that fails is logged as a
                warning and doesn't raise, as the login succeeded; to know, call
                save_session().

        Raises:
            AppNotificationRequiredError: If the notification is still pending. Call again
                to go on waiting, or call request_sms_code().
            AppNotificationFailedError: If the notification ended without an approval. Call
                request_sms_code(), or log in again.
            SMSCodeRequiredError: If a code by SMS is the way in. Call request_sms_code().
            TOTPCodeRequiredError: If Fidelity wants an authenticator app's code. Pass it
                to submit_2fa().
            InvalidCredentialsError: If Fidelity's page says that the username or password
                is wrong.
            RateLimitedError: If Fidelity is refusing logins. Don't retry in a loop.
            LoginPageChangedError: If Fidelity shows a page pyfidelity doesn't know. Log in
                with a normal browser to see what it wants.
            SessionExpiredError: If the login does not give a valid session. Log in again.
            AuthenticationError: If the confirmation fails in another way.
            BrowserTimeoutError: If a page takes too long. Call again.
            BrowserError: If browser operations fail in another way.
        """
        await self._auth.confirm_2fa(timeout_ms=timeout_ms)
        await self._keep_after_login(save_session)

    async def request_sms_code(self) -> bool:
        """Ask Fidelity to text a code, instead of the app notification or another way.

        Call it after any TwoFactorRequiredError, when you want a code by SMS. Once Fidelity
        takes the code, calling it again sends no second text.

        After a TwoFactorRequiredError or a BrowserError the browser stays open, so you can
        call it again or answer another way. Any other failure closes the browser: log in
        again.

        Returns:
            True if Fidelity waits for the code: pass it to submit_2fa(). False if the login
            has gone through, as when the notification was approved meanwhile: no text was
            sent, and confirm_2fa() finishes the login. Also False on a client that is
            already logged in.

        Raises:
            AppNotificationRequiredError: If Fidelity offers no other way than the
                notification, which is still pending. Call confirm_2fa().
            AppNotificationFailedError: If Fidelity went back to a notification after the
                text was asked for. Call again, or log in again.
            TOTPCodeRequiredError: If Fidelity offers no other way than an authenticator
                app's code. Pass it to submit_2fa().
            InvalidCredentialsError: If Fidelity's page says that the username or password
                is wrong.
            RateLimitedError: If Fidelity is refusing logins. Don't retry in a loop.
            LoginPageChangedError: If Fidelity shows a page pyfidelity doesn't know. Log in
                with a normal browser to see what it wants.
            AuthenticationError: If Fidelity offers no text message, as when the account has
                no phone number for it, or if the request fails in another way.
            BrowserTimeoutError: If a page or an element takes too long. A text may have
                been sent, and calling again may send another.
            BrowserError: If browser operations fail in another way.
        """
        return await self._auth.request_sms_code()

    async def submit_2fa(
        self, code: str, *, save_device: bool = True, save_session: bool = True
    ) -> None:
        """Enter a 2FA code, wait for Fidelity's answer and finish the login.

        If the login has already gone through, as when Fidelity took the last code after a
        timeout, it finishes the login without typing. On a client that is already logged in
        it only saves the session.

        After a TwoFactorRequiredError or a BrowserError the browser stays open, so you can
        call it again. Any other failure but a ValidationError closes the browser: log in
        again.

        Args:
            code: The code from the SMS or the authenticator app.
            save_device: Whether to save device for future logins to reduce 2FA prompts.
            save_session: Whether to save the session after the login, if the
                client has a session_file_path. A save that fails is logged as a
                warning and doesn't raise, as the login succeeded; to know, call
                save_session().

        Raises:
            ValidationError: If the code is empty. Nothing has changed.
            TwoFactorCodeRejectedError: If Fidelity rejected the code. Call again with
                another one; the page is still there.
            SMSCodeRequiredError: If no text has been asked for yet. Call
                request_sms_code() first.
            TOTPCodeRequiredError: If Fidelity wants an authenticator app's code after this
                one. Call again with it.
            AppNotificationRequiredError: If Fidelity waits for its app notification
                instead. Call confirm_2fa() or request_sms_code().
            AppNotificationFailedError: If the page is that of a notification that ended.
                Call request_sms_code(), or log in again.
            InvalidCredentialsError: If Fidelity's page says that the username or password
                is wrong.
            RateLimitedError: If Fidelity is refusing logins. Don't retry in a loop.
            LoginPageChangedError: If Fidelity shows a page pyfidelity doesn't know. Log in
                with a normal browser to see what it wants.
            SessionExpiredError: If the login does not give a valid session. Log in again.
            AuthenticationError: If the submission fails in another way.
            BrowserTimeoutError: If a page or an element takes too long. The code may have
                been accepted: call confirm_2fa(), or submit_2fa() again, to find out.
            BrowserError: If browser operations fail in another way.
        """
        await self._auth.submit_2fa(code, save_device)
        await self._keep_after_login(save_session)

    async def _keep_after_login(self, save_session: bool) -> None:
        """Settle whether the new session is kept in the file, and if so save it.

        A failed save is only logged. Fidelity has accepted the login by now: an
        error would look like a refused login and invite another one, which
        Fidelity rate-limits. The session stays kept, so close() tries again.
        """
        self._keep_session = save_session and self._session_file is not None
        if not self._keep_session:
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
        """Whether Fidelity accepted this client's session when it was last checked.

        A login, load_session() and validate_session() check it. Fidelity can end
        the session later without this changing; ask with validate_session().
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

        The file is a live login: whoever has it can use the account, trading included,
        until Fidelity ends the session. Store it like a password, and keep it out of
        version control, CI caches and shared folders. clear_session() deletes it from
        disk but doesn't end the session at Fidelity.

        Returns:
            The path given when the client was created, or None without one. A
            leading "~" or "~user" is expanded, unless that home folder can't be
            found; load_session(), save_session() and clear_session() then raise.
        """
        return self._session_file.path if self._session_file else None

    # Session management methods

    async def _login_device(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Get the device a login should present: its cookies and fingerprint.

        It is the open browser's, which Fidelity saw last, or else the saved one, never
        a mix of the two.

        Returns:
            (Playwright storage state, Camoufox fingerprint), as _saved_device().
        """
        open_device = await self._auth.read_open_device()
        if open_device is None:
            return await self._saved_device()
        browser_state, fingerprint = open_device
        return lasting_device(browser_state), fingerprint

    async def _saved_device(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Get the device in the session file: its cookies and fingerprint.

        Returns:
            (Playwright storage state, Camoufox fingerprint); either is None when
            the session file lacks it. Both are None if there is no usable
            session file. An unusable file is logged and ignored so it never
            blocks a login.
        """
        if self._session_file is None:
            logger.warning(
                "No session_file_path: this login presents a new device to "
                "Fidelity, and the device cannot be remembered for later runs"
            )
            return None, None
        try:
            saved = await self._session_file.read()
        except SessionStateError as e:
            logger.warning(
                "Ignoring unreadable session file %s: %s",
                self._session_file.path.name,
                type(e.__cause__).__name__,
            )
            return None, None
        if saved is None:
            return None, None
        return lasting_device(saved.browser_state), saved.fingerprint

    async def save_session(self) -> None:
        """Save the current session to the session file, for load_session() to restore.

        Creates the file's folder if needed. Only the file's owner can read or
        write the file. If the save fails or the process crashes, the previous
        file stays as it was.

        Raises:
            SessionStateError: If not authenticated, there is no session_file_path,
                or the file can't be written.
            AuthenticationError: If reading the session fails in another way.
            BrowserError: If reading the browser's state fails.
        """
        if self._session_file is None:
            raise SessionStateError("Cannot save session: session_file_path not configured")

        if not self.is_authenticated:
            raise SessionStateError("Cannot save session: not authenticated")

        await self._session_file.write(await self._auth.get_current_session_data())
        self._keep_session = True

    async def load_session(self) -> bool:
        """Restore the saved session, so that no login is needed.

        Once the file has been read, an open browser is replaced and an earlier login
        ends, without saving its session. If the restore then fails, the client is
        logged out and has no browser.

        A session file that is there but can't be read raises. login() still
        works then, and when it saves the session, it replaces the file.

        Returns:
            True if the saved session is restored and logged in. False if there
            is no saved login to use, so log in: either there is no session file,
            as on a first run, which changes nothing in the client; or Fidelity no
            longer accepts the session, which leaves the client logged out with
            its browser closed.

        Raises:
            SessionStateError: If there is no session_file_path, or the file can't
                be read or isn't a session file this version can use.
            AuthenticationError: If the restore fails.
            BrowserError: If browser operations fail.
        """
        if self._session_file is None:
            raise SessionStateError(
                "Cannot load session: session_file_path not configured", operation="load_session"
            )

        saved = await self._session_file.read()
        if saved is None:
            return False

        restored = await self._auth.restore_from_session(saved)
        if restored:
            self._keep_session = True
        return restored

    async def clear_session(self) -> None:
        """Delete the session file, if there is one.

        close() doesn't write it back; a later save_session(), or a login that
        saves, does. The client stays logged in, and Fidelity isn't told: the
        session may stay valid on its side.

        An open browser stays the same device, and a login() that replaces it presents
        that device again. To log in as a new device, call close() too.

        Raises:
            SessionStateError: If there is no session_file_path, or the file can't
                be deleted.
        """
        if self._session_file is None:
            raise SessionStateError(
                "Cannot clear session: session_file_path not configured", operation="clear_session"
            )

        # Before the delete, so that close() doesn't write after a failed one either.
        self._keep_session = False
        await self._session_file.delete()

    # Account methods

    async def get_accounts(self, *, allow_unreadable_balances: bool = False) -> list[Account]:
        """Get every account with its balances and positions.

        A positions download that fails raises: it never gives accounts without
        positions.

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
            Every account, in no guaranteed order. An account's positions are the
            holdings the positions download lists for it, or [] when it lists none.
            They are None for a managed account, which the download skips.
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
            AccountError: If the positions download is empty or holds no rows, a
                position's row in it is damaged, or account or position data cannot
                be retrieved in another way, as on an HTTP error.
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
        """Get the positions of every account in Fidelity's positions download.

        Returns:
            Each account's positions, by account number, in the download's order.
            Only accounts with a position in the download are there: a missing one
            is managed or has no holdings listed, and get_accounts() tells which.
            {} when the download holds only rows that are skipped on purpose:
            managed accounts, pending activity and disclaimers.

        Raises:
            SessionStateError: If not authenticated.
            SessionExpiredError: If Fidelity sends the browser to its login page
                during the download.
            AccountPageChangedError: If the positions file lacks a column
                pyfidelity reads.
            AccountError: If the download fails, is empty or holds no rows, or a
                position's row in it is cut off or has text beyond its last column.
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
        Supports market and limit orders. All are Day orders.

        Works on a copy of `order`, so the caller's object is never modified.

        Args:
            order: The order to place. Its `dry` defaults to True: the order is
                previewed and not placed.

        Returns:
            What was done. Its `outcome` is `OrderOutcome.PREVIEWED` for a dry order
            whose preview passed every check a live one must pass, and
            `OrderOutcome.PLACED` once Fidelity confirms a live one. Its `request` is
            the order as asked, with `created_at` set to now if it was None; the
            `entered_` fields hold what went on the trade ticket. Its
            `confirmation_number` is None for a dry order, and for a placed one if the
            page showed no number that can be told for certain.

        Raises:
            SessionStateError: If not authenticated.
            ValidationError: If `order` isn't an `Order`, such as an earlier result, a
                field has a wrong type or an invalid value, a limit order has no limit
                price, a market order has a `limit_price`, a market order is for a
                stock under $1.00, or Fidelity's trade ticket doesn't take the
                quantity or the limit price, for example for its decimals. Values are
                typed as given, never rounded.
            SessionExpiredError: If Fidelity ended the session before the order was
                submitted; nothing was placed.
            OrderRejectedError: If Fidelity's preview refuses the order or shows a
                foreign settlement fee.
            SymbolNotFoundError: If Fidelity doesn't know the symbol.
            TicketMismatchError: If the trade ticket doesn't list the account, or
                the ticket or its preview, for a dry order too, differs from the
                order, doesn't show one of its fields or never appears. Nothing was
                placed.
            TradingError: If Fidelity shows no price for the symbol, or placing the
                order fails in another way. Nothing was placed.
            BrowserError: If browser operations fail; BrowserTimeoutError when one
                times out or something never appears on the page. Nothing was placed.
            OrderMayBePlacedError: If anything fails from the click on Place Order on,
                with `dry=False`. The order may have been placed: check the account's
                orders before placing it again, and don't retry automatically.
            asyncio.CancelledError: If the call is cancelled, as by a timeout of the
                caller's own. From the click on Place Order on, that may leave a placed
                order, and a WARNING is logged: check the account's orders before
                placing it again.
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
