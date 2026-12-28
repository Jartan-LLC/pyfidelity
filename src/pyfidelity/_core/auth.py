"""Authentication module for Fidelity API.

Handles login, 2FA, session management, and authentication state.
"""

import contextlib
from typing import Any

from pyfidelity._core import _page_fetch
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.session import SessionData
from pyfidelity._pages import login, session
from pyfidelity._redaction import url_without_query
from pyfidelity._utils.exception_handlers import auth_operation
from pyfidelity._utils.logging import get_logger
from pyfidelity._utils.validators import validate_non_empty_string
from pyfidelity.exceptions import (
    AppNotificationRequiredError,
    BrowserError,
    InvalidCredentialsError,
    RateLimitedError,
    SessionExpiredError,
    SessionStateError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    TwoFactorRequiredError,
)

logger = get_logger(__name__)

_TWO_FACTOR_WIDGET_TIMEOUT_MS = 5000


class AsyncAuthModule:
    """Async authentication module for Fidelity login and session management.

    Handles complete authentication flow including login, 2FA verification,
    session validation, and session persistence. Manages authentication state
    and provides session restoration capabilities.

    Args:
        browser_manager: AsyncBrowserManager instance for browser operations.

    Attributes:
        browser: Browser manager for page interactions

    Example:
        ::

            auth = AsyncAuthModule(browser_manager)
            username, password = await auth.check_credentials("username", "password")
            await auth.login(username, password)
            if auth.is_authenticated:
                session_data = await auth.get_current_session_data()
    """

    def __init__(self, browser_manager: AsyncBrowserManager):
        """Initialize the authentication module.

        Args:
            browser_manager: AsyncBrowserManager instance for browser operations.
        """
        self.browser = browser_manager
        self._username = ""
        self._logged_in = False

    @property
    def is_authenticated(self) -> bool:
        """Whether Fidelity accepted the session when it was last checked.

        Not whether it would now: a session can end without this module knowing.
        """
        return self._logged_in

    @property
    def username(self) -> str | None:
        """Get the authenticated username.

        Returns:
            Username if authenticated, None otherwise.
        """
        return self._username if self._logged_in else None

    def clear_authentication(self) -> None:
        """Forget the login, without telling Fidelity or touching the browser."""
        self._username = ""
        self._logged_in = False

    async def _end_browser(self) -> None:
        """Forget the login and close the browser, if one is open.

        An error in closing it isn't raised: it must not stop the login or restore that
        replaces the browser, nor hide the error that ended one. The browser manager has
        logged it, and can be started again.
        """
        self.clear_authentication()
        if self.browser.is_open:
            with contextlib.suppress(Exception):
                await self.browser.close()

    async def read_open_device(self) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
        """Read the device the open browser presents to Fidelity.

        Returns:
            Playwright's storage state, session cookies included, and the Camoufox
            fingerprint. None if no browser is open or it can't be read, as after a crash.
        """
        if not self.browser.is_open:
            return None
        try:
            return await self.browser.get_state(), self.browser.fingerprint
        except BrowserError:
            return None

    # Named as the login it is the first step of, in the log record and the error.
    @auth_operation("login")
    async def check_credentials(self, username: str, password: str) -> tuple[str, str]:
        """Check a login's credentials, without touching the browser or the login state.

        Args:
            username: Fidelity username.
            password: Fidelity password.

        Returns:
            The username and password to pass to login().

        Raises:
            ValidationError: If the username or password is empty.
        """
        username = validate_non_empty_string(username, "Username")
        password = validate_non_empty_string(password, "Password")
        return username, password

    @auth_operation("login")
    async def login(
        self,
        username: str,
        password: str,
        save_device: bool = True,
        browser_state: dict[str, Any] | None = None,
        fingerprint: dict[str, Any] | None = None,
    ) -> None:
        """Login to Fidelity with comprehensive 2FA handling.

        Replaces an open browser and forgets its login. Then performs the login,
        2FA detection and handling, and session establishment. Automatically
        handles different 2FA methods (TOTP, SMS, app notifications). A 2FA request
        leaves the browser open on its page; any other failure closes it.

        Args:
            username: Fidelity username, from check_credentials().
            password: Fidelity password, from check_credentials().
            save_device: Whether to save device for future logins to reduce 2FA prompts.
            browser_state: Optional Playwright storage state to start the browser
                with, so Fidelity recognizes a device it has seen before.
            fingerprint: Optional Camoufox fingerprint of that device; a new one
                is generated when None.

        Raises:
            InvalidCredentialsError: If the username or password is wrong.
            RateLimitedError: If Fidelity is refusing logins.
            SessionExpiredError: If the login does not give a valid session.
            AuthenticationError: If the login fails in another way.
            AppNotificationRequiredError: If app notification approval is required for 2FA.
            TOTPCodeRequiredError: If TOTP code input is required for 2FA.
            SMSCodeRequiredError: If SMS code is required for 2FA.
            TwoFactorRequiredError: For other 2FA-related errors.
            BrowserError: If browser operations fail.
        """
        await self._end_browser()
        try:
            # Start browser
            await self.browser.start(browser_state=browser_state, fingerprint=fingerprint)

            # Start with base Fidelity page
            await self.browser.goto(session.BASE_URL)
            await self.browser.wait_for_loading()

            # Navigate to login page
            await self.browser.goto(login.LOGIN_URL, wait_until="domcontentloaded")

            # Type the credentials key by key, as a person would
            await self.browser.type_text(login.USERNAME_INPUT, username)
            await self.browser.type_text(login.PASSWORD_INPUT, password)
            await self.browser.click(login.LOGIN_BUTTON)

            # Wait for page to load
            await self.browser.wait_for_loading(state="domcontentloaded")

            # Check that credentials were valid
            if await self.browser.select(login.INVALID_CREDENTIALS):  # TODO check works
                raise InvalidCredentialsError("Invalid username or password", operation="login")

            # Check we're not ratelimited by checking for header text: "Sorry, we can't complete this action right now."
            if await self.browser.select(login.RATE_LIMIT_ERROR):
                raise RateLimitedError(
                    "Login rate limit exceeded. Please try again later.", operation="login"
                )

            self._username = username

            # Handle any 2FA flows
            # This will return True if 2fa is unnecessary, or raise an error if 2FA is required
            await self._handle_2fa(save_device)

            # Check that the login gave a valid session
            await self._check_session()

        except (AppNotificationRequiredError, TOTPCodeRequiredError, TwoFactorRequiredError):
            # 2FA exceptions should bubble up
            raise
        except Exception:
            await self._end_browser()
            raise

    async def _handle_2fa(self, save_device: bool) -> bool:
        """Handle 2FA authentication flow detection and routing.

        Analyzes the current page state to determine 2FA requirements and
        routes to appropriate 2FA method (TOTP, SMS, app notification).

        Args:
            save_device: Whether to save device for future logins.

        Returns:
            True if 2FA is not required (already authenticated).

        Raises:
            AppNotificationRequiredError: If app notification approval is required for 2FA.
            SMSCodeRequiredError: If SMS code is required for 2FA.
            TOTPCodeRequiredError: If TOTP code input is required for 2FA.
            TwoFactorRequiredError: For other 2FA-related errors or unknown 2FA states.
        """
        # Check if we even need 2fa by checking if we're already on the portfolio page
        current_url = self.browser.url
        if session.names_summary_page(current_url) and not session.is_login_url(current_url):
            return True

        # Wait for 2FA widget to load
        await self.browser.wait_for_selector(
            login.TWO_FACTOR_WIDGET, timeout_ms=_TWO_FACTOR_WIDGET_TIMEOUT_MS
        )

        # If save_device is requested, check the checkbox if available
        if save_device:
            await self._save_device()

        # If TOTP is required, raise error
        if await self.browser.is_visible(login.TOTP_CODE_INPUT) and await self.browser.is_visible(
            login.TOTP_CODE_PROMPT
        ):
            raise TOTPCodeRequiredError(
                "TOTP code required. Please call submit_2fa() with the code.",
                operation="handle_2fa",
            )

        # If push notification is required, handle that flow
        if await self.browser.is_visible(login.SEND_NOTIFICATION_BUTTON):
            await self.browser.click(login.SEND_NOTIFICATION_BUTTON)
            raise AppNotificationRequiredError(
                "App notification sent. Please approve it on your device and then call confirm_2fa().",
                operation="handle_2fa",
            )

        # If SMS code is required, handle that flow
        if await self.browser.is_visible(login.TEXT_ME_BUTTON):
            await self.browser.click(login.TEXT_ME_BUTTON)
            raise SMSCodeRequiredError(
                "SMS code required. Please call submit_2fa() with the received code.",
                operation="handle_2fa",
            )

        # This should never get reached. Raise error.
        raise TwoFactorRequiredError(
            f"Unknown 2FA screen encountered: {url_without_query(self.browser.url)}",
            operation="handle_2fa",
            context={"url": self.browser.url},
        )

    @auth_operation("confirm_2fa")
    async def confirm_2fa(self) -> None:
        """Confirm login completion after app notification approval.

        Checks if app notification was approved and login completed.
        If notification timed out or failed, falls back to SMS code method.

        Raises:
            SMSCodeRequiredError: If SMS code is required as fallback after app notification timeout.
            SessionExpiredError: If the login does not give a valid session.
            AuthenticationError: If the confirmation fails in another way.
            BrowserError: If browser operations fail.
        """
        # Check that we aren't still on the waiting for approval screen or if we timed out
        if await self.browser.select(login.NOTIFICATION_SENT_HEADER) or await self.browser.select(
            login.TIMEOUT_HEADER
        ):  # TODO check timeout selector works
            await self.browser.click(login.TRY_ANOTHER_WAY_LINK)
            await self.browser.wait_for_loading()
            await self.browser.click(login.TEXT_ME_BUTTON)
            raise SMSCodeRequiredError(
                "SMS code required. Please call submit_2fa() with the received code.",
                operation="confirm_2fa",
            )

        await self._check_session()

    @auth_operation("submit_2fa")
    async def submit_2fa(self, code: str, save_device: bool = True) -> None:
        """Complete login with 2FA verification code.

        Submits SMS or TOTP verification code to complete the authentication
        process and establish authenticated session.

        Args:
            code: SMS or TOTP verification code (6-digit string).
            save_device: Whether to save device for future logins.

        Raises:
            ValidationError: If the code is empty.
            SessionExpiredError: If the login does not give a valid session, as
                after a wrong code.
            AuthenticationError: If the submission fails in another way.
            BrowserError: If browser operations fail.
        """
        code = validate_non_empty_string(code, "SMS code")

        # If save_device is requested, check the checkbox if available
        if save_device:
            await self._save_device()

        await self._submit_2fa_code(code)

        await self._check_session()

    async def _submit_2fa_code(self, code: str) -> None:
        """Submit 2FA code through the web interface.

        Fills the 2FA code input field and submits the form to complete
        the authentication process.

        Args:
            code: Verification code to submit.
        """
        # Fill the code
        await self.browser.type_text(login.SMS_CODE_INPUT, code)

        # Submit the code
        if await self.browser.is_visible(login.CONTINUE_BUTTON):
            await self.browser.click(login.CONTINUE_BUTTON)
        else:
            await self.browser.click(login.SUBMIT_BUTTON)

        # Wait for navigation
        await self.browser.wait_for_loading()

    async def _save_device(self) -> None:
        """Tick the 2FA page's remember-this-device checkbox, if it is shown.

        A remembered device skips 2FA on later logins and is one Fidelity
        trusts. Safe to call more than once: the SMS path calls it from both
        _handle_2fa() and submit_2fa(), and clicking an already-ticked box
        would untick it.
        """
        selector = login.SAVE_DEVICE_CHECKBOX
        if not await self.browser.is_visible(selector):
            logger.debug("_save_device: no remember-device checkbox on this page")
            return
        if await self.browser.is_checked(selector):
            return

        await self.browser.click(selector)
        if not await self.browser.is_checked(selector):
            logger.warning(
                "_save_device: remember-device checkbox did not stay checked; "
                "this login will not be remembered"
            )

    @auth_operation("get_session_data")
    async def get_current_session_data(self) -> SessionData:
        """Capture the current session, so that it can be saved and restored.

        Returns:
            The username, and the running browser's cookies, storage and fingerprint.

        Raises:
            SessionStateError: If not authenticated.
            AuthenticationError: If reading the session fails in another way.
            BrowserError: If reading the browser's state fails.
        """
        if not self.is_authenticated:
            raise SessionStateError(
                "Cannot create session data: not authenticated", operation="get_session_data"
            )

        return SessionData(
            username=self._username,
            browser_state=await self.browser.get_state(),
            fingerprint=self.browser.fingerprint,
        )

    @auth_operation("validate_session")
    async def validate_session(self) -> bool:
        """Ask Fidelity whether the current session is still logged in.

        Returns:
            True if it is. False if there is no session to use: Fidelity ended
            it, or no browser is open. The authentication state is then cleared;
            an open browser stays open.

        Raises:
            AuthenticationError: If validation fails.
            BrowserError: If loading the page or reading its cookies fails.
        """
        if self.browser.context is None:
            self.clear_authentication()
            return False
        try:
            await self._check_session()
        except SessionExpiredError:
            return False
        return True

    async def _check_session(self) -> None:
        """Check the session by loading a protected page.

        Navigates to the portfolio summary, checks it did not redirect to
        login, and checks that the FC session cookie has a value. On success,
        marks the session authenticated.

        Not decorated: an ended session is an answer to some callers, and the
        decorator would log it as an error before they could say so.

        Raises:
            SessionExpiredError: If the page redirects to login, or the FC
                cookie is missing or empty. Either also clears the
                authentication state.
            BrowserError: If loading the page or reading its cookies fails.
        """
        try:
            # Navigate to the summary page FIRST to prompt any cookie refreshes
            await self.browser.goto(session.SUMMARY_URL, wait_until="domcontentloaded")

            _page_fetch.check_signed_in(self.browser.url, operation="validate_session")

            # Get all cookies
            cookies = await self.browser.get_cookies()

            # Look for the FC session cookie (replaced connect.sid which is no longer present)
            fc_cookie = next((c for c in cookies if c.get("name") == "FC"), None)

            if not fc_cookie or not fc_cookie.get("value"):
                raise SessionExpiredError(
                    "Session is not valid: missing or invalid FC cookie",
                    operation="validate_session",
                    context={"reason": "invalid_cookie"},
                )

            self._logged_in = True
        except SessionExpiredError:
            self.clear_authentication()
            raise

    @auth_operation("restore_session")
    async def restore_from_session(self, session_data: SessionData) -> bool:
        """Start a browser with a saved session and ask Fidelity whether it still holds.

        An open browser is closed and its login forgotten first, so a restore that
        fails leaves neither.

        Args:
            session_data: The saved session.

        Returns:
            True if the session is restored and logged in. False if Fidelity no
            longer accepts it; the browser is then closed and the login forgotten.

        Raises:
            AuthenticationError: If the restore fails in another way.
            BrowserError: If browser startup with restored state fails.
        """
        await self._end_browser()
        try:
            # Start browser with restored state, as the same device
            await self.browser.start(
                browser_state=session_data.browser_state,
                fingerprint=session_data.fingerprint,
            )

            await self._check_session()
            self._username = session_data.username
        except SessionExpiredError:
            await self._end_browser()
            return False
        except Exception:
            await self._end_browser()
            raise
        return True
