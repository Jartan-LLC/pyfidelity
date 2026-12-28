"""Unit tests for how login() and validate_session() read the page Fidelity shows.

They tell a login page as session.is_login_url() does, by the URL's path, so a query
that names login does not make a page a login page. An ended session is an answer from
validate_session() and an error from a login. login() tells a refused password
from a refused device by the page's error. The browser is mocked.
"""

import logging
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity import FidelityAsyncClient
from pyfidelity._core.auth import AsyncAuthModule
from pyfidelity._pages import login, session
from pyfidelity._redaction import url_without_query
from pyfidelity.exceptions import (
    AuthenticationError,
    BrowserError,
    FidelityAPIError,
    InvalidCredentialsError,
    RateLimitedError,
    SessionExpiredError,
    TwoFactorRequiredError,
)

pytestmark = [pytest.mark.unit, pytest.mark.auth]

SUMMARY_NAMING_LOGIN = f"{session.SUMMARY_URL}?next=/login"
SIGNIN_URL = "https://digital.fidelity.com/prgw/digital/signin/retail"
FC_COOKIE = {"name": "FC", "value": "session"}


def signed_in_auth(url: str) -> AsyncAuthModule:
    """An auth module that validated a session before, whose browser lands on `url`."""
    browser = Mock(url=url, goto=AsyncMock(), get_cookies=AsyncMock(return_value=[FC_COOKIE]))
    auth = AsyncAuthModule(browser)
    auth._logged_in = True
    return auth


def warnings_of_pyfidelity(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """What pyfidelity logged at WARNING or above."""
    return [
        record
        for record in caplog.records
        if record.name.startswith("pyfidelity") and record.levelno >= logging.WARNING
    ]


LOGIN_PAGES = [f"{login.LOGIN_URL}?AuthRedUrl={session.SUMMARY_URL}", SIGNIN_URL]


@pytest.mark.parametrize(
    ("url", "cookies"),
    [
        *((url, [FC_COOKIE]) for url in LOGIN_PAGES),
        (session.SUMMARY_URL, []),
        (session.SUMMARY_URL, [{"name": "FC", "value": ""}]),
    ],
    ids=["login-page", "signin-page", "missing-cookie", "empty-cookie"],
)
@pytest.mark.asyncio
async def test_validate_session_says_no_to_an_ended_session(
    url: str, cookies: list[dict[str, str]], caplog: pytest.LogCaptureFixture
):
    auth = signed_in_auth(url)
    auth.browser.get_cookies = AsyncMock(return_value=cookies)
    auth.browser.close = close = AsyncMock()

    assert await auth.validate_session() is False

    assert not auth.is_authenticated
    assert warnings_of_pyfidelity(caplog) == []
    # The page stays open: a caller can log in again or look at it.
    close.assert_not_called()


@pytest.mark.asyncio
async def test_validate_session_says_no_when_no_browser_is_open(
    caplog: pytest.LogCaptureFixture,
):
    """As on a new client, and after load_session() found no session."""
    client = FidelityAsyncClient()
    client._auth._logged_in = True

    assert await client.validate_session() is False

    assert not client.is_authenticated
    assert warnings_of_pyfidelity(caplog) == []


@pytest.mark.parametrize(
    ("failure", "raised"),
    [
        (BrowserError("page crashed"), BrowserError),
        (AuthenticationError("refused"), AuthenticationError),
        (RuntimeError("boom"), AuthenticationError),
    ],
)
@pytest.mark.asyncio
async def test_validate_session_raises_when_the_page_fails_and_keeps_the_login(
    failure: Exception, raised: type[FidelityAPIError]
):
    """A page that fails to load says nothing about the session."""
    auth = signed_in_auth(session.SUMMARY_URL)
    auth.browser.goto = AsyncMock(side_effect=failure)

    with pytest.raises(raised) as excinfo:
        await auth.validate_session()

    assert not isinstance(excinfo.value, SessionExpiredError)
    assert auth.is_authenticated


type Cookies = list[dict[str, str]]
NO_COOKIES: Cookies = []


@pytest.mark.parametrize(
    ("refusal", "context"),
    [
        (
            (LOGIN_PAGES[0], [FC_COOKIE]),
            {"reason": "redirected_to_login", "url": url_without_query(LOGIN_PAGES[0])},
        ),
        ((session.SUMMARY_URL, NO_COOKIES), {"reason": "invalid_cookie"}),
    ],
    ids=["login-page", "missing-cookie"],
)
@pytest.mark.parametrize(
    ("method", "args"),
    [("login", ("user", "password")), ("confirm_2fa", ()), ("submit_2fa", ("123456",))],
)
@pytest.mark.asyncio
async def test_a_login_whose_session_is_refused_raises_and_saves_nothing(
    method: str,
    args: tuple[str, ...],
    refusal: tuple[str, Cookies],
    context: dict[str, str],
    tmp_path: Path,
):
    """Right after a login, no usable session is a failure, not an answer."""
    landing, cookies = refusal
    browser = AsyncMock(url=session.SUMMARY_URL)
    browser.select.return_value = None
    browser.is_visible.return_value = False
    browser.get_cookies.return_value = cookies

    async def goto(url: str, **_options: object) -> None:
        # Only the session check opens the summary page by its address.
        if url == session.SUMMARY_URL:
            browser.url = landing

    browser.goto.side_effect = goto
    session_file = tmp_path / "session.json"
    client = FidelityAsyncClient(session_file_path=session_file)
    client._browser = browser
    client._auth = AsyncAuthModule(browser)

    with pytest.raises(SessionExpiredError) as excinfo:
        await getattr(client, method)(*args)

    assert excinfo.value.context == context
    assert not client.is_authenticated
    assert not session_file.exists()


@pytest.mark.asyncio
async def test_validate_session_passes_a_page_whose_query_names_login():
    auth = signed_in_auth(SUMMARY_NAMING_LOGIN)

    assert await auth.validate_session() is True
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

    browser = AsyncMock(url=login.LOGIN_URL, is_open=False)

    async def start(**_options: object) -> None:
        browser.is_open = True

    browser.start.side_effect = start
    browser.select.side_effect = select

    with pytest.raises(error_class) as excinfo:
        await AsyncAuthModule(browser).login("user", "password")

    # The reason is said once.
    assert str(excinfo.value) == text
    browser.close.assert_awaited_once()
