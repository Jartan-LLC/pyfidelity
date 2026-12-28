"""Unit tests for keeping Fidelity's device identity across runs.

Fidelity rate-limits logins from devices it does not recognize. A real browser
keeps its persistent cookies when a session ends and keeps the ones Fidelity
rotates during a visit, and it stays the same browser. These tests check the
client does the same: a fresh login or a restore starts from the saved device
cookies and Camoufox fingerprint, and close() saves the session, then forgets the
login. They also check what the session and login methods return, and what a login does
when its session can't be saved (#147).

These tests run offline - mocked browser, no credentials. The auth module is mocked
too, except where its own state is what a test checks.
"""

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest

from pyfidelity import FidelityAsyncClient, Order, OrderAction, OrderType
from pyfidelity._core.auth import FINGERPRINT_METADATA_KEY, AsyncAuthModule
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.session import SessionData
from pyfidelity._pages import login, session
from pyfidelity.exceptions import (
    AuthenticationError,
    BrowserError,
    SessionStateError,
)

NOW = time.time()
DEVICE_COOKIE = {"name": "device_id", "domain": ".example.test", "expires": NOW + 1e6}
LOGIN_COOKIE = {"name": "login", "domain": ".example.test", "expires": -1}
EXPIRED_COOKIE = {"name": "old", "domain": ".example.test", "expires": NOW - 1e6}
ORIGINS = [{"origin": "https://example.test", "localStorage": [{"name": "k"}]}]
FINGERPRINT = {"navigator": {"userAgent": "saved device"}}
FC_COOKIE = {"name": "FC", "value": "session"}


def fidelity_browser() -> AsyncMock:
    """A mocked browser that Fidelity shows a signed-in summary page.

    Like the real one, it has a context while it is open and can't be started twice.
    """
    browser = AsyncMock(url=session.SUMMARY_URL, context=None, fingerprint=FINGERPRINT)
    browser.select.return_value = None
    browser.is_visible.return_value = False
    browser.get_cookies.return_value = [FC_COOKIE]
    browser.get_state.return_value = {"cookies": [DEVICE_COOKIE], "origins": ORIGINS}

    async def start(**_options: object) -> None:
        if browser.context is not None:
            raise BrowserError("A browser is already opened for this client")
        browser.context = object()

    async def close() -> None:
        browser.context = None

    browser.start.side_effect = start
    browser.close.side_effect = close
    return browser


def client_on(browser: AsyncMock, session_file: Path | str | None) -> FidelityAsyncClient:
    """A client with a real auth module, on a mocked browser."""
    client = FidelityAsyncClient(session_file_path=session_file)
    client._browser = browser
    client._auth = AsyncAuthModule(browser)
    return client


def write_session_file(
    path: Path, browser_state: dict[str, Any], fingerprint: dict[str, Any] | None = None
) -> None:
    saved: dict[str, Any] = {"browser_state": browser_state}
    if fingerprint is not None:
        saved["metadata"] = {FINGERPRINT_METADATA_KEY: fingerprint}
    path.write_text(json.dumps(saved))


def client_with_mock_auth(session_file: Path) -> tuple[FidelityAsyncClient, Mock]:
    client = FidelityAsyncClient(session_file_path=session_file)
    auth = auth_that_can_save()
    client._auth = auth
    return client, auth


def auth_that_can_save() -> Mock:
    """A mocked auth module; a login saves by default, so it has a session to capture."""
    captured = session_data({"cookies": [], "origins": []})
    return Mock(login=AsyncMock(), get_current_session_data=AsyncMock(return_value=captured))


def login_browser_state(auth: Mock) -> Any:
    return auth.login.await_args.kwargs["browser_state"]


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_login_keeps_persistent_cookies_and_drops_session_ones(tmp_path: Path):
    """A new login looks like a browser restart: device cookies survive."""
    session_file = tmp_path / "session.json"
    write_session_file(
        session_file,
        {"cookies": [DEVICE_COOKIE, LOGIN_COOKIE, EXPIRED_COOKIE], "origins": ORIGINS},
    )
    client, auth = client_with_mock_auth(session_file)

    await client.login("user", "password")

    assert login_browser_state(auth) == {
        "cookies": [DEVICE_COOKIE],
        "origins": ORIGINS,
    }


async def construct_client(session_file_path: str) -> FidelityAsyncClient:
    return FidelityAsyncClient(session_file_path=session_file_path)


async def open_client(session_file_path: str) -> FidelityAsyncClient:
    return await FidelityAsyncClient.open(session_file_path=session_file_path)


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@pytest.mark.parametrize("make_client", [construct_client, open_client])
async def test_str_session_path_works_like_path(
    tmp_path: Path, make_client: Callable[[str], Awaitable[FidelityAsyncClient]]
):
    """A str session_file_path reads the same saved device as a Path."""
    session_file = tmp_path / "session.json"
    write_session_file(session_file, {"cookies": [DEVICE_COOKIE], "origins": []})
    client = await make_client(str(session_file))
    auth = auth_that_can_save()
    client._auth = auth

    await client.login("user", "password")

    assert client.session_file_path == session_file
    assert login_browser_state(auth)["cookies"] == [DEVICE_COOKIE]


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@pytest.mark.parametrize("make_client", [construct_client, open_client])
async def test_empty_str_session_path_means_no_session_file(
    make_client: Callable[[str], Awaitable[FidelityAsyncClient]],
):
    """An empty session_file_path, as from an unset variable, is no file at all."""
    client = await make_client("")

    for use_session_file in (client.save_session, client.load_session, client.clear_session):
        with pytest.raises(SessionStateError, match="session_file_path not configured"):
            await use_session_file()


ORDER = Order(
    account_number="Z12345678",
    symbol="NOK",
    quantity=Decimal(1),
    action=OrderAction.BUY,
    order_type=OrderType.MARKET,
)


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("save_session", ()),
        ("get_accounts", ()),
        ("get_simple_accounts", ()),
        ("get_account_numbers", ()),
        ("get_positions", ()),
        ("place_order", (ORDER,)),
        ("get_current_price", ("NOK",)),
    ],
)
async def test_a_client_method_without_a_login_raises_session_state(
    method: str, args: tuple[object, ...], tmp_path: Path
):
    client = FidelityAsyncClient(session_file_path=tmp_path / "session.json")

    with pytest.raises(SessionStateError, match="not authenticated"):
        await getattr(client, method)(*args)


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_there_is_no_session_data_to_capture_without_a_login():
    with pytest.raises(SessionStateError, match="not authenticated"):
        await AsyncAuthModule(Mock()).get_current_session_data()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_login_without_session_file_starts_empty(tmp_path: Path):
    """With no saved session there is nothing to carry over."""
    client, auth = client_with_mock_auth(tmp_path / "missing.json")

    await client.login("user", "password")

    assert login_browser_state(auth) is None


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_login_ignores_unreadable_session_file(tmp_path: Path):
    """A corrupt session file is reported and never blocks the login."""
    session_file = tmp_path / "session.json"
    session_file.write_text("not json")
    client, auth = client_with_mock_auth(session_file)

    with patch("pyfidelity.async_client.logger") as logger:
        await client.login("user", "password")

    assert login_browser_state(auth) is None
    logger.warning.assert_called_once()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_auth_login_starts_browser_as_the_given_device():
    """State and fingerprint reach the browser before Fidelity sees a request."""
    state = {"cookies": [DEVICE_COOKIE], "origins": []}
    browser = Mock(start=AsyncMock(), goto=AsyncMock(side_effect=RuntimeError("stop")))
    auth = AsyncAuthModule(browser)

    with pytest.raises(AuthenticationError):
        await auth.login("user", "password", browser_state=state, fingerprint=FINGERPRINT)

    browser.start.assert_awaited_once_with(browser_state=state, fingerprint=FINGERPRINT)


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_login_reuses_saved_fingerprint(tmp_path: Path):
    """A fresh login presents the fingerprint saved with the session."""
    session_file = tmp_path / "session.json"
    write_session_file(session_file, {"cookies": [DEVICE_COOKIE], "origins": []}, FINGERPRINT)
    client, auth = client_with_mock_auth(session_file)

    await client.login("user", "password")

    assert auth.login.await_args.kwargs["fingerprint"] == FINGERPRINT


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_login_without_saved_fingerprint_lets_browser_generate_one(tmp_path: Path):
    """Session files from before Camoufox have no fingerprint; that is not an error."""
    session_file = tmp_path / "session.json"
    write_session_file(session_file, {"cookies": [DEVICE_COOKIE], "origins": []})
    client, auth = client_with_mock_auth(session_file)

    await client.login("user", "password")

    assert auth.login.await_args.kwargs["fingerprint"] is None
    assert login_browser_state(auth)["cookies"] == [DEVICE_COOKIE]


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_restore_reuses_session_fingerprint():
    """Restoring a session starts the browser as the device that saved it."""
    browser = fidelity_browser()
    auth = AsyncAuthModule(browser)
    saved = session_data({"cookies": [DEVICE_COOKIE], "origins": []})
    saved.metadata[FINGERPRINT_METADATA_KEY] = FINGERPRINT

    assert await auth.restore_from_session(saved)

    browser.start.assert_awaited_once_with(
        browser_state=saved.browser_state, fingerprint=FINGERPRINT
    )


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_session_data_records_running_fingerprint():
    """What save_session() writes includes the running browser's fingerprint."""
    state = {"cookies": [DEVICE_COOKIE], "origins": []}
    browser = Mock(get_state=AsyncMock(return_value=state), fingerprint=FINGERPRINT)
    auth = AsyncAuthModule(browser)
    auth._session_data = session_data({"cookies": [], "origins": []})

    data = await auth.get_current_session_data()

    assert data.browser_state == state
    assert data.metadata[FINGERPRINT_METADATA_KEY] == FINGERPRINT


def session_data(browser_state: dict[str, Any]) -> SessionData:
    now = datetime.now(UTC)
    return SessionData(
        username="user",
        created_at=now,
        last_validated_at=now,
        browser_state=browser_state,
        is_authenticated=True,
        expires_at=None,
        metadata={},
    )


def client_with_live_session(
    session_file: Path, browser_state: dict[str, Any]
) -> tuple[FidelityAsyncClient, Mock, Mock]:
    """A client whose authenticated browser currently holds browser_state."""
    client = FidelityAsyncClient(session_file_path=session_file)
    auth = Mock(
        is_authenticated=True,
        get_current_session_data=AsyncMock(return_value=session_data(browser_state)),
    )
    browser = Mock(context=object(), close=AsyncMock())
    client._auth = auth
    client._browser = browser
    return client, auth, browser


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_close_saves_cookies_rotated_during_the_run(tmp_path: Path):
    """Cookies changed after the last save are written when the client closes."""
    session_file = tmp_path / "session.json"
    client, auth, browser = client_with_live_session(session_file, {"cookies": [], "origins": []})
    await client.save_session()

    rotated = {"cookies": [DEVICE_COOKIE], "origins": ORIGINS}
    auth.get_current_session_data.return_value = session_data(rotated)
    await client.close()

    assert json.loads(session_file.read_text())["browser_state"] == rotated
    browser.close.assert_awaited_once()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_failed_save_keeps_previous_session_file(tmp_path: Path):
    """A write that fails partway leaves the last good session, not a fragment."""
    session_file = tmp_path / "session.json"
    good = {"cookies": [DEVICE_COOKIE], "origins": ORIGINS}
    client, auth, _ = client_with_live_session(session_file, good)
    await client.save_session()

    # json.dump writes the leading fields before reaching this and failing.
    unserializable = {"cookies": [object()], "origins": []}
    auth.get_current_session_data.return_value = session_data(unserializable)
    with pytest.raises(TypeError):
        await client.save_session()

    assert json.loads(session_file.read_text())["browser_state"] == good
    assert [p.name for p in tmp_path.iterdir()] == ["session.json"]  # noqa: ASYNC240 -- nothing else runs on a test's loop


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_close_leaves_session_file_alone_unless_already_used(tmp_path: Path):
    """login(save_session=False) stays an opt-out: close() writes nothing."""
    session_file = tmp_path / "session.json"
    client, _, browser = client_with_live_session(session_file, {"cookies": [], "origins": []})

    await client.close()

    assert not session_file.exists()
    browser.close.assert_awaited_once()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_close_still_closes_browser_when_saving_fails(tmp_path: Path):
    """A failed save is logged and never stops the browser from closing."""
    session_file = tmp_path / "session.json"
    client, auth, browser = client_with_live_session(session_file, {"cookies": [], "origins": []})
    await client.save_session()
    auth.get_current_session_data.side_effect = RuntimeError("page closed")

    with patch("pyfidelity.async_client.logger") as logger:
        await client.close()

    logger.warning.assert_called_once()
    browser.close.assert_awaited_once()


def logged_in_client(session_file: Path) -> tuple[FidelityAsyncClient, Mock]:
    """A logged-in client with a real auth module, on a mocked browser."""
    client = FidelityAsyncClient(session_file_path=session_file)
    browser = Mock(
        context=object(),
        close=AsyncMock(),
        get_state=AsyncMock(return_value={"cookies": [], "origins": []}),
        fingerprint=FINGERPRINT,
    )
    client._browser = browser
    client._auth = AsyncAuthModule(browser)
    client._auth._session_data = session_data({"cookies": [], "origins": []})
    return client, browser


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.parametrize("owner", [FidelityAsyncClient, AsyncAuthModule])
def test_logout_is_gone(owner: type):
    """close() is the one way to end a login, as Fidelity was never told of a logout."""
    assert not hasattr(owner, "logout")


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_close_saves_the_session_then_forgets_the_login(tmp_path: Path):
    """The file keeps the logged-in session; the client doesn't."""
    session_file = tmp_path / "session.json"
    client, browser = logged_in_client(session_file)
    await client.save_session()
    assert client.is_authenticated
    assert client.username == "user"

    rotated = {"cookies": [DEVICE_COOKIE], "origins": ORIGINS}
    browser.get_state.return_value = rotated
    await client.close()

    saved = json.loads(session_file.read_text())
    assert saved["browser_state"] == rotated
    assert saved["is_authenticated"] is True
    assert saved["username"] == "user"
    assert client.is_authenticated is False
    assert client.username is None


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_close_forgets_the_login_when_closing_the_browser_fails(tmp_path: Path):
    """The caller sees the browser's error, and the client is logged out anyway."""
    client, browser = logged_in_client(tmp_path / "session.json")
    browser.close.side_effect = RuntimeError("browser crashed")

    with pytest.raises(RuntimeError, match="browser crashed"):
        await client.close()

    assert client.is_authenticated is False
    assert client.username is None


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_close_without_a_login_can_be_repeated():
    """Closing a client that never logged in raises nothing and starts no browser."""
    client = FidelityAsyncClient()

    with patch.object(AsyncBrowserManager, "start", AsyncMock()) as start:
        await client.close()
        await client.close()

    start.assert_not_awaited()
    assert client.is_authenticated is False
    assert client.username is None


# --- What the session and login methods return, and a save that fails (#147) ---


def pyfidelity_warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """What pyfidelity logged at WARNING or above."""
    return [
        record
        for record in caplog.records
        if record.name.startswith("pyfidelity") and record.levelno >= logging.WARNING
    ]


def write_restorable_session(path: Path) -> None:
    now = datetime.now(UTC).isoformat()
    saved = {
        "username": "user",
        "created_at": now,
        "last_validated_at": now,
        "browser_state": {"cookies": [DEVICE_COOKIE], "origins": ORIGINS},
        "is_authenticated": True,
        "expires_at": None,
        "metadata": {FINGERPRINT_METADATA_KEY: FINGERPRINT},
    }
    path.write_text(json.dumps(saved))


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_a_first_run_finds_no_session_and_can_log_in(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """A missing file is normal: nothing starts, nothing is logged, login() is next."""
    browser = fidelity_browser()
    client = client_on(browser, tmp_path / "missing.json")

    with caplog.at_level(logging.DEBUG, logger="pyfidelity"):
        assert await client.load_session() is False

    assert [r for r in caplog.records if r.name.startswith("pyfidelity")] == []
    assert browser.mock_calls == []

    await client.login("user", "password")
    assert client.is_authenticated


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_a_missing_file_leaves_a_logged_in_client_as_it_was(tmp_path: Path):
    browser = fidelity_browser()
    client = client_on(browser, tmp_path / "missing.json")
    await client.login("user", "password", save_session=False)
    browser.reset_mock()

    assert await client.load_session() is False

    assert browser.mock_calls == []
    assert client.is_authenticated
    assert client.username == "user"


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "refusal",
    [
        {"url": login.LOGIN_URL},
        {"get_cookies.return_value": []},
        {"get_cookies.return_value": [{"name": "FC", "value": ""}]},
    ],
    ids=["login-page", "missing-cookie", "empty-cookie"],
)
async def test_a_refused_session_is_no_session_and_login_can_follow(
    refusal: dict[str, object], tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """Fidelity ended the saved session: the client is ready for a new login."""
    session_file = tmp_path / "session.json"
    write_restorable_session(session_file)
    browser = fidelity_browser()
    browser.configure_mock(**refusal)
    client = client_on(browser, session_file)

    with caplog.at_level(logging.DEBUG, logger="pyfidelity"):
        assert await client.load_session() is False

    assert pyfidelity_warnings(caplog) == []
    assert not client.is_authenticated
    browser.close.assert_awaited_once()

    browser.url = session.SUMMARY_URL
    browser.get_cookies.return_value = [FC_COOKIE]
    await client.login("user", "password")
    assert client.is_authenticated


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_an_accepted_session_is_restored(tmp_path: Path):
    session_file = tmp_path / "session.json"
    write_restorable_session(session_file)
    browser = fidelity_browser()
    client = client_on(browser, session_file)

    assert await client.load_session() is True

    assert client.is_authenticated
    browser.close.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_a_page_that_fails_during_a_restore_is_not_an_ended_session(tmp_path: Path):
    """Fidelity being slow must not cost the caller a new login."""
    session_file = tmp_path / "session.json"
    write_restorable_session(session_file)
    browser = fidelity_browser()
    browser.goto.side_effect = BrowserError("page crashed")
    client = client_on(browser, session_file)

    with pytest.raises(BrowserError, match="page crashed"):
        await client.load_session()

    browser.close.assert_awaited_once()


def not_json(folder: Path) -> Path:
    file = folder / "session.json"
    file.write_text("not json")
    return file


def a_directory(folder: Path) -> Path:
    path = folder / "session.json"
    path.mkdir()
    return path


def below_a_file(folder: Path) -> Path:
    (folder / "file").write_text("")
    return folder / "file" / "session.json"


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("make_path", "error"),
    [
        (not_json, json.JSONDecodeError),
        (a_directory, IsADirectoryError),
        (below_a_file, NotADirectoryError),
    ],
)
async def test_an_unusable_session_file_is_not_reported_as_missing(
    make_path: Callable[[Path], Path], error: type[Exception], tmp_path: Path
):
    browser = fidelity_browser()
    client = client_on(browser, make_path(tmp_path))

    with pytest.raises(error):
        await client.load_session()

    browser.start.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_saving_and_clearing_return_nothing(tmp_path: Path):
    session_file = tmp_path / "session.json"
    client = client_on(fidelity_browser(), session_file)
    await client.login("user", "password", save_session=False)

    assert await client.save_session() is None
    assert session_file.exists()
    for _file_present in (True, False):
        assert await client.clear_session() is None
        assert not session_file.exists()


# Each login method, as a caller finishes a login with it.
FINISH_LOGIN: dict[str, tuple[object, ...]] = {
    "login": ("user", "password"),
    "confirm_2fa": (),
    "submit_2fa": ("123456",),
}
each_login_method = pytest.mark.parametrize(("method", "args"), FINISH_LOGIN.items())


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@each_login_method
@pytest.mark.parametrize("options", [{}, {"save_session": True}], ids=["default", "asked"])
async def test_a_login_without_a_session_path_succeeds_and_saves_nothing(
    method: str,
    args: tuple[object, ...],
    options: dict[str, bool],
    caplog: pytest.LogCaptureFixture,
):
    client = client_on(fidelity_browser(), None)

    with patch.object(client, "save_session", AsyncMock()) as save_session:
        assert await getattr(client, method)(*args, **options) is None

    assert client.is_authenticated
    save_session.assert_not_called()
    new_device = ["No session_file_path: this login presents a new device"]
    warned = [
        record.getMessage().partition(" to Fidelity")[0] for record in pyfidelity_warnings(caplog)
    ]
    assert warned == (new_device if method == "login" else [])


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@each_login_method
@pytest.mark.parametrize(
    ("options", "saved"), [({}, True), ({"save_session": False}, False)], ids=["default", "opt-out"]
)
async def test_a_login_saves_the_session_unless_told_not_to(
    method: str, args: tuple[object, ...], options: dict[str, bool], saved: bool, tmp_path: Path
):
    session_file = tmp_path / "session.json"
    client = client_on(fidelity_browser(), session_file)

    assert await getattr(client, method)(*args, **options) is None

    assert client.is_authenticated
    assert session_file.exists() is saved


PLANTED_TEXT = "cookie-value-sentinel"


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@each_login_method
@pytest.mark.parametrize("failing", ["write", "capture"])
async def test_a_login_whose_save_fails_stays_logged_in_and_warns_once(
    method: str,
    args: tuple[object, ...],
    failing: str,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    """Fidelity accepted the login, so a local failure must not invite another one."""
    session_file = tmp_path / "private-dir" / "session.json"
    session_file.parent.mkdir()
    write_restorable_session(session_file)
    before = session_file.read_text()
    browser = fidelity_browser()
    client = client_on(browser, session_file)
    failure = PermissionError(13, PLANTED_TEXT, str(session_file))
    if failing == "capture":
        browser.get_state.side_effect = failure
        error, direct = "AuthenticationError", AuthenticationError
    else:
        error, direct = "PermissionError", PermissionError

    with patch("tempfile.mkstemp", side_effect=failure):
        assert await getattr(client, method)(*args) is None

        assert client.is_authenticated
        assert session_file.read_text() == before
        warnings = [r for r in pyfidelity_warnings(caplog) if r.levelno == logging.WARNING]
        (warning,) = warnings
        assert error in warning.getMessage()
        assert warning.exc_info is None
        for private in (PLANTED_TEXT, "private-dir", "session.json"):
            assert private not in warning.getMessage()

        # A caller who must know asks for the save itself.
        with pytest.raises(direct):
            await client.save_session()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@each_login_method
async def test_a_cancelled_save_cancels_the_login_call(
    method: str, args: tuple[object, ...], tmp_path: Path
):
    browser = fidelity_browser()
    browser.get_state.side_effect = asyncio.CancelledError
    client = client_on(browser, tmp_path / "session.json")

    with pytest.raises(asyncio.CancelledError):
        await getattr(client, method)(*args)
