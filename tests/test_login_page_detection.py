"""Unit tests for how login() and validate_session() read the page Fidelity shows.

They tell a login page as session.is_login_url() does, by the URL's path, so a query
that names login does not make a page a login page. login() tells a refused password
from a refused device by the page's error. The browser is mocked.
"""

from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity._pages import login, session
from pyfidelity.core.auth import AsyncAuthModule
from pyfidelity.exceptions import (
    AuthenticationError,
    InvalidCredentialsError,
    RateLimitedError,
    SessionExpiredError,
    TwoFactorRequiredError,
    url_without_query,
)

pytestmark = [pytest.mark.unit, pytest.mark.auth]

SUMMARY_NAMING_LOGIN = f"{session.SUMMARY_URL}?next=/login"
SIGNIN_URL = "https://digital.fidelity.com/prgw/digital/signin/retail"
FC_COOKIE = {"name": "FC", "value": "session"}


def signed_in_auth(url: str) -> AsyncAuthModule:
    """An auth module that validated a session before, whose browser lands on `url`."""
    browser = Mock(url=url, goto=AsyncMock(), get_cookies=AsyncMock(return_value=[FC_COOKIE]))
    auth = AsyncAuthModule(browser)
    auth._session_data.is_authenticated = True
    return auth


@pytest.mark.parametrize(
    "url",
    [
        f"{login.LOGIN_URL}?AuthRedUrl={session.SUMMARY_URL}",
        SIGNIN_URL,
    ],
)
@pytest.mark.asyncio
async def test_validate_session_raises_on_a_login_page(url: str):
    auth = signed_in_auth(url)

    with pytest.raises(SessionExpiredError) as excinfo:
        await auth.validate_session()

    assert excinfo.value.context == {
        "reason": "redirected_to_login",
        "url": url_without_query(url),
    }
    assert not auth.is_authenticated


@pytest.mark.asyncio
async def test_validate_session_passes_a_page_whose_query_names_login():
    auth = signed_in_auth(SUMMARY_NAMING_LOGIN)

    assert await auth.validate_session()
    assert auth.is_authenticated


@pytest.mark.asyncio
async def test_handle_2fa_skips_2fa_on_the_summary_page_whose_query_names_login():
    browser = Mock(url=SUMMARY_NAMING_LOGIN, wait_for_selector=AsyncMock())

    assert await AsyncAuthModule(browser)._handle_2fa(save_device=False)
    browser.wait_for_selector.assert_not_awaited()


@pytest.mark.parametrize(
    "url",
    [
        f"{login.LOGIN_URL}?AuthRedUrl={session.SUMMARY_URL}",
        f"{SIGNIN_URL}?AuthRedUrl={session.SUMMARY_URL}",
    ],
)
@pytest.mark.asyncio
async def test_handle_2fa_looks_for_2fa_on_a_login_page_naming_the_summary(url: str):
    browser = Mock(
        url=url,
        wait_for_selector=AsyncMock(),
        is_visible=AsyncMock(return_value=False),
    )

    with pytest.raises(TwoFactorRequiredError):
        await AsyncAuthModule(browser)._handle_2fa(save_device=False)
    browser.wait_for_selector.assert_awaited_once()


@pytest.mark.parametrize(
    ("shown", "error_class", "text"),
    [
        (login.INVALID_CREDENTIALS, InvalidCredentialsError, "Invalid username or password"),
        (
            login.RATE_LIMIT_ERROR,
            RateLimitedError,
            "Login rate limit exceeded. Please try again later.",
        ),
    ],
    ids=["wrong-password", "rate-limit"],
)
@pytest.mark.asyncio
async def test_login_raises_what_fidelity_answered(
    shown: str, error_class: type[AuthenticationError], text: str
):
    async def select(selector: str) -> object | None:
        return object() if selector == shown else None

    browser = AsyncMock(url=login.LOGIN_URL)
    browser.select.side_effect = select

    with pytest.raises(error_class) as excinfo:
        await AsyncAuthModule(browser).login("user", "password")

    # The reason is said once.
    assert str(excinfo.value) == text
    browser.close.assert_awaited_once()
