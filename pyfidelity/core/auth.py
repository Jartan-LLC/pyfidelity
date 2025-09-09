"""
Authentication module for Fidelity API.

Handles login, 2FA, session management, and authentication state.
"""

import asyncio
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

import pyotp

from .browser import AsyncBrowserManager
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

logger = get_logger(__name__)


class AsyncAuthModule:
    """Async authentication module."""

    def __init__(self, browser_manager: AsyncBrowserManager):
        self.browser = browser_manager
        self._session_data: SessionData = self._create_blank_session_data()

    @property
    def is_authenticated(self) -> bool:
        """Check if currently authenticated."""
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
        """Get the authenticated username."""
        return self._session_data.username if self.is_authenticated else None

    def _create_blank_session_data(self) -> SessionData:
        """Create a blank/unauthenticated session data object."""
        now = datetime.now(timezone.utc)
        return SessionData(
            username="",
            created_at=now,
            last_validated_at=now,
            browser_state={},
            is_authenticated=False,
            expires_at=None,
            metadata={}
        )

    def _clear_authentication(self) -> None:
        """Clear authentication state."""
        self._session_data = self._create_blank_session_data()

    def _validate_login_params(self, username: str, password: str) -> Tuple[str, str]:
        """Validate login parameters."""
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
        Login to Fidelity with optional 2FA.

        Args:
            username: Fidelity username
            password: Fidelity password
            save_device: Whether to save device for future logins

        Returns:
            True if login successful

        Raises:
            AuthenticationError: If login fails
            TwoFactorAuthError: If 2FA is required but not provided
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
            if await self.browser.select(config.SELECTORS["invalid_credentials"]): # TODO check works
                raise InvalidCredentialsError("Invalid username or password")
            
            # Check we're not ratelimited by checking for header text: "Sorry, we can't complete this action right now."
            if await self.browser.select(config.SELECTORS["rate_limit_error"]):
                raise LoginRateLimitError("Login rate limit exceeded. Please try again later.")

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

    async def _handle_2fa(
        self, save_device: bool
    ) -> bool:
        """Handle 2FA authentication flow.
        
        Args:
            save_device: Whether to save device for future logins

        Returns:
            True if 2FA does not appear required

        Raises:
            AppNotificationRequiredError: If app notification acceptance is required
            TOTPCodeRequiredError: If TOTP code is required
            TwoFactorAuthError for other 2FA-related errors
        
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
            if await self.browser.is_visible(config.SELECTORS["totp_code_input"]) and await self.browser.is_visible(config.SELECTORS["totp_code_prompt"]):
                raise TOTPCodeRequiredError(
                    "TOTP code required. Please call submit_2fa() with the code."
                )
            
            # If push notification is required, handle that flow
            if await self.browser.is_visible(config.SELECTORS["send_notification_button"]):
                await self.browser.click(config.SELECTORS["send_notification_button"])
                raise AppNotificationRequiredError(
                    "App notification sent. Please approve it on your device and then call confirm_2fa()."
                )
            
            # This should never get reached. Raise error.
            raise TwoFactorAuthError(f"Unknown 2FA screen encountered: {self.browser.url}")

        except TOTPCodeRequiredError:
            raise
        except AppNotificationRequiredError:
            raise
        except Exception as e:
            raise TwoFactorAuthError(f"2FA handling failed: {e}") from e
    
    async def confirm_2fa(self) -> bool:
        """
        Confirm login after approving app notification.

        Returns:
            True if login successful

        Raises:
            TwoFactorAuthError: If confirmation fails
            SMSCodeRequiredError: If SMS code is required instead
        """
        try:
            # Check that we aren't still on the waiting for approval screen or if we timed out
            if (await self.browser.select(config.SELECTORS["notification_sent_header"])
                or await self.browser.select(config.SELECTORS["timeout_header"]) # TODO check timeout selector works
            ):
                await self.browser.click(config.SELECTORS["try_another_way_link"])
                await self.browser.wait_for_loading()
                await self.browser.click(config.SELECTORS["text_me_button"])
                raise SMSCodeRequiredError(
                    "SMS code required. Please call submit_2fa() with the received code.")
            
            # Validate session
            return await self.validate_session()

        except SMSCodeRequiredError:
            raise
        except Exception as e:
            raise TwoFactorAuthError(f"2FA confirmation failed: {e}") from e

    async def submit_2fa(
        self, code: str, save_device: bool = True
    ) -> bool:
        """
        Complete login with 2FA code.

        Args:
            code: SMS or TOTP verification code

        Returns:
            True: If login successful

        Raises:
            TwoFactorAuthError: If code is invalid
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

    async def _submit_2fa_code(
        self, code: str
    ) -> None:
        """Submit 2FA code and complete authentication."""
        # Fill the code
        await self.browser.fill(config.SELECTORS["sms_code_input"], code)

        # Submit the code
        if await self.browser.is_visible(config.SELECTORS["continue_button"]):
            await self.browser.click(config.SELECTORS["continue_button"])
        else:
            await self.browser.click(config.SELECTORS["submit_button"])

        # Wait for navigation
        await self.browser.wait_for_loading()

    async def _save_device(self) -> None: # TODO refactor
        """Check the save device checkbox if available."""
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
        """Clears authentication state and closes browser."""
        self._clear_authentication()
        await self.browser.close()

        # Could implement actual logout navigation here if needed
        # For now, just clear the authentication state and browser
        # TODO
 
    async def get_current_session_data(self) -> SessionData:
        """
        Extract current authentication state for session saving.
        
        Returns:
            SessionData: Current session metadata and browser state
            
        Raises:
            SessionStateError: If not currently authenticated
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
        Validate current session by checking for login redirect and connect.sid cookie.
        
        Returns:
            True if session is valid

        Raises:
            SessionValidationError: If session is invalid or expired
        """
        try:

            # Navigate to the summary page FIRST to prompt any cookie refreshes
            await self.browser.goto(config.SUMMARY_URL)
            await self.browser.wait_for_loading()

            # Check that we aren't on the login page
            if "login" in self.browser.url:
                raise SessionValidationError("Session is not valid: redirected to login")

            # Get all cookies
            cookies = await self.browser.get_cookies()
            
            # Look for the connect.sid session cookie
            connect_sid = next((c for c in cookies if c['name'] == 'connect.sid'), None)
            
            if not connect_sid or not connect_sid.get('value', '').startswith('s%3A'):
                raise SessionValidationError("Session is not valid: missing or invalid connect.sid cookie")
            
            # Extract expiration from cookie if available
            if 'expires' in connect_sid and connect_sid['expires'] and connect_sid['expires'] != -1:
                # Parse cookie expiration (format: "2025-09-01T23:15:37.873Z" or Unix timestamp)
                expires_value = connect_sid['expires']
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
        Restore and validate authentication state from session data.
        
        Args:
            session_data: Session data to restore from
            
        Returns:
            True if session restoration and validation successful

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
