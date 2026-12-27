"""Unit tests for keeping Fidelity's device identity across runs.

Fidelity rate-limits logins from devices it does not recognize. A real browser
keeps its persistent cookies when a session ends and keeps the ones Fidelity
rotates during a visit, and it stays the same browser. These tests check the
client does the same: a fresh login or a restore starts from the saved device
cookies and Camoufox fingerprint, and close() saves the session, then forgets the
login.

These tests run offline - mocked browser, no credentials. The auth module is mocked
too, except where its own state is what a test checks.
"""

import json
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest

from pyfidelity import FidelityAsyncClient, Order, OrderAction, OrderType
from pyfidelity._pages import session
from pyfidelity.core.auth import FINGERPRINT_METADATA_KEY, AsyncAuthModule
from pyfidelity.core.browser import AsyncBrowserManager
from pyfidelity.exceptions import (
    AuthenticationError,
    BrowserError,
    FidelityAPIError,
    SessionExpiredError,
    SessionStateError,
)
from pyfidelity.models.session import SessionData

NOW = time.time()
DEVICE_COOKIE = {"name": "device_id", "domain": ".example.test", "expires": NOW + 1e6}
LOGIN_COOKIE = {"name": "login", "domain": ".example.test", "expires": -1}
EXPIRED_COOKIE = {"name": "old", "domain": ".example.test", "expires": NOW - 1e6}
ORIGINS = [{"origin": "https://example.test", "localStorage": [{"name": "k"}]}]
FINGERPRINT = {"navigator": {"userAgent": "saved device"}}


def write_session_file(
    path: Path, browser_state: dict[str, Any], fingerprint: dict[str, Any] | None = None
) -> None:
    saved: dict[str, Any] = {"browser_state": browser_state}
    if fingerprint is not None:
        saved["metadata"] = {FINGERPRINT_METADATA_KEY: fingerprint}
    path.write_text(json.dumps(saved))


def client_with_mock_auth(session_file: Path) -> tuple[FidelityAsyncClient, Mock]:
    client = FidelityAsyncClient(session_file_path=session_file)
    auth = Mock(login=AsyncMock())
    client.auth = auth
    return client, auth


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
    auth = Mock(login=AsyncMock())
    client.auth = auth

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


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_loading_a_missing_session_file_raises_session_state(tmp_path: Path):
    client = FidelityAsyncClient(session_file_path=tmp_path / "missing.json")

    with pytest.raises(SessionStateError, match=r"not found: missing\.json"):
        await client.load_session()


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
@pytest.mark.parametrize("cookies", [[], [{"name": "FC", "value": ""}]], ids=["missing", "empty"])
async def test_a_session_without_its_cookie_has_expired(cookies: list[dict[str, str]]):
    """Fidelity's session cookie is gone, so the login is forgotten."""
    browser = Mock(
        url=session.SUMMARY_URL, goto=AsyncMock(), get_cookies=AsyncMock(return_value=cookies)
    )
    auth = AsyncAuthModule(browser)
    auth._session_data = session_data({"cookies": [], "origins": []})

    with pytest.raises(SessionExpiredError):
        await auth.validate_session()

    assert not auth.is_authenticated


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "raised"),
    [
        (BrowserError("page crashed"), BrowserError),
        (AuthenticationError("refused"), AuthenticationError),
        (RuntimeError("boom"), AuthenticationError),
    ],
)
async def test_an_unrelated_failure_keeps_the_login(
    failure: Exception, raised: type[FidelityAPIError]
):
    """Only an expired session makes validate_session() forget the login."""
    auth = AsyncAuthModule(Mock(goto=AsyncMock(side_effect=failure)))
    auth._session_data = session_data({"cookies": [], "origins": []})

    with pytest.raises(raised) as excinfo:
        await auth.validate_session()

    assert not isinstance(excinfo.value, SessionExpiredError)
    assert auth.is_authenticated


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
    browser = Mock(start=AsyncMock())
    auth = AsyncAuthModule(browser)
    saved = session_data({"cookies": [DEVICE_COOKIE], "origins": []})
    saved.metadata[FINGERPRINT_METADATA_KEY] = FINGERPRINT

    with patch.object(auth, "validate_session", AsyncMock(return_value=True)):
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
    client.auth = auth
    client.browser = browser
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
    client.browser = browser
    client.auth = AsyncAuthModule(browser)
    client.auth._session_data = session_data({"cookies": [], "origins": []})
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
