"""Unit tests for authentication module."""

import pytest
import pyotp
from unittest.mock import patch, Mock
from datetime import datetime, timedelta
from decimal import Decimal

from pyfidelity.core.auth import BaseAuthModule, AsyncAuthModule, SyncAuthModule
from pyfidelity.exceptions import (
    AuthenticationError,
    TwoFactorAuthError,
    ValidationError,
)
from tests.unit.mocks import (
    MockBrowserManager,
    AsyncMockBrowserManager,
    create_mock_auth_module,
)


class TestBaseAuthModule:
    """Test base authentication module functionality."""

    def test_initial_state(self):
        """Test initial authentication state."""
        browser = MockBrowserManager()
        auth = BaseAuthModule(browser)
        
        assert not auth.is_authenticated
        assert auth.username is None

    def test_set_authenticated(self):
        """Test setting authenticated state."""
        browser = MockBrowserManager()
        auth = BaseAuthModule(browser)
        
        auth._set_authenticated("testuser", session_duration_hours=1)
        
        assert auth.is_authenticated
        assert auth.username == "testuser"
        assert auth._session_expires_at is not None

    def test_session_expiration(self):
        """Test session expiration logic."""
        browser = MockBrowserManager()
        auth = BaseAuthModule(browser)
        
        # Set expired session
        auth._authenticated = True
        auth._username = "testuser"
        auth._session_expires_at = datetime.now() - timedelta(hours=1)
        
        assert not auth.is_authenticated
        assert auth.username is None

    def test_clear_authentication(self):
        """Test clearing authentication state."""
        browser = MockBrowserManager()
        auth = BaseAuthModule(browser)
        
        auth._set_authenticated("testuser")
        auth._clear_authentication()
        
        assert not auth.is_authenticated
        assert auth.username is None
        assert auth._session_expires_at is None

    def test_validate_login_params_valid(self):
        """Test validation of valid login parameters."""
        browser = MockBrowserManager()
        auth = BaseAuthModule(browser)
        
        username, password = auth._validate_login_params("testuser", "testpass")
        
        assert username == "testuser"
        assert password == "testpass"

    def test_validate_login_params_empty_username(self):
        """Test validation with empty username."""
        browser = MockBrowserManager()
        auth = BaseAuthModule(browser)
        
        with pytest.raises(AuthenticationError, match="Invalid login parameters"):
            auth._validate_login_params("", "testpass")

    def test_validate_login_params_empty_password(self):
        """Test validation with empty password."""
        browser = MockBrowserManager()
        auth = BaseAuthModule(browser)
        
        with pytest.raises(AuthenticationError, match="Invalid login parameters"):
            auth._validate_login_params("testuser", "")

    def test_generate_totp_code(self):
        """Test TOTP code generation."""
        browser = MockBrowserManager()
        auth = BaseAuthModule(browser)
        
        # Use a known TOTP secret for testing
        secret = "JBSWY3DPEHPK3PXP"
        code = auth._generate_totp_code(secret)
        
        assert len(code) == 6
        assert code.isdigit()

    def test_generate_totp_code_invalid_secret(self):
        """Test TOTP code generation with invalid secret."""
        browser = MockBrowserManager()
        auth = BaseAuthModule(browser)
        
        with pytest.raises(TwoFactorAuthError, match="Failed to generate TOTP code"):
            auth._generate_totp_code("invalid_secret")


class TestSyncAuthModule:
    """Test synchronous authentication module."""

    def test_login_success_no_2fa(self):
        """Test successful login without 2FA."""
        auth = create_mock_auth_module(async_mode=False, scenario="login_success")
        
        # Mock successful login (browser will navigate to summary page)
        result = auth.login("testuser", "testpass")
        
        assert result is True
        assert auth.is_authenticated
        assert auth.username == "testuser"

    def test_login_invalid_credentials(self):
        """Test login with invalid credentials."""
        auth = create_mock_auth_module(async_mode=False)
        
        # Mock the browser to stay on login page (indicating failure)
        auth.browser.goto = Mock(side_effect=lambda url: setattr(auth.browser, 'url', url))
        auth.browser.url = "https://digital.fidelity.com/prgw/digital/login/full-page"
        
        with pytest.raises(AuthenticationError):
            auth.login("invalid", "invalid")

    def test_login_with_totp_success(self):
        """Test successful login with TOTP 2FA."""
        auth = create_mock_auth_module(async_mode=False)
        
        # Mock 2FA required scenario
        auth.browser.url = "https://digital.fidelity.com/prgw/digital/login/full-page"
        
        # Mock TOTP secret
        totp_secret = "JBSWY3DPEHPK3PXP"
        
        # Mock successful 2FA completion
        def mock_submit_2fa_code(code, save_device, username):
            auth._set_authenticated(username)
            return True
            
        auth._submit_2fa_code = mock_submit_2fa_code
        
        result = auth.login("testuser", "testpass", totp_secret=totp_secret)
        
        assert result is True
        assert auth.is_authenticated

    def test_login_2fa_required_no_secret(self):
        """Test login when 2FA is required but no TOTP secret provided."""
        auth = create_mock_auth_module(async_mode=False, scenario="2fa_required")
        
        # Mock 2FA required scenario - browser stays on login page
        auth.browser.is_visible = Mock(return_value=True)
        
        with pytest.raises(TwoFactorAuthError, match="Authenticator app code required but TOTP secret not provided"):
            auth.login("testuser", "testpass")

    def test_login_with_sms_code(self):
        """Test completing login with SMS code."""
        auth = create_mock_auth_module(async_mode=False)
        
        # Mock successful SMS code submission
        def mock_submit_2fa_code(code, save_device, username):
            auth._set_authenticated(username or "testuser")
            return True
            
        auth._submit_2fa_code = mock_submit_2fa_code
        
        result = auth.login_with_sms_code("123456")
        
        assert result is True
        assert auth.is_authenticated

    def test_login_with_invalid_sms_code(self):
        """Test login with invalid SMS code."""
        auth = create_mock_auth_module(async_mode=False)
        
        with pytest.raises(TwoFactorAuthError, match="Invalid SMS code"):
            auth.login_with_sms_code("")

    def test_logout(self):
        """Test logout functionality."""
        auth = create_mock_auth_module(async_mode=False)
        
        # Set authenticated state
        auth._set_authenticated("testuser")
        assert auth.is_authenticated
        
        # Logout
        auth.logout()
        
        assert not auth.is_authenticated
        assert auth.username is None

    def test_check_session_valid(self):
        """Test session check with valid session."""
        auth = create_mock_auth_module(async_mode=False)
        
        # Set authenticated state
        auth._set_authenticated("testuser")
        
        # Mock successful navigation to summary page
        auth.browser.goto = Mock()
        auth.browser.url = "https://digital.fidelity.com/ftgw/digital/portfolio/summary"
        
        result = auth.check_session()
        
        assert result is True
        assert auth.is_authenticated

    def test_check_session_expired(self):
        """Test session check with expired session."""
        auth = create_mock_auth_module(async_mode=False)
        
        # Set authenticated state
        auth._set_authenticated("testuser")
        
        # Mock navigation that doesn't reach summary page (session expired)
        auth.browser.goto = Mock()
        auth.browser.url = "https://digital.fidelity.com/prgw/digital/login/full-page"
        
        result = auth.check_session()
        
        assert result is False
        assert not auth.is_authenticated


class TestAsyncAuthModule:
    """Test asynchronous authentication module."""

    @pytest.mark.asyncio
    async def test_login_success_no_2fa(self):
        """Test successful async login without 2FA."""
        auth = create_mock_auth_module(async_mode=True, scenario="login_success")
        
        # Mock successful login (browser will navigate to summary page)
        result = await auth.login("testuser", "testpass")
        
        assert result is True
        assert auth.is_authenticated
        assert auth.username == "testuser"

    @pytest.mark.asyncio
    async def test_login_with_totp_success(self):
        """Test successful async login with TOTP 2FA."""
        auth = create_mock_auth_module(async_mode=True)
        
        # Mock 2FA required scenario
        auth.browser.url = "https://digital.fidelity.com/prgw/digital/login/full-page"
        
        # Mock TOTP secret
        totp_secret = "JBSWY3DPEHPK3PXP"
        
        # Mock successful 2FA completion
        async def mock_submit_2fa_code(code, save_device, username):
            auth._set_authenticated(username)
            return True
            
        auth._submit_2fa_code = mock_submit_2fa_code
        
        result = await auth.login("testuser", "testpass", totp_secret=totp_secret)
        
        assert result is True
        assert auth.is_authenticated

    @pytest.mark.asyncio
    async def test_login_2fa_required_no_secret(self):
        """Test async login when 2FA is required but no TOTP secret provided."""
        auth = create_mock_auth_module(async_mode=True, scenario="2fa_required")
        
        # Mock 2FA required scenario - browser stays on login page
        from unittest.mock import AsyncMock
        auth.browser.is_visible = AsyncMock(return_value=True)
        
        with pytest.raises(TwoFactorAuthError, match="Authenticator app code required but TOTP secret not provided"):
            await auth.login("testuser", "testpass")

    @pytest.mark.asyncio
    async def test_login_with_sms_code(self):
        """Test completing async login with SMS code."""
        auth = create_mock_auth_module(async_mode=True)
        
        # Mock successful SMS code submission
        async def mock_submit_2fa_code(code, save_device, username):
            auth._set_authenticated(username or "testuser")
            return True
            
        auth._submit_2fa_code = mock_submit_2fa_code
        
        result = await auth.login_with_sms_code("123456")
        
        assert result is True
        assert auth.is_authenticated

    @pytest.mark.asyncio
    async def test_logout(self):
        """Test async logout functionality."""
        auth = create_mock_auth_module(async_mode=True)
        
        # Set authenticated state
        auth._set_authenticated("testuser")
        assert auth.is_authenticated
        
        # Logout
        await auth.logout()
        
        assert not auth.is_authenticated
        assert auth.username is None

    @pytest.mark.asyncio
    async def test_check_session_valid(self):
        """Test async session check with valid session."""
        auth = create_mock_auth_module(async_mode=True)
        
        # Set authenticated state
        auth._set_authenticated("testuser")
        
        # Mock successful navigation to summary page
        auth.browser.url = "https://digital.fidelity.com/ftgw/digital/portfolio/summary"
        
        result = await auth.check_session()
        
        assert result is True
        assert auth.is_authenticated

    @pytest.mark.asyncio
    async def test_check_session_expired(self):
        """Test async session check with expired session."""
        auth = create_mock_auth_module(async_mode=True)
        
        # Set authenticated state
        auth._set_authenticated("testuser")
        
        # Mock navigation that doesn't reach summary page (session expired)
        auth.browser.url = "https://digital.fidelity.com/prgw/digital/login/full-page"
        
        result = await auth.check_session()
        
        assert result is False
        assert not auth.is_authenticated
