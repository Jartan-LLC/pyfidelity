"""
Authentication integration tests.

This test file MUST run first to establish authenticated sessions for
async clients that will be used by all other integration tests.
"""

import asyncio

import pyotp
import pytest

from pyfidelity import (
    AppNotificationRequiredError,
    AuthenticationError,
    FidelityAsyncClient,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
)
from tests.integration.conftest import SESSION_PATH
from tests.integration.credentials import get_credentials


@pytest.mark.integration
@pytest.mark.auth
@pytest.mark.asyncio
async def test_establish_async_authentication_session(request):  # noqa: PLR0912 -- a branch per 2FA prompt
    """
    Establish authenticated async session using shared session management.

    This test establishes the shared session that will be used by all
    integration tests. Must run before other tests.
    """
    # Get auth method from pytest command line
    auth_method = request.config.getoption("--auth-method")

    # Skip test if session restore mode is selected
    if auth_method == "session-restore":
        pytest.skip("Skipping session establishment in session-restore mode")

    # Get headless mode from pytest command line
    headless_str = request.config.getoption("--headless")
    headless = headless_str.lower() == "true"

    # === AUTHENTICATION ===

    # Try session restoration first
    try:
        async with FidelityAsyncClient(headless=headless, session_file_path=SESSION_PATH) as client:
            if await client.load_session():
                return
    except AuthenticationError as e:
        # Session validation or state errors are now part of AuthenticationError
        if e.context.get("session_validation_error") or e.context.get("session_state_error"):
            pass  # Expected - proceed to login
        else:
            raise  # Unexpected auth error

    # Get credentials
    credentials = get_credentials()
    if not credentials:
        pytest.exit("No Fidelity credentials available and session restore failed")

    # Then proceed to normal login procedure
    async with FidelityAsyncClient(headless=headless, session_file_path=SESSION_PATH) as client:
        try:
            success = await client.login(
                credentials.username, credentials.password, save_session=True
            )
        except AppNotificationRequiredError:
            await asyncio.to_thread(
                input, "Please accept the app notification and press Enter to continue..."
            )
            try:
                success = await client.confirm_2fa(save_session=True)
                if not success:
                    raise AuthenticationError("Async login with Notif 2FA failed")
            except SMSCodeRequiredError:
                code = (await asyncio.to_thread(input, "Enter SMS code: ")).strip()
                success = await client.submit_2fa(code, save_device=True, save_session=True)
                if not success:
                    raise AuthenticationError("Async login with Notif & SMS 2FA failed") from None
        except SMSCodeRequiredError:
            sms_code = (await asyncio.to_thread(input, "Enter SMS code: ")).strip()
            success = await client.submit_2fa(sms_code, save_device=True, save_session=True)
            if not success:
                raise AuthenticationError("Async login with SMS 2FA failed") from None
        except TOTPCodeRequiredError:
            # Generate TOTP code from credentials secret. If not available, raise error
            if not credentials.totp_secret:
                raise AuthenticationError("TOTP secret not available for TOTP 2FA") from None
            totp = pyotp.TOTP(credentials.totp_secret)
            totp_code = totp.now()
            success = await client.submit_2fa(totp_code, save_device=True, save_session=True)
            if not success:
                raise AuthenticationError("Async login with TOTP 2FA failed") from None
        except AuthenticationError as e:
            # Check if it's a rate limit error
            if e.context.get("rate_limited"):
                pytest.exit("Authentication ratelimited - stopping all tests")
            else:
                raise  # Re-raise other authentication errors


@pytest.mark.integration
@pytest.mark.auth
@pytest.mark.asyncio
async def test_verify_async_session_restoration(client: FidelityAsyncClient):
    """
    Verify async client can restore and use the shared session.

    This test verifies that the async client can successfully restore and use
    the shared session created by the previous authentication test.
    """

    await client.validate_session()
