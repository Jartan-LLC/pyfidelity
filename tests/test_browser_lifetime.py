"""Unit tests for when a client has a browser, and which device a login presents (#146).

One login() or load_session() must work whatever browser an earlier call left open: after an
expiry, a failed or abandoned 2FA, on a live session and after a crash. The client, the auth
module and the browser manager are real, so the manager's refusal of a second start is live;
only Playwright's start and Camoufox's launch are faked. The last tests restart a real
Camoufox, without network.
"""

import asyncio
import copy
import dataclasses
import json
import logging
import os
import signal
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from playwright.async_api import Error as PlaywrightError

from pyfidelity import (
    AppNotificationRequiredError,
    AuthenticationError,
    BrowserError,
    FidelityAPIError,
    FidelityAsyncClient,
    InvalidCredentialsError,
    RateLimitedError,
    SessionExpiredError,
    SessionStateError,
    SMSCodeRequiredError,
    TwoFactorCodeRejectedError,
    ValidationError,
)
from pyfidelity._pages import login, session
from tests import skip_if_camoufox_not_fetched

pytestmark = [pytest.mark.unit, pytest.mark.auth, pytest.mark.asyncio]

NOW = time.time()


def cookie(name: str, expires: float) -> dict[str, Any]:
    return {"name": name, "value": "v", "domain": ".example.test", "path": "/", "expires": expires}


FC_COOKIE = cookie("FC", -1)
SESSION_COOKIE = cookie("visit", -1)
EXPIRED_COOKIE = cookie("old", NOW - 1e6)
BROWSER_COOKIE = cookie("device", NOW + 1e6)
FILE_COOKIE = cookie("device-in-file", NOW + 1e6)
ORIGINS = [{"origin": "https://example.test", "localStorage": [{"name": "k", "value": "v"}]}]
FILE_FINGERPRINT = {"device": "in the file"}


class FakeBrowser:
    """One launched browser, which is also its only context and its only page."""

    def __init__(self, fidelity: "Fidelity", fingerprint: dict[str, Any]):
        self.fidelity = fidelity
        self.fingerprint = fingerprint
        self.launched_with: dict[str, Any] | None = None
        self.state: dict[str, Any] = {"cookies": [], "origins": []}
        self.running = True
        self.crashed = False
        self.url = "about:blank"
        self.shown: set[str] = set()
        self.typed = ""
        self.keyboard = Mock(type=AsyncMock())
        self.wait_for_load_state = AsyncMock()
        self.wait_for_selector = AsyncMock()
        self.fill = AsyncMock()

    def crash(self) -> None:
        self.running = False
        self.crashed = True

    def _require_alive(self) -> None:
        if not self.running:
            raise PlaywrightError("Target page, context or browser has been closed")

    async def new_context(self, *, storage_state: dict[str, Any] | None, **_: object) -> Any:
        self.launched_with = copy.deepcopy(storage_state)
        if storage_state is not None:
            self.state = copy.deepcopy(storage_state)
        return self

    async def new_page(self) -> Any:
        return self

    async def goto(self, url: str, **_: object) -> None:
        self._require_alive()
        await self.fidelity.on_load(url)
        has_session = FC_COOKIE in self.state["cookies"] and self.fidelity.accepts
        self.url = login.LOGIN_URL if "/ftgw/" in url and not has_session else url

    async def click(self, selector: str, **_: object) -> None:
        self._require_alive()
        if selector == login.LOGIN_BUTTON:
            self.fidelity.logins += 1
            self.shown = set(self.fidelity.shows)
            if not self.shown:
                self.url = session.SUMMARY_URL
                self.state["cookies"].append(FC_COOKIE)
        elif selector == login.SEND_NOTIFICATION_BUTTON:
            self.shown = {login.NOTIFICATION_SENT_HEADER}

    async def is_visible(self, selector: str) -> bool:
        self._require_alive()
        return selector in self.shown

    async def cookies(self) -> list[dict[str, Any]]:
        self._require_alive()
        return self.state["cookies"]

    async def storage_state(self) -> dict[str, Any]:
        self._require_alive()
        return copy.deepcopy(self.state)

    async def close(self) -> None:
        await self.fidelity.on_close()
        self.running = False


class Fidelity:
    """Fidelity's site and the machine the browsers run on."""

    def __init__(self) -> None:
        self.browsers: list[FakeBrowser] = []
        self.logins = 0
        self.accepts = True
        # What the page shows after the credentials; nothing is a login without 2FA.
        self.shows: set[str] = set()
        self.launch_error: Exception | None = None
        self.on_launch = AsyncMock()
        self.on_load = AsyncMock()
        self.on_close = AsyncMock()

    @property
    def running(self) -> list[FakeBrowser]:
        return [browser for browser in self.browsers if browser.running]

    @property
    def browser(self) -> FakeBrowser:
        """The one browser running."""
        (browser,) = self.running
        return browser

    def playwright(self) -> Mock:
        """What async_playwright() returns; stopping it ends the browsers it launched."""
        driver = Mock(launched=[])

        async def stop() -> None:
            for browser in driver.launched:
                browser.running = False

        driver.stop = stop
        return Mock(start=AsyncMock(return_value=driver))

    async def launch(self, driver: Mock, *, fingerprint: dict[str, Any], **_: object) -> Any:
        await self.on_launch()
        if self.launch_error is not None:
            raise self.launch_error
        browser = FakeBrowser(self, fingerprint)
        driver.launched.append(browser)
        self.browsers.append(browser)
        return browser


@pytest.fixture
def fidelity() -> Iterator[Fidelity]:
    site = Fidelity()
    generated = ({"device": f"new {n}"} for n in range(1, 100))
    with (
        patch("pyfidelity._core.browser.async_playwright", site.playwright),
        patch("pyfidelity._core.browser.AsyncNewBrowser", site.launch),
        patch("pyfidelity._core.browser.require_fetched_browser"),
        patch("pyfidelity._core.browser.generate_fingerprint", Mock(side_effect=generated)),
        patch("pyfidelity._core.browser.asyncio.sleep", AsyncMock()),
    ):
        yield site


def write_file(path: Path) -> None:
    """A usable session file of another device than any browser here is."""
    state = {"cookies": [FILE_COOKIE, FC_COOKIE], "origins": ORIGINS}
    metadata = {"camoufox_fingerprint": FILE_FINGERPRINT}
    path.write_text(
        json.dumps({"username": "in-file", "browser_state": state, "metadata": metadata})
    )


def cookies_in(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text())["browser_state"]["cookies"]


def pyfidelity_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("pyfidelity") and record.levelno == logging.WARNING
    ]


# --- The states a client can be in with a browser open ---


async def on_a_live_session(client: FidelityAsyncClient, fidelity: Fidelity) -> None:
    await client.login("user", "password", save_session=False)


async def after_an_expiry_validate_session_found(
    client: FidelityAsyncClient, fidelity: Fidelity
) -> None:
    await on_a_live_session(client, fidelity)
    fidelity.accepts = False
    assert await client.validate_session() is False
    fidelity.accepts = True


async def after_an_expiry_a_data_call_found(
    client: FidelityAsyncClient, fidelity: Fidelity
) -> None:
    await on_a_live_session(client, fidelity)
    fidelity.accepts = False
    with pytest.raises(SessionExpiredError):
        await client.get_positions()
    fidelity.accepts = True


async def after_an_abandoned_2fa(client: FidelityAsyncClient, fidelity: Fidelity) -> None:
    fidelity.shows = {login.SEND_NOTIFICATION_BUTTON}
    with pytest.raises(AppNotificationRequiredError):
        await client.login("user", "password", save_session=False)
    fidelity.shows = set()


async def after_a_failed_2fa(client: FidelityAsyncClient, fidelity: Fidelity) -> None:
    fidelity.shows = {login.CODE_INPUT, login.SMS_CODE_PROMPT}
    with pytest.raises(SMSCodeRequiredError):
        await client.login("user", "password", save_session=False)
    fidelity.browser.shown.add(login.CODE_REJECTED)
    # The page still shows the mark when the wait for an answer ends.
    client._browser.settings = dataclasses.replace(client._browser.settings, page_load_timeout_ms=1)
    with pytest.raises(TwoFactorCodeRejectedError):
        await client.submit_2fa("000000", save_session=False)
    fidelity.shows = set()


async def after_a_2fa_that_ended(client: FidelityAsyncClient, fidelity: Fidelity) -> None:
    """The code was right, but the session it gave was refused: no browser is left."""
    fidelity.shows = {login.CODE_INPUT, login.SMS_CODE_PROMPT}
    with pytest.raises(SMSCodeRequiredError):
        await client.login("user", "password", save_session=False)
    fidelity.browser.url = session.SUMMARY_URL
    with pytest.raises(SessionExpiredError):
        await client.submit_2fa("123456", save_session=False)
    assert fidelity.running == []
    fidelity.shows = set()


async def after_a_crash(client: FidelityAsyncClient, fidelity: Fidelity) -> None:
    await on_a_live_session(client, fidelity)
    fidelity.browser.crash()


Reach = Callable[[FidelityAsyncClient, Fidelity], Awaitable[None]]
OPEN_BROWSER: list[Reach] = [
    on_a_live_session,
    after_an_expiry_validate_session_found,
    after_an_expiry_a_data_call_found,
    after_an_abandoned_2fa,
    after_a_failed_2fa,
]


def by_name(function: Callable[..., object]) -> str:
    return function.__name__


each_open_browser = pytest.mark.parametrize("reach", OPEN_BROWSER, ids=by_name)
with_and_without_a_file = pytest.mark.parametrize("has_file", [True, False], ids=["file", "none"])


def client_for(path: Path, has_file: bool) -> FidelityAsyncClient:
    if has_file:
        write_file(path)
    return FidelityAsyncClient(session_file_path=path if has_file else None)


# --- login() ---


@with_and_without_a_file
@pytest.mark.parametrize(
    "reach", [*OPEN_BROWSER, after_a_crash, after_a_2fa_that_ended], ids=by_name
)
async def test_one_login_works_whatever_browser_is_open(
    reach: Reach, has_file: bool, fidelity: Fidelity, tmp_path: Path
):
    client = client_for(tmp_path / "session.json", has_file)
    await reach(client, fidelity)
    logins, old = fidelity.logins, fidelity.browsers[-1]

    await client.login("user", "password")

    assert fidelity.logins == logins + 1
    assert client.is_authenticated
    assert client.username == "user"
    assert fidelity.browser is not old


@with_and_without_a_file
@each_open_browser
async def test_a_login_presents_the_open_browsers_device(
    reach: Reach, has_file: bool, fidelity: Fidelity, tmp_path: Path
):
    """It is the device Fidelity saw last. The file's is older, and never mixed in."""
    client = client_for(tmp_path / "session.json", has_file)
    await reach(client, fidelity)
    old = fidelity.browser
    fingerprint = {"device": "in the browser"}
    client._browser.fingerprint = fingerprint
    old.state = {
        "cookies": [BROWSER_COOKIE, SESSION_COOKIE, EXPIRED_COOKIE, FC_COOKIE],
        "origins": ORIGINS,
    }

    await client.login("user", "password")

    assert fidelity.browser.launched_with == {"cookies": [BROWSER_COOKIE], "origins": ORIGINS}
    assert fidelity.browser.fingerprint == fingerprint


@with_and_without_a_file
async def test_after_a_crash_a_login_presents_the_files_device_or_a_new_one(
    has_file: bool, fidelity: Fidelity, tmp_path: Path
):
    client = client_for(tmp_path / "session.json", has_file)
    await after_a_crash(client, fidelity)
    crashed = fidelity.browsers[-1]
    client._browser.fingerprint = {"device": "in the browser"}

    await client.login("user", "password")

    if has_file:
        assert fidelity.browser.launched_with == {"cookies": [FILE_COOKIE], "origins": ORIGINS}
        assert fidelity.browser.fingerprint == FILE_FINGERPRINT
    else:
        assert fidelity.browser.launched_with is None
        assert fidelity.browser.fingerprint["device"].startswith("new ")
        assert fidelity.browser.fingerprint != crashed.fingerprint


@pytest.mark.parametrize("credentials", [("", "password"), ("user", " ")], ids=["name", "password"])
async def test_refused_input_changes_nothing(
    credentials: tuple[str, str], fidelity: Fidelity, tmp_path: Path
):
    session_file = tmp_path / "session.json"
    client = client_for(session_file, has_file=True)
    assert await client.load_session()
    browser = fidelity.browser
    browser.state["cookies"].append(BROWSER_COOKIE)
    before = session_file.read_text()

    with pytest.raises(ValidationError):
        await client.login(*credentials)

    assert client.is_authenticated
    assert client.username == "in-file"
    assert fidelity.browsers == [browser]
    assert browser.running
    assert session_file.read_text() == before


@pytest.mark.parametrize("fails", [False, True], ids=["login-succeeds", "login-fails"])
async def test_a_kept_session_is_saved_before_the_new_login_starts(
    fails: bool, fidelity: Fidelity, tmp_path: Path
):
    """Fidelity rotates cookies during a visit; a login that fails must not lose them."""
    session_file = tmp_path / "session.json"
    client = client_for(session_file, has_file=True)
    assert await client.load_session()
    fidelity.browser.state["cookies"] = [BROWSER_COOKIE, FC_COOKIE]
    at_launch: list[object] = []
    fidelity.on_launch.side_effect = lambda: at_launch.append(cookies_in(session_file))
    fidelity.shows = {login.INVALID_CREDENTIALS} if fails else set()

    if fails:
        with pytest.raises(InvalidCredentialsError):
            await client.login("user", "password")
    else:
        await client.login("user", "password", save_session=False)

    assert at_launch == [[BROWSER_COOKIE, FC_COOKIE]]
    assert cookies_in(session_file) == [BROWSER_COOKIE, FC_COOKIE]


async def not_kept(client: FidelityAsyncClient, fidelity: Fidelity) -> None:
    await on_a_live_session(client, fidelity)


async def kept_and_cleared(client: FidelityAsyncClient, fidelity: Fidelity) -> None:
    assert await client.load_session()
    await client.clear_session()


async def kept_and_expired(client: FidelityAsyncClient, fidelity: Fidelity) -> None:
    assert await client.load_session()
    fidelity.accepts = False
    assert await client.validate_session() is False
    fidelity.accepts = True


async def kept_and_expired_by_a_data_call(client: FidelityAsyncClient, fidelity: Fidelity) -> None:
    assert await client.load_session()
    fidelity.accepts = False
    with pytest.raises(SessionExpiredError):
        await client.get_positions()
    fidelity.accepts = True


ENDED_OR_NOT_KEPT = [not_kept, kept_and_cleared, kept_and_expired, kept_and_expired_by_a_data_call]


@pytest.mark.parametrize("reach", ENDED_OR_NOT_KEPT, ids=by_name)
async def test_a_session_that_is_not_kept_or_has_ended_is_not_saved_first(
    reach: Reach, fidelity: Fidelity, tmp_path: Path
):
    session_file = tmp_path / "session.json"
    client = client_for(session_file, has_file=True)
    await reach(client, fidelity)
    fidelity.browser.state["cookies"].append(BROWSER_COOKIE)
    before = session_file.read_text() if session_file.exists() else None

    await client.login("user", "password", save_session=False)

    after = session_file.read_text() if session_file.exists() else None
    assert after == before


@pytest.mark.parametrize("reach", ENDED_OR_NOT_KEPT, ids=by_name)
async def test_a_session_that_is_not_kept_or_has_ended_is_not_saved_on_close(
    reach: Reach, fidelity: Fidelity, tmp_path: Path
):
    session_file = tmp_path / "session.json"
    client = client_for(session_file, has_file=True)
    await reach(client, fidelity)
    fidelity.browser.state["cookies"].append(BROWSER_COOKIE)
    before = session_file.read_text() if session_file.exists() else None

    await client.close()

    after = session_file.read_text() if session_file.exists() else None
    assert after == before


async def test_a_session_a_data_call_found_ended_cannot_be_saved(
    fidelity: Fidelity, tmp_path: Path
):
    session_file = tmp_path / "session.json"
    client = client_for(session_file, has_file=True)
    await kept_and_expired_by_a_data_call(client, fidelity)
    fidelity.browser.state["cookies"].append(BROWSER_COOKIE)
    before = session_file.read_text()

    with pytest.raises(SessionStateError, match="not authenticated"):
        await client.save_session()

    assert session_file.read_text() == before


async def test_a_save_that_fails_first_is_one_warning_and_the_login_goes_on(
    fidelity: Fidelity, tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    session_file = tmp_path / "private-dir" / "session.json"
    session_file.parent.mkdir()
    client = client_for(session_file, has_file=True)
    assert await client.load_session()
    old = fidelity.browser
    denied = PermissionError(13, "Permission denied", str(session_file))

    with patch("tempfile.mkstemp", side_effect=denied):
        await client.login("user", "password", save_session=False)

    assert pyfidelity_warnings(caplog) == ["Could not save session on close: SessionStateError"]
    assert client.is_authenticated
    assert fidelity.browser is not old


async def on_a_new_client(client: FidelityAsyncClient, fidelity: Fidelity) -> None:
    assert fidelity.browsers == []


def wrong_password(fidelity: Fidelity) -> None:
    fidelity.shows = {login.INVALID_CREDENTIALS}


def rate_limit(fidelity: Fidelity) -> None:
    fidelity.shows = {login.RATE_LIMIT_ERROR}


def page_failure(fidelity: Fidelity) -> None:
    fidelity.on_load.side_effect = PlaywrightError("page failed")


def launch_failure(fidelity: Fidelity) -> None:
    fidelity.launch_error = PlaywrightError("launch failed")


def refused_session(fidelity: Fidelity) -> None:
    fidelity.accepts = False


Fail = Callable[[Fidelity], None]
LOGIN_FAILURES: list[tuple[Fail, type[FidelityAPIError]]] = [
    (wrong_password, InvalidCredentialsError),
    (rate_limit, RateLimitedError),
    (page_failure, BrowserError),
    (launch_failure, BrowserError),
    (refused_session, SessionExpiredError),
]


@pytest.mark.parametrize(
    ("fail", "error"), LOGIN_FAILURES, ids=[f.__name__ for f, _ in LOGIN_FAILURES]
)
@pytest.mark.parametrize("reach", [on_a_new_client, on_a_live_session], ids=by_name)
async def test_a_failed_login_leaves_no_browser_and_no_login(
    reach: Reach, fail: Fail, error: type[FidelityAPIError], fidelity: Fidelity
):
    client = FidelityAsyncClient()
    await reach(client, fidelity)
    fail(fidelity)

    with pytest.raises(error):
        await client.login("user", "password")

    assert fidelity.running == []
    assert client.is_authenticated is False
    assert client.username is None


async def test_a_2fa_request_keeps_its_browser_open(fidelity: Fidelity):
    """The caller can still answer the page."""
    client = FidelityAsyncClient()
    await on_a_live_session(client, fidelity)
    old = fidelity.browser

    await after_an_abandoned_2fa(client, fidelity)

    assert fidelity.browser is not old
    assert client.is_authenticated is False


# --- load_session() ---


@pytest.mark.parametrize("reach", [on_a_live_session, after_an_abandoned_2fa], ids=by_name)
async def test_a_restore_replaces_the_open_browser(
    reach: Reach, fidelity: Fidelity, tmp_path: Path
):
    """The caller asked for the session in the file, all of it, not for the running one."""
    session_file = tmp_path / "session.json"
    client = FidelityAsyncClient(session_file_path=session_file)
    await reach(client, fidelity)
    old = fidelity.browser
    old.state["cookies"].append(BROWSER_COOKIE)
    write_file(session_file)
    before = session_file.read_text()

    assert await client.load_session() is True

    assert fidelity.browser is not old
    assert fidelity.browser.launched_with == {
        "cookies": [FILE_COOKIE, FC_COOKIE],
        "origins": ORIGINS,
    }
    assert fidelity.browser.fingerprint == FILE_FINGERPRINT
    assert client.username == "in-file"
    assert session_file.read_text() == before


async def test_a_restore_does_not_save_a_kept_session_first(fidelity: Fidelity, tmp_path: Path):
    session_file = tmp_path / "session.json"
    client = client_for(session_file, has_file=True)
    assert await client.load_session()
    fidelity.browser.state["cookies"].append(BROWSER_COOKIE)
    before = session_file.read_text()

    assert await client.load_session()

    assert session_file.read_text() == before


@pytest.mark.parametrize("fail", [refused_session, launch_failure, page_failure], ids=by_name)
async def test_a_restore_that_fails_leaves_no_browser_and_no_login(
    fail: Fail, fidelity: Fidelity, tmp_path: Path
):
    client = client_for(tmp_path / "session.json", has_file=True)
    await on_a_live_session(client, fidelity)
    fail(fidelity)

    if fail is refused_session:
        assert await client.load_session() is False
    else:
        with pytest.raises(BrowserError):
            await client.load_session()

    assert fidelity.running == []
    assert client.is_authenticated is False
    assert client.username is None


@pytest.mark.parametrize("problem", ["no-path", "no-file", "unusable-file"])
async def test_a_restore_without_a_usable_file_changes_nothing(
    problem: str, fidelity: Fidelity, tmp_path: Path
):
    session_file = tmp_path / "session.json"
    client = FidelityAsyncClient(session_file_path=None if problem == "no-path" else session_file)
    await on_a_live_session(client, fidelity)
    browser = fidelity.browser

    if problem == "no-file":
        assert await client.load_session() is False
    else:
        session_file.write_text("not json")
        with pytest.raises(SessionStateError):
            await client.load_session()

    assert fidelity.browsers == [browser]
    assert browser.running
    assert client.is_authenticated
    assert client.username == "user"


# --- Both ---


async def log_in(client: FidelityAsyncClient) -> None:
    await client.login("user", "password")


async def restore(client: FidelityAsyncClient) -> None:
    await client.load_session()


Begin = Callable[[FidelityAsyncClient], Awaitable[None]]
each_way_to_begin = pytest.mark.parametrize("begin", [log_in, restore], ids=by_name)


@each_way_to_begin
async def test_the_client_is_logged_in_only_once_fidelity_accepts_the_session(
    begin: Begin, fidelity: Fidelity, tmp_path: Path
):
    client = client_for(tmp_path / "session.json", has_file=True)
    await on_a_live_session(client, fidelity)
    seen: list[tuple[bool, str | None]] = []

    async def look(*_: object) -> None:
        seen.append((client.is_authenticated, client.username))

    for step in (fidelity.on_close, fidelity.on_launch, fidelity.on_load):
        step.side_effect = look

    await begin(client)

    assert set(seen) == {(False, None)}
    assert client.is_authenticated


@each_way_to_begin
async def test_the_first_error_wins_over_one_in_closing(
    begin: Begin, fidelity: Fidelity, tmp_path: Path
):
    client = client_for(tmp_path / "session.json", has_file=True)
    page_failed = PlaywrightError("page failed")
    fidelity.on_load.side_effect = page_failed
    fidelity.on_close.side_effect = PlaywrightError("close failed")

    with pytest.raises(BrowserError) as excinfo:
        await begin(client)

    assert excinfo.value.__cause__ is page_failed
    assert fidelity.running == []


@each_way_to_begin
async def test_an_error_in_closing_the_old_browser_stops_nothing(
    begin: Begin, fidelity: Fidelity, tmp_path: Path
):
    client = client_for(tmp_path / "session.json", has_file=True)
    await on_a_live_session(client, fidelity)
    old = fidelity.browser
    fidelity.on_close.side_effect = PlaywrightError("close failed")

    await begin(client)

    assert client.is_authenticated
    assert fidelity.browser is not old


@pytest.mark.parametrize("step", ["on_load", "on_close"], ids=["page-loads", "old-browser-closes"])
async def test_a_cancelled_login_leaves_a_client_that_can_log_in(step: str, fidelity: Fidelity):
    client = FidelityAsyncClient()
    await on_a_live_session(client, fidelity)
    reached = asyncio.Event()

    async def hang(*_: object) -> None:
        reached.set()
        await asyncio.Event().wait()

    getattr(fidelity, step).side_effect = hang
    attempt = asyncio.create_task(client.login("user", "password"))
    await asyncio.wait_for(reached.wait(), timeout=10)
    attempt.cancel()
    with pytest.raises(asyncio.CancelledError):
        await attempt
    assert client.is_authenticated is False

    getattr(fidelity, step).side_effect = None
    await client.login("user", "password")

    assert client.is_authenticated
    assert len(fidelity.running) == 1


async def test_the_new_device_warning_is_logged_only_for_a_new_device(
    fidelity: Fidelity, caplog: pytest.LogCaptureFixture
):
    client = FidelityAsyncClient()

    await client.login("user", "password")
    (warning,) = pyfidelity_warnings(caplog)
    assert warning.startswith("No session_file_path: this login presents a new device")

    caplog.clear()
    await client.login("user", "password")
    assert pyfidelity_warnings(caplog) == []


async def test_clearing_the_session_keeps_the_open_browsers_device(
    fidelity: Fidelity, tmp_path: Path
):
    """A new device needs close() as well."""
    client = client_for(tmp_path / "session.json", has_file=True)
    assert await client.load_session()

    await client.clear_session()
    await client.login("user", "password", save_session=False)
    assert fidelity.browser.fingerprint == FILE_FINGERPRINT

    await client.close()
    await client.login("user", "password", save_session=False)
    assert fidelity.browser.fingerprint != FILE_FINGERPRINT


# --- A real browser ---


def camoufox_processes() -> set[int]:
    """The main process of each browser this test process started, found through its
    parents: another program's Camoufox must be neither counted nor killed."""
    listing = subprocess.run(
        ["ps", "-A", "-ww", "-o", "pid=,ppid=,args="],  # noqa: S607 -- ps has no fixed place
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    rows = [line.split(None, 2) for line in listing.splitlines()]
    family = {os.getpid()}
    while children := {int(r[0]) for r in rows if int(r[1]) in family} - family:
        family |= children
    return {int(r[0]) for r in rows if int(r[0]) in family and " -no-remote " in r[-1]}


@pytest.mark.skipif(sys.platform == "win32", reason="finds and kills the browser with ps")
@pytest.mark.parametrize("killed", [False, True], ids=["running", "killed"])
async def test_a_real_browser_restarts_as_the_same_device(killed: bool, tmp_path: Path):
    """Only what needs Fidelity's pages is replaced: the browser, its cookies and its
    restart are real. A killed browser can't be read, so its device is the file's."""
    client = FidelityAsyncClient(session_file_path=tmp_path / "session.json")
    manager = client._browser
    pages = patch.multiple(
        manager,
        goto=AsyncMock(),
        wait_for_loading=AsyncMock(),
        type_text=AsyncMock(),
        click=AsyncMock(),
        get_cookies=AsyncMock(return_value=[FC_COOKIE]),
    )
    address = patch.object(type(manager), "url", session.SUMMARY_URL)
    with pages, address:
        try:
            await client.login("user", "password")
            assert manager.context is not None
            lasting = {"name": "device", "value": "v", "url": "https://example.test"}
            visit = {"name": "visit", "value": "v", "url": "https://example.test"}
            await manager.context.add_cookies([{**lasting, "expires": NOW + 1e6}, visit])  # pyright: ignore[reportArgumentType]
            await client.save_session()
            fingerprint = manager.fingerprint
            old = camoufox_processes()
            assert old
            if killed:
                for process in old:
                    os.kill(process, signal.SIGKILL)

            await client.login("user", "password", save_session=False)

            assert client.is_authenticated
            state = await manager.get_state()
            assert [c["name"] for c in state["cookies"]] == ["device"]
            assert manager.fingerprint == fingerprint
            running = camoufox_processes()
            assert running
            assert not running & old
        except AuthenticationError as e:
            if isinstance(e.__cause__, FidelityAPIError):
                skip_if_camoufox_not_fetched(e.__cause__)
            raise
        except BrowserError as e:
            skip_if_camoufox_not_fetched(e)
            raise
        finally:
            await client.close()
