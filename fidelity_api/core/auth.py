"""
Authentication module for Fidelity API.

Handles login, 2FA, session management, and authentication state.
"""

import asyncio
import pyotp
from typing import Optional, Tuple, Union
from datetime import datetime, timedelta

from ..config import config
from ..exceptions import (
    AuthenticationError, 
    TwoFactorAuthError, 
    SessionExpiredError,
    ValidationError,
    BrowserError
)
from ..utils.logging import get_logger, sanitize_for_logging
from ..utils.validators import validate_non_empty_string
from ..utils.retry import retry_with_backoff
from .browser import AsyncBrowserManager, SyncBrowserManager

logger = get_logger(__name__)


class BaseAuthModule:
    """Base authentication module with common functionality."""
    
    def __init__(self, browser_manager: Union[AsyncBrowserManager, SyncBrowserManager]):
        self.browser = browser_manager
        self._authenticated = False
        self._session_expires_at: Optional[datetime] = None
        self._username: Optional[str] = None
    
    @property
    def is_authenticated(self) -> bool:
        """Check if currently authenticated."""
        if not self._authenticated:
            return False
        
        # Check session expiration
        if self._session_expires_at and datetime.now() >= self._session_expires_at:
            logger.info("Session expired")
            self._authenticated = False
            return False
        
        return True
    
    @property
    def username(self) -> Optional[str]:
        """Get the authenticated username."""
        return self._username if self.is_authenticated else None
    
    def _set_authenticated(self, username: str, session_duration_hours: int = 8) -> None:
        """Mark as authenticated with session expiration."""
        self._authenticated = True
        self._username = username
        self._session_expires_at = datetime.now() + timedelta(hours=session_duration_hours)
        logger.info(f"Authentication successful for user: {username}")
    
    def _clear_authentication(self) -> None:
        """Clear authentication state."""
        self._authenticated = False
        self._username = None
        self._session_expires_at = None
        logger.info("Authentication cleared")
    
    def _validate_login_params(self, username: str, password: str) -> Tuple[str, str]:
        """Validate login parameters."""
        try:
            username = validate_non_empty_string(username, "Username")
            password = validate_non_empty_string(password, "Password")
            return username, password
        except ValidationError as e:
            raise AuthenticationError(f"Invalid login parameters: {e}") from e
    
    def _generate_totp_code(self, totp_secret: str) -> str:
        """Generate TOTP code from secret."""
        try:
            totp = pyotp.TOTP(totp_secret)
            return totp.now()
        except Exception as e:
            raise TwoFactorAuthError(f"Failed to generate TOTP code: {e}") from e


class AsyncAuthModule(BaseAuthModule):
    """Async authentication module."""
    
    def __init__(self, browser_manager: AsyncBrowserManager):
        super().__init__(browser_manager)
    
    @retry_with_backoff(max_attempts=2)
    async def login(
        self,
        username: str,
        password: str,
        totp_secret: Optional[str] = None,
        save_device: bool = True
    ) -> bool:
        """
        Login to Fidelity with optional 2FA.
        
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
        username, password = self._validate_login_params(username, password)
        
        logger.info(f"Starting login process for user: {username}")
        
        try:
            # Navigate to login page
            await self.browser.goto(config.LOGIN_URL)
            
            # Fill login form
            await self.browser.fill(config.SELECTORS["username_input"], username)
            await self.browser.fill(config.SELECTORS["password_input"], password)
            await self.browser.click(config.SELECTORS["login_button"])
            
            # Wait for page to load
            await self.browser.wait_for_loading_to_finish()
            await asyncio.sleep(1)  # Additional wait for page transitions
            await self.browser.wait_for_loading_to_finish()
            
            # Check if we're at the summary page (login successful)
            if "summary" in self.browser.url:
                self._set_authenticated(username)
                return True
            
            # Check if we need 2FA
            if "login" in self.browser.url:
                return await self._handle_2fa(totp_secret, save_device, username)
            
            # If we're not at summary or login page, something went wrong
            raise AuthenticationError(f"Unexpected page after login: {self.browser.url}")
            
        except (BrowserError, ValidationError) as e:
            logger.error(f"Login failed for user {username}: {e}")
            raise AuthenticationError(f"Login failed: {e}") from e
    
    async def _handle_2fa(
        self,
        totp_secret: Optional[str],
        save_device: bool,
        username: str
    ) -> bool:
        """Handle 2FA authentication flow."""
        logger.info("2FA required")
        
        # Wait for 2FA widget to load
        await self.browser.wait_for_selector("#dom-widget div", timeout=5000)
        
        # Check if TOTP is available and we have the secret
        if (totp_secret and 
            await self.browser.is_visible('input[placeholder="XXXXXX"]') and
            await self.browser.is_visible('[role="heading"]:has-text("Enter the code from your")')):
            
            logger.debug("Using TOTP for 2FA")
            code = self._generate_totp_code(totp_secret)
            return await self._submit_2fa_code(code, save_device, username)
        
        # Check if authenticator app is required but we don't have secret
        if await self.browser.is_visible('text="Enter the code from your authenticator app"'):
            raise TwoFactorAuthError(
                "Authenticator app code required but TOTP secret not provided"
            )
        
        # Handle push notification flow
        if await self.browser.is_visible('[role="link"]:has-text("Try another way")'):
            if save_device:
                await self._check_save_device()
            
            # Click alternate verification method
            await self.browser.click('[role="link"]:has-text("Try another way")')
        
        # Request SMS code
        await self.browser.click('[role="button"]:has-text("Text me the code")')
        await self.browser.wait_for_selector('input[placeholder="XXXXXX"]')
        
        # At this point, user needs to provide SMS code manually
        raise TwoFactorAuthError(
            "SMS code required. Please call login_with_sms_code() with the received code."
        )
    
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
            AuthenticationError: If login fails
            TwoFactorAuthError: If code is invalid
        """
        try:
            sms_code = validate_non_empty_string(sms_code, "SMS code")
        except ValidationError as e:
            raise TwoFactorAuthError(f"Invalid SMS code: {e}") from e
        
        logger.info("Completing login with SMS code")
        
        try:
            return await self._submit_2fa_code(sms_code, save_device, self._username or "unknown")
        except Exception as e:
            logger.error(f"SMS code login failed: {e}")
            raise TwoFactorAuthError(f"SMS code login failed: {e}") from e
    
    async def _submit_2fa_code(
        self,
        code: str,
        save_device: bool,
        username: str
    ) -> bool:
        """Submit 2FA code and complete authentication."""
        # Fill the code
        await self.browser.fill('input[placeholder="XXXXXX"]', code)
        
        # Save device if requested
        if save_device:
            await self._check_save_device()
        
        # Submit the code
        if await self.browser.is_visible('[role="button"]:has-text("Continue")'):
            await self.browser.click('[role="button"]:has-text("Continue")')
        else:
            await self.browser.click('[role="button"]:has-text("Submit")')
        
        # Wait for navigation
        await self.browser.wait_for_loading_to_finish()
        
        # Check if we reached the summary page
        try:
            await self.browser.wait_for_selector(
                f'[href*="summary"]', 
                timeout=config.timeouts.login
            )
            
            if "summary" in self.browser.url:
                self._set_authenticated(username)
                return True
            else:
                raise TwoFactorAuthError("2FA code appears to be invalid")
                
        except Exception as e:
            raise TwoFactorAuthError(f"2FA verification failed: {e}") from e
    
    async def _check_save_device(self) -> None:
        """Check the save device checkbox if available."""
        try:
            save_device_selector = 'label:has-text("Don\'t ask me again")'
            if await self.browser.is_visible(save_device_selector):
                await self.browser.click(save_device_selector)
                
                # Verify it was checked
                checkbox_checked = await self.browser.page.is_checked(
                    f'{save_device_selector} input'
                )
                if not checkbox_checked:
                    logger.warning("Failed to check 'Don't ask me again' checkbox")
        except Exception as e:
            logger.warning(f"Could not save device: {e}")
    
    async def logout(self) -> None:
        """Logout and clear session."""
        logger.info("Logging out")
        self._clear_authentication()
        
        # Could implement actual logout navigation here if needed
        # For now, just clear the authentication state
    
    async def check_session(self) -> bool:
        """
        Check if current session is still valid.
        
        Returns:
            True if session is valid
        """
        if not self.is_authenticated:
            return False
        
        try:
            # Navigate to summary page to test session
            await self.browser.goto(config.SUMMARY_URL)
            
            # If we can access the summary page, session is valid
            if "summary" in self.browser.url:
                return True
            else:
                # Session expired, clear authentication
                self._clear_authentication()
                return False
                
        except Exception as e:
            logger.warning(f"Session check failed: {e}")
            self._clear_authentication()
            return False


class SyncAuthModule(BaseAuthModule):
    """Sync authentication module."""
    
    def __init__(self, browser_manager: SyncBrowserManager):
        super().__init__(browser_manager)
    
    def login(
        self,
        username: str,
        password: str,
        totp_secret: Optional[str] = None,
        save_device: bool = True
    ) -> bool:
        """
        Login to Fidelity with optional 2FA.
        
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
        username, password = self._validate_login_params(username, password)
        
        logger.info(f"Starting login process for user: {username}")
        
        try:
            # Navigate to login page
            self.browser.goto(config.LOGIN_URL)
            
            # Fill login form
            self.browser.fill(config.SELECTORS["username_input"], username)
            self.browser.fill(config.SELECTORS["password_input"], password)
            self.browser.click(config.SELECTORS["login_button"])
            
            # Wait for page to load
            self.browser.wait_for_loading_to_finish()
            import time
            time.sleep(1)  # Additional wait for page transitions
            self.browser.wait_for_loading_to_finish()
            
            # Check if we're at the summary page (login successful)
            if "summary" in self.browser.url:
                self._set_authenticated(username)
                return True
            
            # Check if we need 2FA
            if "login" in self.browser.url:
                return self._handle_2fa(totp_secret, save_device, username)
            
            # If we're not at summary or login page, something went wrong
            raise AuthenticationError(f"Unexpected page after login: {self.browser.url}")
            
        except (BrowserError, ValidationError) as e:
            logger.error(f"Login failed for user {username}: {e}")
            raise AuthenticationError(f"Login failed: {e}") from e
    
    def _handle_2fa(
        self,
        totp_secret: Optional[str],
        save_device: bool,
        username: str
    ) -> bool:
        """Handle 2FA authentication flow."""
        logger.info("2FA required")
        
        # Wait for 2FA widget to load
        self.browser.wait_for_selector("#dom-widget div", timeout=5000)
        
        # Check if TOTP is available and we have the secret
        if (totp_secret and 
            self.browser.is_visible('input[placeholder="XXXXXX"]') and
            self.browser.is_visible('[role="heading"]:has-text("Enter the code from your")')):
            
            logger.debug("Using TOTP for 2FA")
            code = self._generate_totp_code(totp_secret)
            return self._submit_2fa_code(code, save_device, username)
        
        # Check if authenticator app is required but we don't have secret
        if self.browser.is_visible('text="Enter the code from your authenticator app"'):
            raise TwoFactorAuthError(
                "Authenticator app code required but TOTP secret not provided"
            )
        
        # Handle push notification flow
        if self.browser.is_visible('[role="link"]:has-text("Try another way")'):
            if save_device:
                self._check_save_device()
            
            # Click alternate verification method
            self.browser.click('[role="link"]:has-text("Try another way")')
        
        # Request SMS code
        self.browser.click('[role="button"]:has-text("Text me the code")')
        self.browser.wait_for_selector('input[placeholder="XXXXXX"]')
        
        # At this point, user needs to provide SMS code manually
        raise TwoFactorAuthError(
            "SMS code required. Please call login_with_sms_code() with the received code."
        )
    
    def login_with_sms_code(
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
            AuthenticationError: If login fails
            TwoFactorAuthError: If code is invalid
        """
        try:
            sms_code = validate_non_empty_string(sms_code, "SMS code")
        except ValidationError as e:
            raise TwoFactorAuthError(f"Invalid SMS code: {e}") from e
        
        logger.info("Completing login with SMS code")
        
        try:
            return self._submit_2fa_code(sms_code, save_device, self._username or "unknown")
        except Exception as e:
            logger.error(f"SMS code login failed: {e}")
            raise TwoFactorAuthError(f"SMS code login failed: {e}") from e
    
    def _submit_2fa_code(
        self,
        code: str,
        save_device: bool,
        username: str
    ) -> bool:
        """Submit 2FA code and complete authentication."""
        # Fill the code
        self.browser.fill('input[placeholder="XXXXXX"]', code)
        
        # Save device if requested
        if save_device:
            self._check_save_device()
        
        # Submit the code
        if self.browser.is_visible('[role="button"]:has-text("Continue")'):
            self.browser.click('[role="button"]:has-text("Continue")')
        else:
            self.browser.click('[role="button"]:has-text("Submit")')
        
        # Wait for navigation
        self.browser.wait_for_loading_to_finish()
        
        # Check if we reached the summary page
        try:
            self.browser.wait_for_selector(
                f'[href*="summary"]', 
                timeout=config.timeouts.login
            )
            
            if "summary" in self.browser.url:
                self._set_authenticated(username)
                return True
            else:
                raise TwoFactorAuthError("2FA code appears to be invalid")
                
        except Exception as e:
            raise TwoFactorAuthError(f"2FA verification failed: {e}") from e
    
    def _check_save_device(self) -> None:
        """Check the save device checkbox if available."""
        try:
            save_device_selector = 'label:has-text("Don\'t ask me again")'
            if self.browser.is_visible(save_device_selector):
                self.browser.click(save_device_selector)
                
                # Verify it was checked
                checkbox_checked = self.browser.page.is_checked(
                    f'{save_device_selector} input'
                )
                if not checkbox_checked:
                    logger.warning("Failed to check 'Don't ask me again' checkbox")
        except Exception as e:
            logger.warning(f"Could not save device: {e}")
    
    def logout(self) -> None:
        """Logout and clear session."""
        logger.info("Logging out")
        self._clear_authentication()
    
    def check_session(self) -> bool:
        """
        Check if current session is still valid.
        
        Returns:
            True if session is valid
        """
        if not self.is_authenticated:
            return False
        
        try:
            # Navigate to summary page to test session
            self.browser.goto(config.SUMMARY_URL)
            
            # If we can access the summary page, session is valid
            if "summary" in self.browser.url:
                return True
            else:
                # Session expired, clear authentication
                self._clear_authentication()
                return False
                
        except Exception as e:
            logger.warning(f"Session check failed: {e}")
            self._clear_authentication()
            return False
