"""Unit tests for keeping Fidelity's device identity across runs.

Fidelity rate-limits logins from devices it does not recognize. A real browser
keeps its persistent cookies when a session ends and keeps the ones Fidelity
rotates during a visit, and it stays the same browser. These tests check the
client does the same: a fresh login or a restore starts from the saved device
cookies and Camoufox fingerprint, and close() saves the session.

These tests run offline - mocked browser and auth module, no credentials.
"""

import json
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock, patch

import pytest

from pyfidelity import FidelityAsyncClient
from pyfidelity.core.auth import FINGERPRINT_METADATA_KEY, AsyncAuthModule
from pyfidelity.exceptions import AuthenticationError
from pyfidelity.models.session import SessionData

NOW = time.time()
DEVICE_COOKIE = {"name": "device_id", "domain": ".example.test", "expires": NOW + 1e6}
LOGIN_COOKIE = {"name": "login", "domain": ".example.test", "expires": -1}
EXPIRED_COOKIE = {"name": "old", "domain": ".example.test", "expires": NOW - 1e6}
ORIGINS = [{"origin": "https://example.test", "localStorage": [{"name": "k"}]}]
FINGERPRINT = {"navigator": {"userAgent": "saved device"}}


def write_session_file(path, browser_state, fingerprint=None):
    saved = {"browser_state": browser_state}
    if fingerprint is not None:
        saved["metadata"] = {FINGERPRINT_METADATA_KEY: fingerprint}
    path.write_text(json.dumps(saved))


def client_with_mock_auth(session_file):
    client = FidelityAsyncClient(session_file_path=session_file)
    client.auth = Mock(login=AsyncMock())
    return client


def login_browser_state(client):
    return client.auth.login.await_args.kwargs["browser_state"]


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_login_keeps_persistent_cookies_and_drops_session_ones(tmp_path):
    """A new login looks like a browser restart: device cookies survive."""
    session_file = tmp_path / "session.json"
    write_session_file(
        session_file,
        {"cookies": [DEVICE_COOKIE, LOGIN_COOKIE, EXPIRED_COOKIE], "origins": ORIGINS},
    )
    client = client_with_mock_auth(session_file)

    await client.login("user", "password")

    assert login_browser_state(client) == {
        "cookies": [DEVICE_COOKIE],
        "origins": ORIGINS,
    }


async def construct_client(session_file_path):
    return FidelityAsyncClient(session_file_path=session_file_path)


async def open_client(session_file_path):
    return await FidelityAsyncClient.open(session_file_path=session_file_path)


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@pytest.mark.parametrize("make_client", [construct_client, open_client])
async def test_str_session_path_works_like_path(tmp_path, make_client):
    """A str session_file_path reads the same saved device as a Path."""
    session_file = tmp_path / "session.json"
    write_session_file(session_file, {"cookies": [DEVICE_COOKIE], "origins": []})
    client = await make_client(str(session_file))
    client.auth = Mock(login=AsyncMock())

    await client.login("user", "password")

    assert client.session_file_path == session_file
    assert login_browser_state(client)["cookies"] == [DEVICE_COOKIE]


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
@pytest.mark.parametrize("make_client", [construct_client, open_client])
async def test_empty_str_session_path_means_no_session_file(make_client):
    """An empty session_file_path, as from an unset variable, is no file at all."""
    client = await make_client("")

    with pytest.raises(AuthenticationError, match="session_file_path not configured"):
        await client.save_session()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_login_without_session_file_starts_empty(tmp_path):
    """With no saved session there is nothing to carry over."""
    client = client_with_mock_auth(tmp_path / "missing.json")

    await client.login("user", "password")

    assert login_browser_state(client) is None


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_login_ignores_unreadable_session_file(tmp_path):
    """A corrupt session file is reported and never blocks the login."""
    session_file = tmp_path / "session.json"
    session_file.write_text("not json")
    client = client_with_mock_auth(session_file)

    with patch("pyfidelity.async_client.logger") as logger:
        await client.login("user", "password")

    assert login_browser_state(client) is None
    logger.warning.assert_called_once()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_auth_login_starts_browser_as_the_given_device():
    """State and fingerprint reach the browser before Fidelity sees a request."""
    state = {"cookies": [DEVICE_COOKIE], "origins": []}
    browser = Mock(start=AsyncMock(), goto=AsyncMock(side_effect=RuntimeError("stop")))
    auth = AsyncAuthModule(browser)

    with pytest.raises(Exception):
        await auth.login(
            "user", "password", browser_state=state, fingerprint=FINGERPRINT
        )

    browser.start.assert_awaited_once_with(browser_state=state, fingerprint=FINGERPRINT)


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_login_reuses_saved_fingerprint(tmp_path):
    """A fresh login presents the fingerprint saved with the session."""
    session_file = tmp_path / "session.json"
    write_session_file(
        session_file, {"cookies": [DEVICE_COOKIE], "origins": []}, FINGERPRINT
    )
    client = client_with_mock_auth(session_file)

    await client.login("user", "password")

    assert client.auth.login.await_args.kwargs["fingerprint"] == FINGERPRINT


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_login_without_saved_fingerprint_lets_browser_generate_one(tmp_path):
    """Session files from before Camoufox have no fingerprint; that is not an error."""
    session_file = tmp_path / "session.json"
    write_session_file(session_file, {"cookies": [DEVICE_COOKIE], "origins": []})
    client = client_with_mock_auth(session_file)

    await client.login("user", "password")

    assert client.auth.login.await_args.kwargs["fingerprint"] is None
    assert login_browser_state(client)["cookies"] == [DEVICE_COOKIE]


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


def session_data(browser_state):
    now = datetime.now(timezone.utc)
    return SessionData(
        username="user",
        created_at=now,
        last_validated_at=now,
        browser_state=browser_state,
        is_authenticated=True,
        expires_at=None,
        metadata={},
    )


def client_with_live_session(session_file, browser_state):
    """A client whose authenticated browser currently holds browser_state."""
    client = FidelityAsyncClient(session_file_path=session_file)
    client.auth = Mock(
        is_authenticated=True,
        get_current_session_data=AsyncMock(return_value=session_data(browser_state)),
    )
    client.browser = Mock(context=object(), close=AsyncMock())
    return client


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_close_saves_cookies_rotated_during_the_run(tmp_path):
    """Cookies changed after the last save are written when the client closes."""
    session_file = tmp_path / "session.json"
    client = client_with_live_session(session_file, {"cookies": [], "origins": []})
    await client.save_session()

    rotated = {"cookies": [DEVICE_COOKIE], "origins": ORIGINS}
    client.auth.get_current_session_data.return_value = session_data(rotated)
    await client.close()

    assert json.loads(session_file.read_text())["browser_state"] == rotated
    client.browser.close.assert_awaited_once()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_failed_save_keeps_previous_session_file(tmp_path):
    """A write that fails partway leaves the last good session, not a fragment."""
    session_file = tmp_path / "session.json"
    good = {"cookies": [DEVICE_COOKIE], "origins": ORIGINS}
    client = client_with_live_session(session_file, good)
    await client.save_session()

    # json.dump writes the leading fields before reaching this and failing.
    unserializable = {"cookies": [object()], "origins": []}
    client.auth.get_current_session_data.return_value = session_data(unserializable)
    with pytest.raises(TypeError):
        await client.save_session()

    assert json.loads(session_file.read_text())["browser_state"] == good
    assert [p.name for p in tmp_path.iterdir()] == ["session.json"]


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_close_leaves_session_file_alone_unless_already_used(tmp_path):
    """login(save_session=False) stays an opt-out: close() writes nothing."""
    session_file = tmp_path / "session.json"
    client = client_with_live_session(session_file, {"cookies": [], "origins": []})

    await client.close()

    assert not session_file.exists()
    client.browser.close.assert_awaited_once()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_close_still_closes_browser_when_saving_fails(tmp_path):
    """A failed save is logged and never stops the browser from closing."""
    session_file = tmp_path / "session.json"
    client = client_with_live_session(session_file, {"cookies": [], "origins": []})
    await client.save_session()
    client.auth.get_current_session_data.side_effect = RuntimeError("page closed")

    with patch("pyfidelity.async_client.logger") as logger:
        await client.close()

    logger.warning.assert_called_once()
    client.browser.close.assert_awaited_once()
