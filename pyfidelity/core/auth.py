"""
Authentication module for Fidelity API.

Handles login, 2FA, session management, and authentication state.
"""

import asyncio
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

import pyotp

from ..config import config
from ..exceptions import (
    AppNotificationRequiredError,
    AuthenticationError,
    InvalidCredentialsError,
    LoginRateLimitError,
    SessionStateError,
    SessionValidationError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    TwoFactorAuthError,
)
from ..models.session import SessionData
from ..utils.logging import get_logger
from ..utils.validators import validate_non_empty_string
from .browser import AsyncBrowserManager

logger = get_logger(__name__)


class AsyncAuthModule:
    """
    Async authentication module for Fidelity login and session management.

    Handles complete authentication flow including login, 2FA verification,
    session validation, and session persistence. Manages authentication state
    and provides session restoration capabilities.

    Args:
        browser_manager: AsyncBrowserManager instance for browser operations.

    Attributes:
        browser: Browser manager for page interactions
        _session_data: Current session data and authentication state

    Example:
        auth = AsyncAuthModule(browser_manager)
        await auth.login("username", "password")
        if auth.is_authenticated:
            session_data = await auth.get_current_session_data()
    """

    def __init__(self, browser_manager: AsyncBrowserManager):
        """
        Initialize the authentication module.

        Args:
            browser_manager: AsyncBrowserManager instance for browser operations.
        """
        self.browser = browser_manager
        self._session_data: SessionData = self._create_blank_session_data()

    @property
    def is_authenticated(self) -> bool:
        """
        Check if currently authenticated with valid session.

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
            now_utc = datetime.now(timezone.utc)
            if now_utc >= self._session_data.expires_at:
                self._clear_authentication()
                return False

        return True

    @property
    def username(self) -> Optional[str]:
        """
        Get the authenticated username.

        Returns:
            Username if authenticated, None otherwise.
        """
        return self._session_data.username if self.is_authenticated else None

    def _create_blank_session_data(self) -> SessionData:
        """
        Create a blank/unauthenticated session data object.

        Returns:
            SessionData object with default unauthenticated state.
        """
        now = datetime.now(timezone.utc)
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
        """
        Clear authentication state and reset to unauthenticated.

        Resets session data to blank state, clearing all authentication
        information and session metadata.
        """
        self._session_data = self._create_blank_session_data()

    def _validate_login_params(self, username: str, password: str) -> Tuple[str, str]:
        """
        Validate and sanitize login parameters.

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

    async def login(
        self,
        username: str,
        password: str,
        save_device: bool = True,
    ) -> bool:
        """
        Login to Fidelity with comprehensive 2FA handling.

        Performs complete login flow including credential validation,
        2FA detection and handling, and session establishment. Automatically
        handles different 2FA methods (TOTP, SMS, app notifications).

        Args:
            username: Fidelity username.
            password: Fidelity password.
            save_device: Whether to save device for future logins to reduce 2FA prompts.

        Returns:
            True if login successful and session established.

        Raises:
            InvalidCredentialsError: If username or password is incorrect.
            LoginRateLimitError: If login attempts are rate limited.
            AppNotificationRequiredError: If app notification approval is required.
            TOTPCodeRequiredError: If TOTP code input is required.
            AuthenticationError: For other authentication failures.
            TwoFactorAuthError: For 2FA-related errors.
            BrowserError: If browser operations fail.
            ValidationError: If username or password validation fails.
            playwright.async_api.TimeoutError: If browser operations time out.
        """

        try:
            username, password = self._validate_login_params(username, password)

            # Start browser
            await self.browser.start()

            # Start with base Fidelity page
            await self.browser.goto(config.BASE_URL)
            await self.browser.wait_for_loading()

            # Navigate to login page
            await self.browser.goto(config.LOGIN_URL)
            await self.browser.wait_for_loading()

            # Fill login form
            await self.browser.fill(config.SELECTORS["username_input"], username)
            await self.browser.fill(config.SELECTORS["password_input"], password)
            await self.browser.click(config.SELECTORS["login_button"])

            # Wait for page to load
            await self.browser.wait_for_loading()

            # Check that credentials were valid
            if await self.browser.select(
                config.SELECTORS["invalid_credentials"]
            ):  # TODO check works
                raise InvalidCredentialsError("Invalid username or password")

            # Check we're not ratelimited by checking for header text: "Sorry, we can't complete this action right now."
            if await self.browser.select(config.SELECTORS["rate_limit_error"]):
                raise LoginRateLimitError(
                    "Login rate limit exceeded. Please try again later."
                )

            # Set session data with username
            self._session_data.username = username

            # Handle any 2FA flows
            # This will return True if 2fa is unnecessary, or raise an error if 2FA is required
            await self._handle_2fa(save_device)

            # Check if login was successful using session validation
            return await self.validate_session()

        except AppNotificationRequiredError:
            raise
        except TOTPCodeRequiredError:
            raise
        except AuthenticationError:
            await self.browser.close()
            raise
        except Exception as e:
            await self.browser.close()
            raise

    async def _handle_2fa(self, save_device: bool) -> bool:
        """
        Handle 2FA authentication flow detection and routing.

        Analyzes the current page state to determine 2FA requirements and
        routes to appropriate 2FA method (TOTP, SMS, app notification).

        Args:
            save_device: Whether to save device for future logins.

        Returns:
            True if 2FA is not required (already authenticated).

        Raises:
            AppNotificationRequiredError: If app notification approval is required.
            TOTPCodeRequiredError: If TOTP code input is required.
            TwoFactorAuthError: For other 2FA-related errors or unknown states.
            playwright.async_api.TimeoutError: If browser operations time out.
            playwright.async_api.Error: If browser interactions fail.
        """

        try:

            # Check if we even need 2fa by checking if we're already on the portfolio page
            current_url = self.browser.url
            if "portfolio/summary" in current_url and "login" not in current_url:
                return True

            # Wait for 2FA widget to load
            await self.browser.wait_for_selector("#dom-widget div", timeout=5000)

            # If save_device is requested, check the checkbox if available
            if save_device:
                await self._save_device()

            # If TOTP is required, raise error
            if await self.browser.is_visible(
                config.SELECTORS["totp_code_input"]
            ) and await self.browser.is_visible(config.SELECTORS["totp_code_prompt"]):
                raise TOTPCodeRequiredError(
                    "TOTP code required. Please call submit_2fa() with the code."
                )

            # If push notification is required, handle that flow
            if await self.browser.is_visible(
                config.SELECTORS["send_notification_button"]
            ):
                await self.browser.click(config.SELECTORS["send_notification_button"])
                raise AppNotificationRequiredError(
                    "App notification sent. Please approve it on your device and then call confirm_2fa()."
                )

            # This should never get reached. Raise error.
            raise TwoFactorAuthError(
                f"Unknown 2FA screen encountered: {self.browser.url}"
            )

        except TOTPCodeRequiredError:
            raise
        except AppNotificationRequiredError:
            raise
        except Exception as e:
            raise TwoFactorAuthError(f"2FA handling failed: {e}") from e

    async def confirm_2fa(self) -> bool:
        """
        Confirm login completion after app notification approval.

        Checks if app notification was approved and login completed.
        If notification timed out or failed, falls back to SMS code method.

        Returns:
            True if login successful and session validated.

        Raises:
            SMSCodeRequiredError: If SMS code is required as fallback.
            TwoFactorAuthError: If confirmation fails or times out.
            playwright.async_api.TimeoutError: If browser operations time out.
            SessionValidationError: If session validation fails after confirmation.
        """
        try:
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
                    "SMS code required. Please call submit_2fa() with the received code."
                )

            # Validate session
            return await self.validate_session()

        except SMSCodeRequiredError:
            raise
        except Exception as e:
            raise TwoFactorAuthError(f"2FA confirmation failed: {e}") from e

    async def submit_2fa(self, code: str, save_device: bool = True) -> bool:
        """
        Complete login with 2FA verification code.

        Submits SMS or TOTP verification code to complete the authentication
        process and establish authenticated session.

        Args:
            code: SMS or TOTP verification code (6-digit string).
            save_device: Whether to save device for future logins.

        Returns:
            True if login successful and session validated.

        Raises:
            ValidationError: If code format is invalid.
            TwoFactorAuthError: If code is incorrect or submission fails.
            playwright.async_api.TimeoutError: If browser operations time out.
            SessionValidationError: If session validation fails after code submission.
        """
        try:
            code = validate_non_empty_string(code, "SMS code")

            # If save_device is requested, check the checkbox if available
            if save_device:
                await self._save_device()

            await self._submit_2fa_code(code)

            return await self.validate_session()
        except Exception as e:
            raise TwoFactorAuthError(f"2FA submission failed: {e}") from e

    async def _submit_2fa_code(self, code: str) -> None:
        """
        Submit 2FA code through the web interface.

        Fills the 2FA code input field and submits the form to complete
        the authentication process.

        Args:
            code: Verification code to submit.
        """
        # Fill the code
        await self.browser.fill(config.SELECTORS["sms_code_input"], code)

        # Submit the code
        if await self.browser.is_visible(config.SELECTORS["continue_button"]):
            await self.browser.click(config.SELECTORS["continue_button"])
        else:
            await self.browser.click(config.SELECTORS["submit_button"])

        # Wait for navigation
        await self.browser.wait_for_loading()

    async def _save_device(self) -> None:  # TODO refactor
        """
        Check the save device checkbox if available.

        Attempts to check the "Don't ask me again" or similar checkbox
        to save the device for future logins and reduce 2FA prompts.
        """
        save_device_selector = config.SELECTORS["save_device_checkbox"]
        if await self.browser.is_visible(save_device_selector):
            await self.browser.click(save_device_selector)

            # # Verify it was checked
            # checkbox_checked = await self.browser.is_checked(
            #     f"{save_device_selector} input"
            # )
            # if not checkbox_checked:
            #     logger.warning("Failed to check 'Don't ask me again' checkbox")

    async def logout(self) -> None:
        """
        Logout and cleanup authentication state.

        Clears authentication state and closes browser session.
        Does not perform actual logout navigation on Fidelity site.
        """
        self._clear_authentication()
        await self.browser.close()

        # Could implement actual logout navigation here if needed
        # For now, just clear the authentication state and browser
        # TODO

    async def get_current_session_data(self) -> SessionData:
        """
        Extract current authentication state for session persistence.

        Captures complete session state including browser cookies, storage,
        and authentication metadata for later restoration.

        Returns:
            SessionData object containing current session state and browser data.

        Raises:
            SessionStateError: If not currently authenticated or session invalid.
        """
        if not self.is_authenticated:
            raise SessionStateError("Cannot create session data: not authenticated")

        # Get browser state from browser manager
        browser_state = await self.browser.get_state()

        # Update browser state in session data
        self._session_data.browser_state = browser_state

        return self._session_data

    async def validate_session(self) -> bool:
        """
        Validate current session by checking authentication indicators.

        Performs comprehensive session validation by navigating to protected
        page, checking for login redirects, and validating session cookies.
        Updates session expiration data based on cookie information.

        Returns:
            True if session is valid and authenticated.

        Raises:
            SessionValidationError: If session is invalid, expired, or missing required cookies.
        """
        try:

            # Navigate to the summary page FIRST to prompt any cookie refreshes
            await self.browser.goto(config.SUMMARY_URL)
            await self.browser.wait_for_loading()

            # Check that we aren't on the login page
            if "login" in self.browser.url:
                raise SessionValidationError(
                    "Session is not valid: redirected to login"
                )

            # Get all cookies
            cookies = await self.browser.get_cookies()

            # Look for the connect.sid session cookie
            connect_sid = next((c for c in cookies if c["name"] == "connect.sid"), None)

            if not connect_sid or not connect_sid.get("value", "").startswith("s%3A"):
                raise SessionValidationError(
                    "Session is not valid: missing or invalid connect.sid cookie"
                )

            # Extract expiration from cookie if available
            if (
                "expires" in connect_sid
                and connect_sid["expires"]
                and connect_sid["expires"] != -1
            ):
                # Parse cookie expiration (format: "2025-09-01T23:15:37.873Z" or Unix timestamp)
                expires_value = connect_sid["expires"]
                expires_dt = datetime.fromtimestamp(expires_value)
                expires_dt = expires_dt.replace(tzinfo=timezone.utc)

                # Update session data with expiration
                self._session_data.expires_at = expires_dt

                # Check if cookie is expired (compare UTC to UTC)
                now_utc = datetime.now(timezone.utc)
                if now_utc >= expires_dt:
                    raise SessionValidationError("Session is not valid: expired")
            else:
                # If no expiration, set it as None
                self._session_data.expires_at = None

            # Cookie exists and is valid - update session data
            self._session_data.is_authenticated = True
            self._session_data.last_validated_at = datetime.now(timezone.utc)

            return True
        except SessionValidationError:
            self._clear_authentication()
            raise

    async def restore_from_session(self, session_data: SessionData) -> bool:
        """
        Restore and validate authentication state from saved session data.

        Restores browser state from saved session data and validates that
        the restored session is still valid and authenticated.

        Args:
            session_data: Previously saved SessionData object to restore.

        Returns:
            True if session restoration and validation successful.

        Raises:
            SessionValidationError: If restored session is invalid or expired.
            BrowserError: If browser startup with restored state fails.
        """
        try:
            # Store session data as our single source of truth
            self._session_data = session_data

            # Start browser with restored state
            await self.browser.start(browser_state=session_data.browser_state)

            # Validate the restored session
            return await self.validate_session()
        except Exception:
            await self.browser.close()
            raise
