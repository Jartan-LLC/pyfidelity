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


async def _restore_session(headless: bool) -> bool:
    """Whether the saved session loads; False when it is missing or no longer valid."""
    try:
        async with FidelityAsyncClient(headless=headless, session_file_path=SESSION_PATH) as client:
            return await client.load_session()
    except AuthenticationError as e:
        # Session validation or state errors are now part of AuthenticationError
        if e.context.get("session_validation_error") or e.context.get("session_state_error"):
            return False  # Expected - proceed to login
        raise  # Unexpected auth error


async def _submit_sms_code(client: FidelityAsyncClient, failure: str) -> None:
    """Prompt for the SMS code and submit it, raising failure if it is refused."""
    code = (await asyncio.to_thread(input, "Enter SMS code: ")).strip()
    success = await client.submit_2fa(code, save_device=True, save_session=True)
    if not success:
        raise AuthenticationError(failure) from None


async def _confirm_app_notification(client: FidelityAsyncClient) -> None:
    """Wait for the app notification to be accepted, falling back to SMS if asked."""
    await asyncio.to_thread(
        input, "Please accept the app notification and press Enter to continue..."
    )
    try:
        success = await client.confirm_2fa(save_session=True)
        if not success:
            raise AuthenticationError("Async login with Notif 2FA failed")
    except SMSCodeRequiredError:
        await _submit_sms_code(client, "Async login with Notif & SMS 2FA failed")


async def _submit_totp_code(client: FidelityAsyncClient, totp_secret: str | None) -> None:
    """Generate the TOTP code from the secret and submit it."""
    if not totp_secret:
        raise AuthenticationError("TOTP secret not available for TOTP 2FA") from None
    totp_code = pyotp.TOTP(totp_secret).now()
    success = await client.submit_2fa(totp_code, save_device=True, save_session=True)
    if not success:
        raise AuthenticationError("Async login with TOTP 2FA failed") from None


@pytest.mark.integration
@pytest.mark.auth
@pytest.mark.asyncio
async def test_establish_async_authentication_session(request: pytest.FixtureRequest):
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
    headless = request.config.getoption("--headless") == "true"

    # === AUTHENTICATION ===

    # Try session restoration first
    if await _restore_session(headless):
        return

    # Get credentials
    credentials = get_credentials()
    if not credentials:
        pytest.exit("No Fidelity credentials available and session restore failed")

    # Then proceed to normal login procedure
    async with FidelityAsyncClient(headless=headless, session_file_path=SESSION_PATH) as client:
        try:
            await client.login(credentials.username, credentials.password, save_session=True)
        except AppNotificationRequiredError:
            await _confirm_app_notification(client)
        except SMSCodeRequiredError:
            await _submit_sms_code(client, "Async login with SMS 2FA failed")
        except TOTPCodeRequiredError:
            await _submit_totp_code(client, credentials.totp_secret)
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
