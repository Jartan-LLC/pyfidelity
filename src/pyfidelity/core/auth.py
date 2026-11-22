"""Authentication module for Fidelity API.

Handles login, 2FA, session management, and authentication state.
"""

from datetime import UTC, datetime
from typing import Any

from pyfidelity.config import config
from pyfidelity.core.browser import AsyncBrowserManager
from pyfidelity.exceptions import (
    AppNotificationRequiredError,
    AuthenticationError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    TwoFactorRequiredError,
    url_without_query,
)
from pyfidelity.models.session import SessionData
from pyfidelity.utils.exception_handlers import auth_operation
from pyfidelity.utils.logging import get_logger
from pyfidelity.utils.validators import validate_non_empty_string

logger = get_logger(__name__)

# SessionData.metadata key holding the Camoufox fingerprint, so the session
# file keeps the device's identity along with its cookies.
FINGERPRINT_METADATA_KEY = "camoufox_fingerprint"


class AsyncAuthModule:
    """Async authentication module for Fidelity login and session management.

    Handles complete authentication flow including login, 2FA verification,
    session validation, and session persistence. Manages authentication state
    and provides session restoration capabilities.

    Args:
        browser_manager: AsyncBrowserManager instance for browser operations.

    Attributes:
        browser: Browser manager for page interactions
        _session_data: Current session data and authentication state

    Example:
        ::

            auth = AsyncAuthModule(browser_manager)
            await auth.login("username", "password")
            if auth.is_authenticated:
                session_data = await auth.get_current_session_data()
    """

    def __init__(self, browser_manager: AsyncBrowserManager):
        """Initialize the authentication module.

        Args:
            browser_manager: AsyncBrowserManager instance for browser operations.
        """
        self.browser = browser_manager
        self._session_data: SessionData = self._create_blank_session_data()

    @property
    def is_authenticated(self) -> bool:
        """Check if currently authenticated with valid session.

        Verifies authentication status and checks session expiration.
        Automatically clears authentication if session has expired.

        Returns:
            True if authenticated with valid session, False otherwise.
        """
        if not self._session_data.is_authenticated:
            return False

        # Check session expiration
        if self._session_data.expires_at:
            # Ensure we compare UTC to UTC
            now_utc = datetime.now(UTC)
            if now_utc >= self._session_data.expires_at:
                self._clear_authentication()
                return False

        return True

    @property
    def username(self) -> str | None:
        """Get the authenticated username.

        Returns:
            Username if authenticated, None otherwise.
        """
        return self._session_data.username if self.is_authenticated else None

    def _create_blank_session_data(self) -> SessionData:
        """Create a blank/unauthenticated session data object.

        Returns:
            SessionData object with default unauthenticated state.
        """
        now = datetime.now(UTC)
        return SessionData(
            username="",
            created_at=now,
            last_validated_at=now,
            browser_state={},
            is_authenticated=False,
            expires_at=None,
            metadata={},
        )

    def _clear_authentication(self) -> None:
        """Clear authentication state and reset to unauthenticated.

        Resets session data to blank state, clearing all authentication
        information and session metadata.
        """
        self._session_data = self._create_blank_session_data()

    def _validate_login_params(self, username: str, password: str) -> tuple[str, str]:
        """Validate and sanitize login parameters.

        Args:
            username: Raw username input.
            password: Raw password input.

        Returns:
            Tuple of (validated_username, validated_password).

        Raises:
            ValidationError: If username or password is empty or invalid.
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
    ) -> bool:
        """Login to Fidelity with comprehensive 2FA handling.

        Performs complete login flow including credential validation,
        2FA detection and handling, and session establishment. Automatically
        handles different 2FA methods (TOTP, SMS, app notifications).

        Args:
            username: Fidelity username.
            password: Fidelity password.
            save_device: Whether to save device for future logins to reduce 2FA prompts.
            browser_state: Optional Playwright storage state to start the browser
                with, so Fidelity recognizes a device it has seen before.
            fingerprint: Optional Camoufox fingerprint of that device; a new one
                is generated when None.

        Returns:
            True if login successful and session established.

        Raises:
            AuthenticationError: If username/password is incorrect, rate limited, or authentication fails.
            AppNotificationRequiredError: If app notification approval is required for 2FA.
            TOTPCodeRequiredError: If TOTP code input is required for 2FA.
            SMSCodeRequiredError: If SMS code is required for 2FA.
            TwoFactorRequiredError: For other 2FA-related errors.
            ValidationError: If username or password validation fails.
            BrowserError: If browser operations fail.
        """
        try:
            username, password = self._validate_login_params(username, password)

            # Start browser
            await self.browser.start(browser_state=browser_state, fingerprint=fingerprint)

            # Start with base Fidelity page
            await self.browser.goto(config.BASE_URL)
            await self.browser.wait_for_loading()

            # Navigate to login page
            await self.browser.goto(config.LOGIN_URL, wait_until="domcontentloaded")

            # Type the credentials key by key, as a person would
            await self.browser.type_text(config.SELECTORS["username_input"], username)
            await self.browser.type_text(config.SELECTORS["password_input"], password)
            await self.browser.click(config.SELECTORS["login_button"])

            # Wait for page to load
            await self.browser.wait_for_loading(state="domcontentloaded")

            # Check that credentials were valid
            if await self.browser.select(
                config.SELECTORS["invalid_credentials"]
            ):  # TODO check works
                raise AuthenticationError(
                    "Invalid username or password",
                    operation="login",
                    context={"invalid_credentials": True},
                )

            # Check we're not ratelimited by checking for header text: "Sorry, we can't complete this action right now."
            if await self.browser.select(config.SELECTORS["rate_limit_error"]):
                raise AuthenticationError(
                    "Login rate limit exceeded. Please try again later.",
                    operation="login",
                    context={"rate_limited": True},
                )

            # Set session data with username
            self._session_data.username = username

            # Handle any 2FA flows
            # This will return True if 2fa is unnecessary, or raise an error if 2FA is required
            await self._handle_2fa(save_device)

            # Check if login was successful using session validation
            return await self.validate_session()

        except (AppNotificationRequiredError, TOTPCodeRequiredError, TwoFactorRequiredError):
            # 2FA exceptions should bubble up
            raise
        except Exception:
            await self.browser.close()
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
        if "portfolio/summary" in current_url and "login" not in current_url:
            return True

        # Wait for 2FA widget to load
        await self.browser.wait_for_selector("#dom-widget div", timeout_ms=5000)

        # If save_device is requested, check the checkbox if available
        if save_device:
            await self._save_device()

        # If TOTP is required, raise error
        if await self.browser.is_visible(
            config.SELECTORS["totp_code_input"]
        ) and await self.browser.is_visible(config.SELECTORS["totp_code_prompt"]):
            raise TOTPCodeRequiredError(
                "TOTP code required. Please call submit_2fa() with the code.",
                operation="handle_2fa",
            )

        # If push notification is required, handle that flow
        if await self.browser.is_visible(config.SELECTORS["send_notification_button"]):
            await self.browser.click(config.SELECTORS["send_notification_button"])
            raise AppNotificationRequiredError(
                "App notification sent. Please approve it on your device and then call confirm_2fa().",
                operation="handle_2fa",
            )

        # If SMS code is required, handle that flow
        if await self.browser.is_visible(config.SELECTORS["text_me_button"]):
            await self.browser.click(config.SELECTORS["text_me_button"])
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
    async def confirm_2fa(self) -> bool:
        """Confirm login completion after app notification approval.

        Checks if app notification was approved and login completed.
        If notification timed out or failed, falls back to SMS code method.

        Returns:
            True if login successful and session validated.

        Raises:
            SMSCodeRequiredError: If SMS code is required as fallback after app notification timeout.
            TwoFactorRequiredError: If 2FA confirmation fails or times out.
            AuthenticationError: If session validation fails after confirmation.
        """
        # Check that we aren't still on the waiting for approval screen or if we timed out
        if await self.browser.select(
            config.SELECTORS["notification_sent_header"]
        ) or await self.browser.select(
            config.SELECTORS["timeout_header"]
        ):  # TODO check timeout selector works
            await self.browser.click(config.SELECTORS["try_another_way_link"])
            await self.browser.wait_for_loading()
            await self.browser.click(config.SELECTORS["text_me_button"])
            raise SMSCodeRequiredError(
                "SMS code required. Please call submit_2fa() with the received code.",
                operation="confirm_2fa",
            )

        # Validate session
        return await self.validate_session()

    @auth_operation("submit_2fa")
    async def submit_2fa(self, code: str, save_device: bool = True) -> bool:
        """Complete login with 2FA verification code.

        Submits SMS or TOTP verification code to complete the authentication
        process and establish authenticated session.

        Args:
            code: SMS or TOTP verification code (6-digit string).
            save_device: Whether to save device for future logins.

        Returns:
            True if login successful and session validated.

        Raises:
            TwoFactorRequiredError: If code is incorrect or 2FA submission fails.
            AuthenticationError: If session validation fails after code submission.
            ValidationError: If code format is invalid.
        """
        code = validate_non_empty_string(code, "SMS code")

        # If save_device is requested, check the checkbox if available
        if save_device:
            await self._save_device()

        await self._submit_2fa_code(code)

        return await self.validate_session()

    async def _submit_2fa_code(self, code: str) -> None:
        """Submit 2FA code through the web interface.

        Fills the 2FA code input field and submits the form to complete
        the authentication process.

        Args:
            code: Verification code to submit.
        """
        # Fill the code
        await self.browser.type_text(config.SELECTORS["sms_code_input"], code)

        # Submit the code
        if await self.browser.is_visible(config.SELECTORS["continue_button"]):
            await self.browser.click(config.SELECTORS["continue_button"])
        else:
            await self.browser.click(config.SELECTORS["submit_button"])

        # Wait for navigation
        await self.browser.wait_for_loading()

    async def _save_device(self) -> None:
        """Tick the 2FA page's remember-this-device checkbox, if it is shown.

        A remembered device skips 2FA on later logins and is one Fidelity
        trusts. Safe to call more than once: the SMS path calls it from both
        _handle_2fa() and submit_2fa(), and clicking an already-ticked box
        would untick it.
        """
        selector = config.SELECTORS["save_device_checkbox"]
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

    @auth_operation("logout")
    async def logout(self) -> None:
        """Logout and cleanup authentication state.

        Clears authentication state and closes browser session.
        Does not perform actual logout navigation on Fidelity site.
        """
        self._clear_authentication()
        await self.browser.close()

        # Could implement actual logout navigation here if needed
        # For now, just clear the authentication state and browser
        # TODO

    @auth_operation("get_session_data")
    async def get_current_session_data(self) -> SessionData:
        """Extract current authentication state for session persistence.

        Captures complete session state including browser cookies, storage,
        and authentication metadata for later restoration.

        Returns:
            SessionData object containing current session state and browser data.

        Raises:
            AuthenticationError: If not currently authenticated or session state is invalid.
        """
        if not self.is_authenticated:
            raise AuthenticationError(
                "Cannot create session data: not authenticated",
                operation="get_session_data",
                context={"session_state_error": True},
            )

        # Get browser state from browser manager
        browser_state = await self.browser.get_state()

        # Update browser state in session data
        self._session_data.browser_state = browser_state
        self._session_data.metadata[FINGERPRINT_METADATA_KEY] = self.browser.fingerprint

        return self._session_data

    @auth_operation("validate_session")
    async def validate_session(self) -> bool:
        """Validate current session by loading a protected page.

        Navigates to the portfolio summary, checks it did not redirect to
        login, and checks that the FC session cookie has a value. On success,
        marks the session authenticated, records last_validated_at and sets
        expires_at to None: FC is a session cookie, with no expiry to track.

        Returns:
            True if session is valid and authenticated.

        Raises:
            AuthenticationError: If the page redirects to login, as it does
                for an expired session, or the FC cookie is missing or empty,
                either of which also clears the authentication state, or if
                validation otherwise fails.
            BrowserError: If loading the page or reading its cookies fails.
        """
        try:
            # Navigate to the summary page FIRST to prompt any cookie refreshes
            await self.browser.goto(config.SUMMARY_URL, wait_until="domcontentloaded")

            # The same message and reason as _page_fetch.check_signed_in()'s error, which
            # callers handle alike: change the two together.
            if "login" in self.browser.url:
                raise AuthenticationError(
                    "Session is not valid: redirected to login",
                    operation="validate_session",
                    context={
                        "session_validation_error": True,
                        "reason": "redirected_to_login",
                    },
                )

            # Get all cookies
            cookies = await self.browser.get_cookies()

            # Look for the FC session cookie (replaced connect.sid which is no longer present)
            fc_cookie = next((c for c in cookies if c.get("name") == "FC"), None)

            if not fc_cookie or not fc_cookie.get("value"):
                raise AuthenticationError(
                    "Session is not valid: missing or invalid FC cookie",
                    operation="validate_session",
                    context={
                        "session_validation_error": True,
                        "reason": "invalid_cookie",
                    },
                )

            # FC cookie is a session cookie (expires: -1), so no expiration to track
            self._session_data.expires_at = None

            # Cookie exists and is valid - update session data
            self._session_data.is_authenticated = True
            self._session_data.last_validated_at = datetime.now(UTC)

            return True
        except AuthenticationError as e:
            # Only clear auth if it's a session validation error
            if e.context.get("session_validation_error"):
                self._clear_authentication()
            raise

    @auth_operation("restore_session")
    async def restore_from_session(self, session_data: SessionData) -> bool:
        """Restore and validate authentication state from saved session data.

        Restores browser state from saved session data and validates that
        the restored session is still valid and authenticated.

        Args:
            session_data: Previously saved SessionData object to restore.

        Returns:
            True if session restoration and validation successful.

        Raises:
            AuthenticationError: If restored session is invalid, expired, or validation fails.
            BrowserError: If browser startup with restored state fails.
        """
        try:
            # Store session data as our single source of truth
            self._session_data = session_data

            # Start browser with restored state, as the same device
            await self.browser.start(
                browser_state=session_data.browser_state,
                fingerprint=(session_data.metadata or {}).get(FINGERPRINT_METADATA_KEY),
            )

            # Validate the restored session
            return await self.validate_session()
        except Exception:
            await self.browser.close()
            raise
