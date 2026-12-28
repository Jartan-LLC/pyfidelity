"""Unit tests for what login() does on each page Fidelity can show (#150, #202, #205).

Most tests script what the page reader finds, on a mocked browser. The TOTP tests run
login() and submit_2fa() in the locally fetched Camoufox on local markup; they open no
address, and skip when the browser was never fetched (`python -m camoufox fetch`).
"""

import asyncio
import json
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest

from pyfidelity._core.auth import AsyncAuthModule
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.login_page import LoginPage, Reading
from pyfidelity._pages import login, session
from pyfidelity._settings import ClientSettings
from pyfidelity.exceptions import (
    AppNotificationFailedError,
    AppNotificationRequiredError,
    BrowserError,
    BrowserTimeoutError,
    FidelityAPIError,
    InvalidCredentialsError,
    LoginPageChangedError,
    RateLimitedError,
    SessionExpiredError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    TwoFactorRequiredError,
)
from tests import skip_if_camoufox_not_fetched
from tests.test_login_page import fixture_html

pytestmark = [pytest.mark.unit, pytest.mark.auth, pytest.mark.asyncio]

USERNAME = "login-name-sentinel"
PASSWORD = "password-sentinel"  # noqa: S105 -- a marker to search the error for
PAGE_URL = f"{session.BASE_URL}/prgw/digital/signin/retail"
FC_COOKIE = {"name": "FC", "value": "session"}


class LoginRun:
    """An auth module on a mocked browser that shows the given pages in turn.

    Every page has a remember-device box, unticked at first.
    """

    def __init__(self, *pages: LoginPage):
        self.ticked = False
        self.browser = AsyncMock(url=f"{PAGE_URL}?user=private", is_open=False)
        self.browser.start.side_effect = self._start
        self.browser.close.side_effect = self._close
        self.browser.click.side_effect = self._click
        self.browser.is_visible.side_effect = self._is_visible
        self.browser.is_checked.side_effect = self._is_checked
        self.browser.get_cookies.return_value = [FC_COOKIE]
        self.browser.goto.side_effect = self._goto
        self.auth = AsyncAuthModule(self.browser)
        self.wait = AsyncMock(side_effect=[Reading(page) for page in pages])

    async def _start(self, **_options: object) -> None:
        self.browser.is_open = True

    async def _close(self) -> None:
        self.browser.is_open = False

    async def _click(self, selector: str) -> None:
        if selector == login.SAVE_DEVICE_CHECKBOX:
            self.ticked = not self.ticked
        else:
            self.ticked = False  # the next page has a box of its own

    async def _is_visible(self, selector: str) -> bool:
        return selector == login.SAVE_DEVICE_CHECKBOX

    async def _is_checked(self, _selector: str) -> bool:
        return self.ticked

    async def _goto(self, url: str, **_options: object) -> None:
        if url == session.SUMMARY_URL:
            self.browser.url = url

    async def login(self, *, save_device: bool = False) -> None:
        with patch("pyfidelity._core.auth.login_page.wait", self.wait):
            await self.auth.login(USERNAME, PASSWORD, save_device)

    @property
    def clicks(self) -> list[str]:
        """What was clicked after the login button."""
        first, *rest = [c.args[0] for c in self.browser.click.await_args_list]
        assert first == login.LOGIN_BUTTON
        return rest


# Each page's error, what login() clicks on it, and whether the browser stays open.
ROUTES: dict[LoginPage, tuple[type[FidelityAPIError], list[str], bool]] = {
    LoginPage.WRONG_CREDENTIALS: (InvalidCredentialsError, [], False),
    LoginPage.RATE_LIMITED: (RateLimitedError, [], False),
    LoginPage.PUSH_WAITING: (AppNotificationRequiredError, [], True),
    LoginPage.PUSH_OVER: (AppNotificationFailedError, [], True),
    LoginPage.SMS_OFFERED: (SMSCodeRequiredError, [], True),
    LoginPage.SMS_CODE_ENTRY: (SMSCodeRequiredError, [], True),
    LoginPage.TOTP_CODE_ENTRY: (TOTPCodeRequiredError, [], True),
    LoginPage.UNRECOGNISED: (LoginPageChangedError, [], False),
}
TWO_FACTOR_PAGES = [page for page, (_, _, stays_open) in ROUTES.items() if stays_open]
after_a_push_offer = pytest.mark.parametrize("offered", [False, True], ids=["first", "after-push"])


async def test_every_page_has_a_test():
    assert set(ROUTES) | {LoginPage.SIGNED_IN, LoginPage.PUSH_OFFERED} == set(LoginPage)


@after_a_push_offer
@pytest.mark.parametrize("page", ROUTES, ids=lambda page: page.name.lower())
async def test_login_raises_what_the_page_says(page: LoginPage, offered: bool):
    error, clicks, stays_open = ROUTES[page]
    run = LoginRun(*[LoginPage.PUSH_OFFERED] * offered, page)

    with pytest.raises(FidelityAPIError) as excinfo:
        await run.login()

    assert type(excinfo.value) is error
    assert run.clicks == [login.SEND_NOTIFICATION_BUTTON] * offered + clicks
    assert run.browser.is_open is stays_open
    assert run.auth.is_authenticated is False


@pytest.mark.parametrize(
    ("page", "text"),
    [
        (LoginPage.WRONG_CREDENTIALS, "Invalid username or password"),
        (LoginPage.RATE_LIMITED, "Login rate limit exceeded. Please try again later."),
    ],
    ids=["wrong-password", "rate-limit"],
)
async def test_a_refused_login_says_its_reason_once(page: LoginPage, text: str):
    with pytest.raises(FidelityAPIError) as excinfo:
        await LoginRun(page).login()

    assert str(excinfo.value) == text


@after_a_push_offer
async def test_login_checks_the_session_on_the_signed_in_page(offered: bool):
    run = LoginRun(*[LoginPage.PUSH_OFFERED] * offered, LoginPage.SIGNED_IN)

    await run.login()

    assert run.clicks == [login.SEND_NOTIFICATION_BUTTON] * offered
    run.browser.goto.assert_awaited_with(session.SUMMARY_URL, wait_until="domcontentloaded")
    assert run.auth.username == USERNAME
    assert run.browser.is_open


async def test_a_signed_in_page_without_a_valid_session_closes_the_browser():
    run = LoginRun(LoginPage.SIGNED_IN)
    run.browser.get_cookies.return_value = []

    with pytest.raises(SessionExpiredError):
        await run.login()

    assert not run.browser.is_open


async def test_a_push_still_offered_is_a_timeout_and_is_not_sent_again():
    run = LoginRun(LoginPage.PUSH_OFFERED, LoginPage.PUSH_OFFERED)

    with pytest.raises(BrowserTimeoutError, match="may have been sent") as excinfo:
        await run.login()

    assert run.clicks == [login.SEND_NOTIFICATION_BUTTON]
    first_wait, second_wait = run.wait.await_args_list
    assert first_wait.args == (run.browser,)
    browser, no_answer = second_wait.args
    assert browser is run.browser
    # Only the page that was clicked on is no answer yet.
    assert [page for page in LoginPage if no_answer(Reading(page))] == [LoginPage.PUSH_OFFERED]
    assert not run.browser.is_open
    assert "private" not in str(excinfo.value)


async def test_an_unrecognised_page_is_no_2fa_request():
    run = LoginRun(LoginPage.UNRECOGNISED)

    with pytest.raises(LoginPageChangedError) as excinfo:
        await run.login()

    error = excinfo.value
    assert not isinstance(error, TwoFactorRequiredError)
    assert not run.browser.is_open
    assert "a page pyfidelity doesn't know" in str(error)
    assert "normal browser" in str(error)
    assert PAGE_URL in str(error)
    assert error.context["url"] == PAGE_URL
    shown = f"{error} {error.context}"
    assert [s for s in (USERNAME, PASSWORD, "?", "private") if s in shown] == []


async def test_a_look_that_fails_closes_the_browser():
    run = LoginRun()
    run.wait.side_effect = BrowserError("The browser closed")

    with pytest.raises(BrowserError, match="The browser closed"):
        await run.login()

    assert not run.browser.is_open


async def test_the_box_is_ticked_before_the_notification_is_sent():
    run = LoginRun(LoginPage.PUSH_OFFERED, LoginPage.PUSH_WAITING)

    with pytest.raises(AppNotificationRequiredError):
        await run.login(save_device=True)

    # The page after the notification has a box of its own.
    assert run.clicks == [
        login.SAVE_DEVICE_CHECKBOX,
        login.SEND_NOTIFICATION_BUTTON,
        login.SAVE_DEVICE_CHECKBOX,
    ]


@pytest.mark.parametrize("page", ROUTES, ids=lambda page: page.name.lower())
async def test_the_box_is_ticked_on_2fa_pages_only(page: LoginPage):
    error, clicks, _ = ROUTES[page]
    run = LoginRun(page)

    with pytest.raises(error):
        await run.login(save_device=True)

    ticks = [login.SAVE_DEVICE_CHECKBOX] if page in TWO_FACTOR_PAGES else []
    assert run.clicks == ticks + clicks


# --- The TOTP page, in a real browser ---


def login_form(next_page: str) -> str:
    """A login form whose button shows `next_page`, as Fidelity's does without a new address."""
    # "</" would end the script element early.
    markup = json.dumps(next_page).replace("</", "<\\/")
    return f"""
<div id="page">
  <input id="dom-username-input"><input id="dom-pswd-input" type="password">
  <button type="button" onclick="logIn()">Log in</button>
</div>
<script>
function logIn() {{ document.getElementById("page").innerHTML = {markup}; }}
</script>
"""


@pytest.fixture
def no_pauses() -> Iterator[None]:
    """Skip the browser manager's pacing pauses, which no local page needs."""
    with patch("pyfidelity._core.browser.asyncio", Mock(wraps=asyncio, sleep=AsyncMock())):
        yield


@pytest.mark.parametrize("fixture", ["totp-five-x", "totp-six-x"])
@pytest.mark.usefixtures("no_pauses")
async def test_a_totp_login_types_the_code_into_the_input_it_found(fixture: str):
    """Only opening an address and the session check are replaced.

    The page doesn't answer the code; whole logins are in tests/test_two_factor_paths.py.
    """
    browser = AsyncBrowserManager(
        ClientSettings(page_load_timeout_ms=3000, element_timeout_ms=5000)
    )
    auth = AsyncAuthModule(browser)

    async def goto(url: str, **_options: Any) -> None:
        assert browser.context is not None
        assert browser.page is not None
        await browser.context.set_offline(True)
        if url == login.LOGIN_URL:
            await browser.page.set_content(login_form(fixture_html(fixture)))

    try:
        with (
            patch.object(browser, "goto", goto),
            patch.object(auth, "_check_session", AsyncMock()) as check_session,
        ):
            try:
                with pytest.raises(TOTPCodeRequiredError):
                    await auth.login(USERNAME, PASSWORD)
            except BrowserError as e:
                skip_if_camoufox_not_fetched(e)
                raise
            assert browser.is_open
            check_session.assert_not_awaited()

            with pytest.raises(BrowserTimeoutError, match="didn't answer the 2FA code"):
                await auth.submit_2fa("271828")

            assert browser.page is not None
            code_input = browser.page.locator("#security-code")
            assert await code_input.input_value() == "271828"
            check_session.assert_not_awaited()
    finally:
        await browser.close()
