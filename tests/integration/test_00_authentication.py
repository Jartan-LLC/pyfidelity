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
    RateLimitedError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    TwoFactorRequiredError,
)
from tests.integration.conftest import SESSION_PATH
from tests.integration.credentials import get_credentials

pytestmark = pytest.mark.integration


async def _restore_session(headless: bool) -> bool:
    """Whether the saved session loads; False when it is missing or no longer valid."""
    async with FidelityAsyncClient(headless=headless, session_file_path=SESSION_PATH) as client:
        return await client.load_session()


async def _finish_by_sms(client: FidelityAsyncClient) -> None:
    """Ask for an SMS code, prompt for it and submit it."""
    if await client.request_sms_code():
        code = (await asyncio.to_thread(input, "Enter SMS code: ")).strip()
        await client.submit_2fa(code)
    else:  # approved after all: no text was sent
        await client.confirm_2fa()


async def _confirm_app_notification(client: FidelityAsyncClient) -> None:
    """Wait for the app notification to be approved; ask for an SMS code if it isn't."""
    # The operator's cue: confirm_2fa() waits without a word.
    print("Approve the notification on your phone (up to 2 minutes)...")  # noqa: T201
    try:
        await client.confirm_2fa()
    except TwoFactorRequiredError:
        await _finish_by_sms(client)


async def _submit_totp_code(client: FidelityAsyncClient, totp_secret: str | None) -> None:
    """Generate the TOTP code from the secret and submit it."""
    if not totp_secret:
        raise AuthenticationError("TOTP secret not available for TOTP 2FA") from None
    totp_code = pyotp.TOTP(totp_secret).now()
    await client.submit_2fa(totp_code)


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
            await client.login(credentials.username, credentials.password)
        except AppNotificationRequiredError:
            await _confirm_app_notification(client)
        except SMSCodeRequiredError:
            await _finish_by_sms(client)
        except TOTPCodeRequiredError:
            await _submit_totp_code(client, credentials.totp_secret)
        except RateLimitedError:
            pytest.exit("Authentication ratelimited - stopping all tests")


@pytest.mark.auth
@pytest.mark.asyncio
async def test_verify_async_session_restoration(client: FidelityAsyncClient):
    """
    Verify async client can restore and use the shared session.

    This test verifies that the async client can successfully restore and use
    the shared session created by the previous authentication test.
    """

    assert await client.validate_session()
