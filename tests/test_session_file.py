"""The session file: its format, its errors, its mode and its path (#148, #208).

The store runs on real files in a temporary folder. A failure a test can't cause on every
system, such as a refused permission, is injected. Every value here is made up.
"""

# ruff: noqa: ASYNC240 -- the file is this module's subject, and nothing else runs on a test's loop

import asyncio
import copy
import json
import os
import pickle
import stat
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import pytest

from pyfidelity import FidelityAsyncClient, SessionStateError
from pyfidelity._core.session import SessionData, SessionFile, lasting_device

pytestmark = pytest.mark.unit

COOKIE = {"name": "device_id", "value": "cookie", "expires": 4e9}
STATE: dict[str, Any] = {"cookies": [COOKIE], "origins": [{"origin": "https://example.test"}]}
FINGERPRINT = {"navigator": {"userAgent": "saved device"}}
SAVED: dict[str, Any] = {
    "version": 1,
    "username": "user",
    "browser_state": STATE,
    "metadata": {"camoufox_fingerprint": FINGERPRINT},
}
SESSION = SessionData(username="user", browser_state=STATE, fingerprint=FINGERPRINT)

# What 4.0.0-rc.1's save_session() writes.
RC1_FILE = """{
  "username": "user",
  "created_at": "2026-11-06T10:00:00+00:00",
  "last_validated_at": "2026-11-06T10:05:00+00:00",
  "browser_state": {
    "cookies": [{"name": "device_id", "value": "cookie", "expires": 4000000000.0}],
    "origins": [{"origin": "https://example.test"}]
  },
  "is_authenticated": true,
  "expires_at": null,
  "metadata": {"camoufox_fingerprint": {"navigator": {"userAgent": "saved device"}}}
}"""


@pytest.fixture
def path(tmp_path: Path) -> Path:
    """Where the file goes: in a folder whose name no message may show."""
    folder = tmp_path / "private-dir"
    folder.mkdir()
    return folder / "session.json"


def file_names(folder: Path) -> list[str]:
    """Everything in `folder`, so that a leftover temporary file shows."""
    return sorted(entry.name for entry in folder.iterdir())


def saved_with(**changes: object) -> dict[str, Any]:
    return SAVED | changes


def without(field: str) -> dict[str, Any]:
    return {name: value for name, value in SAVED.items() if name != field}


def with_state(**changes: object) -> dict[str, Any]:
    return saved_with(browser_state=STATE | changes)


def state_without(field: str) -> dict[str, Any]:
    return saved_with(browser_state={k: v for k, v in STATE.items() if k != field})


def assert_names_only_the_file(error: SessionStateError, operation: str) -> None:
    assert str(error) == f"Cannot {operation} session file session.json"
    assert error.context == {}


# --- Reading ---


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "cause"),
    [
        pytest.param(b"{not json", json.JSONDecodeError, id="not-json"),
        pytest.param(b"", json.JSONDecodeError, id="empty"),
        pytest.param(b"\xff\xfe", UnicodeDecodeError, id="not-utf-8"),
        pytest.param(b"[" * 200_000, RecursionError, id="deep-nesting"),
    ],
)
async def test_content_that_cannot_be_decoded_is_a_session_state_error(
    content: bytes, cause: type[Exception], path: Path
):
    path.write_bytes(content)

    with pytest.raises(SessionStateError) as excinfo:
        await SessionFile(path).read()

    assert type(excinfo.value.__cause__) is cause
    assert_names_only_the_file(excinfo.value, "read")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("saved", "field"),
    [
        pytest.param([SAVED], "session file", id="a-list"),
        pytest.param(without("username"), "username", id="no-username"),
        pytest.param(saved_with(username=7), "username", id="username-number"),
        pytest.param(saved_with(username=None), "username", id="username-null"),
        pytest.param(without("browser_state"), "browser_state", id="no-state"),
        pytest.param(saved_with(browser_state=[]), "browser_state", id="state-list"),
        pytest.param(state_without("cookies"), "cookies", id="no-cookies"),
        pytest.param(with_state(cookies={}), "cookies", id="cookies-object"),
        pytest.param(with_state(cookies=[COOKIE, "text"]), "cookies", id="cookie-text"),
        pytest.param(state_without("origins"), "origins", id="no-origins"),
        pytest.param(with_state(origins=None), "origins", id="origins-null"),
        pytest.param(saved_with(metadata=[]), "metadata", id="metadata-list"),
        pytest.param(
            saved_with(metadata={"camoufox_fingerprint": "text"}),
            "camoufox_fingerprint",
            id="fingerprint-text",
        ),
        pytest.param(saved_with(version=2), "version", id="version-2"),
        pytest.param(saved_with(version="1"), "version", id="version-text"),
        pytest.param(saved_with(version=True), "version", id="version-true"),
        pytest.param(saved_with(version=1.0), "version", id="version-float"),
        pytest.param(saved_with(version=None), "version", id="version-null"),
    ],
)
async def test_content_of_the_wrong_shape_is_a_session_state_error(
    saved: object, field: str, path: Path
):
    path.write_text(json.dumps(saved))

    with pytest.raises(SessionStateError) as excinfo:
        await SessionFile(path).read()

    cause = excinfo.value.__cause__
    assert type(cause) in {TypeError, ValueError}
    assert field in str(cause)
    assert_names_only_the_file(excinfo.value, "read")


@pytest.mark.asyncio
async def test_a_file_from_the_release_candidate_restores(path: Path):
    path.write_text(RC1_FILE)

    assert await SessionFile(path).read() == SESSION


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "saved",
    [
        without("metadata"),
        saved_with(metadata=None),
        saved_with(metadata={}),
        saved_with(metadata={"camoufox_fingerprint": None}),
    ],
    ids=["no-metadata", "null-metadata", "no-fingerprint", "null-fingerprint"],
)
async def test_a_file_without_a_fingerprint_is_usable(saved: dict[str, Any], path: Path):
    path.write_text(json.dumps(saved | {"a later key": 1}))

    session = await SessionFile(path).read()

    assert session == SessionData(username="user", browser_state=STATE, fingerprint=None)


@pytest.mark.asyncio
async def test_a_missing_file_is_no_session_and_nothing_to_delete(tmp_path: Path):
    """Neither asks first: the answer could be stale, and it hides other failures."""
    for missing in (tmp_path / "session.json", tmp_path / "no-folder" / "session.json"):
        store = SessionFile(missing)
        with (
            patch.object(Path, "exists", side_effect=AssertionError("asked first")),
            patch.object(Path, "is_file", side_effect=AssertionError("asked first")),
        ):
            assert await store.read() is None
            await store.delete()


@pytest.mark.asyncio
async def test_a_delete_removes_what_a_crashed_write_left(path: Path):
    """Each leftover holds the whole session, a live login."""
    store = SessionFile(path)
    await store.write(SESSION)
    # A write whose process dies before it can clean up.
    with (
        patch.object(Path, "replace", side_effect=OSError),
        patch.object(Path, "unlink"),
        pytest.raises(SessionStateError),
    ):
        await store.write(SESSION)
    for name in ("other.json", ".other.json.tmp.abc", "session.json.bak"):
        (path.parent / name).write_text("{}")
    assert len(file_names(path.parent)) == 5

    await store.delete()

    assert file_names(path.parent) == [".other.json.tmp.abc", "other.json", "session.json.bak"]


# --- No file content in an error ---

PLANTED = "planted-cookie-secret"


def in_every_form(error: BaseException) -> Iterator[str]:
    """What a log, a debugger or a crash reporter could take from an error."""
    for form in (error, copy.copy(error), pickle.loads(pickle.dumps(error))):  # noqa: S301 -- the test's own data
        yield repr(form)
        yield str(form)
        yield repr(form.args)
        yield repr(vars(form))
        for name in dir(form):
            if name not in {"__traceback__", "__cause__", "__context__"}:
                yield repr(getattr(form, name))
    yield repr(pickle.dumps(error))


def chain(error: BaseException | None) -> Iterator[BaseException]:
    """The error and every error reachable from it."""
    if error is not None:
        yield error
        yield from chain(error.__cause__)
        if error.__context__ is not error.__cause__:
            yield from chain(error.__context__)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content",
    [
        pytest.param(f'{{"cookies": "{PLANTED}" oops'.encode(), id="json"),
        pytest.param(f'{{"cookies": "{PLANTED}'.encode() + b'\xff"}', id="utf-8"),
        pytest.param(json.dumps(saved_with(username=[PLANTED])).encode(), id="wrong-type"),
        pytest.param(json.dumps(saved_with(version=PLANTED)).encode(), id="version"),
        pytest.param(json.dumps(with_state(cookies=[PLANTED])).encode(), id="cookie"),
        pytest.param(
            json.dumps(saved_with(metadata={"camoufox_fingerprint": PLANTED})).encode(),
            id="fingerprint",
        ),
    ],
)
async def test_no_content_can_be_reached_from_the_error(content: bytes, path: Path):
    path.write_bytes(content)

    with pytest.raises(SessionStateError) as excinfo:
        await SessionFile(path).read()

    errors = list(chain(excinfo.value))
    assert len(errors) > 1
    for error in errors:
        assert [form for form in in_every_form(error) if PLANTED in form] == []
    assert PLANTED not in "".join(traceback.format_exception(excinfo.value))


@pytest.mark.asyncio
async def test_a_json_error_keeps_its_reason_and_position(path: Path):
    path.write_text('{"a":\n "b" oops')

    with pytest.raises(SessionStateError) as excinfo:
        await SessionFile(path).read()

    cause = excinfo.value.__cause__
    assert isinstance(cause, json.JSONDecodeError)
    assert (cause.msg, cause.pos, cause.lineno, cause.colno) == (
        "Expecting ',' delimiter",
        11,
        2,
        6,
    )
    assert str(cause) == "Expecting ',' delimiter: line 2 column 6 (char 11)"


@pytest.mark.asyncio
async def test_a_utf_8_error_keeps_its_reason_and_position(path: Path):
    path.write_bytes(b'{"a": "\xff"}')

    with pytest.raises(SessionStateError) as excinfo:
        await SessionFile(path).read()

    cause = excinfo.value.__cause__
    assert isinstance(cause, UnicodeDecodeError)
    assert cause.args == ("utf-8", b"", 7, 8, "invalid start byte")
    assert (cause.start, cause.end, cause.reason) == (7, 8, "invalid start byte")


# --- Failures of the file system ---

Operation = Callable[[SessionFile], Awaitable[object]]
OPERATIONS: dict[str, Operation] = {
    "read": lambda store: store.read(),
    "write": lambda store: store.write(SESSION),
    "delete": lambda store: store.delete(),
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operation", "target"),
    [
        ("read", "pathlib.Path.open"),
        ("write", "pathlib.Path.mkdir"),
        ("write", "tempfile.mkstemp"),
        ("write", "pathlib.Path.replace"),
        ("delete", "pathlib.Path.unlink"),
    ],
)
async def test_a_refused_operation_is_a_session_state_error(
    operation: str, target: str, path: Path
):
    before = json.dumps(saved_with(username="before"))
    path.write_text(before)
    denied = PermissionError(13, "Permission denied", str(path))

    with patch(target, side_effect=denied), pytest.raises(SessionStateError) as excinfo:
        await OPERATIONS[operation](SessionFile(path))

    assert excinfo.value.__cause__ is denied
    assert_names_only_the_file(excinfo.value, operation)
    assert path.read_text() == before
    assert file_names(path.parent) == ["session.json"]


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", OPERATIONS)
async def test_a_directory_in_the_files_place_is_a_session_state_error(operation: str, path: Path):
    path.mkdir()

    with pytest.raises(SessionStateError) as excinfo:
        await OPERATIONS[operation](SessionFile(path))

    assert isinstance(excinfo.value.__cause__, OSError)
    assert_names_only_the_file(excinfo.value, operation)
    assert file_names(path.parent) == ["session.json"]


@pytest.mark.asyncio
async def test_a_state_that_cannot_be_written_leaves_the_old_file(path: Path):
    path.write_text(RC1_FILE)
    unserialisable = SessionData(
        username="user", browser_state={"cookies": [object()], "origins": []}, fingerprint=None
    )

    with pytest.raises(SessionStateError) as excinfo:
        await SessionFile(path).write(unserialisable)

    assert type(excinfo.value.__cause__) is TypeError
    assert path.read_text() == RC1_FILE
    assert file_names(path.parent) == ["session.json"]


# --- Writing ---


@pytest.mark.asyncio
@pytest.mark.parametrize("fingerprint", [FINGERPRINT, None])
async def test_what_is_written_is_the_format_and_reads_back(
    fingerprint: dict[str, Any] | None, path: Path
):
    session = SessionData(username="user", browser_state=STATE, fingerprint=fingerprint)
    store = SessionFile(path)

    await store.write(session)

    written = json.loads(path.read_text())
    assert written == saved_with(metadata={"camoufox_fingerprint": fingerprint})
    assert type(written["version"]) is int
    assert await store.read() == session


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such mode")
@pytest.mark.parametrize("replaces", [False, True], ids=["new", "replaced"])
async def test_only_the_owner_can_read_or_write_the_file(replaces: bool, path: Path):
    if replaces:
        path.write_text(RC1_FILE)
        path.chmod(0o644)

    await SessionFile(path).write(SESSION)

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.asyncio
async def test_writing_creates_the_folder(tmp_path: Path):
    path = tmp_path / "a" / "b" / "session.json"

    await SessionFile(path).write(SESSION)

    assert await SessionFile(path).read() == SESSION


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operation", "target"),
    [("read", "open"), ("write", "replace"), ("delete", "unlink")],
)
async def test_file_work_stays_off_the_event_loop(operation: str, target: str, path: Path):
    path.write_text(RC1_FILE)
    threads: list[int] = []
    original: Callable[..., object] = getattr(Path, target)

    def recorded(*args: object, **options: object) -> object:
        threads.append(threading.get_ident())
        return original(*args, **options)

    with patch.object(Path, target, recorded):
        await OPERATIONS[operation](SessionFile(path))

    assert threads
    assert threading.get_ident() not in threads


@pytest.mark.asyncio
async def test_a_cancelled_write_does_not_land_after_a_delete(path: Path):
    """Cancelling the caller doesn't stop the write's thread, so the delete waits for it."""
    store = SessionFile(path)
    writing, release, deleting = threading.Event(), threading.Event(), threading.Event()
    make_temporary_file = cast("Callable[..., tuple[int, str]]", tempfile.mkstemp)

    def held(*args: Any, **kwargs: Any) -> tuple[int, str]:
        writing.set()
        assert release.wait(10)
        return make_temporary_file(*args, **kwargs)

    unlink = Path.unlink

    def recorded_unlink(self: Path, missing_ok: bool = False) -> None:
        if self == path:
            deleting.set()
        unlink(self, missing_ok=missing_ok)

    with patch("tempfile.mkstemp", held), patch.object(Path, "unlink", recorded_unlink):
        write = asyncio.create_task(store.write(SESSION))
        assert await asyncio.to_thread(writing.wait, 10)
        write.cancel()
        with pytest.raises(asyncio.CancelledError):
            await write

        delete = asyncio.create_task(store.delete())
        # Without the lock the delete runs now, before the write lands.
        overtook = await asyncio.to_thread(deleting.wait, 0.2)
        release.set()
        await delete

    assert not overtook
    assert file_names(path.parent) == []


# --- The device a login presents ---


@pytest.mark.parametrize(
    ("cookie", "kept"),
    [
        pytest.param({"expires": time.time() + 1e6}, True, id="lasting"),
        pytest.param({"expires": int(time.time()) + 10**6}, True, id="lasting-whole"),
        pytest.param({"expires": time.time() - 1e6}, False, id="expired"),
        pytest.param({"expires": -1}, False, id="session"),
        pytest.param({}, False, id="missing"),
        pytest.param({"expires": None}, False, id="null"),
        pytest.param({"expires": "4000000000"}, False, id="text"),
        pytest.param({"expires": float("nan")}, False, id="nan"),
        pytest.param({"expires": float("inf")}, False, id="infinity"),
    ],
)
def test_the_device_is_its_lasting_cookies_and_every_origin(cookie: dict[str, Any], kept: bool):
    cookie = {"name": "planted"} | cookie
    origins = [{"origin": "https://a.test"}, {"origin": "https://b.test"}]

    device = lasting_device({"cookies": [cookie, COOKIE], "origins": origins})

    assert device == {"cookies": [cookie, COOKIE] if kept else [COOKIE], "origins": origins}


# --- The path ---


def as_str_and_path(text: str) -> list[str | Path]:
    return [text, Path(text)]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home folder of the test's own, with the working folder beside it."""
    home = tmp_path / "home"
    work = tmp_path / "work"
    home.mkdir()
    work.mkdir()
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(home))
    monkeypatch.chdir(work)
    return home


@pytest.mark.asyncio
@pytest.mark.parametrize("given", as_str_and_path("~/folder/s.json"), ids=["str", "path"])
async def test_a_leading_tilde_is_the_home_folder(given: str | Path, home: Path, tmp_path: Path):
    client = FidelityAsyncClient(session_file_path=given)

    assert client.session_file_path == home / "folder" / "s.json"
    await SessionFile(given).write(SESSION)
    assert (home / "folder" / "s.json").exists()
    assert file_names(tmp_path / "work") == []


@pytest.mark.skipif(sys.platform == "win32", reason="Windows guesses another user's folder")
@pytest.mark.parametrize("kind", [str, Path])
def test_a_leading_tilde_with_a_name_is_that_users_home_folder(
    kind: Callable[[str], str | Path], home: Path
):
    """From the user database, not from HOME; the path is only worked out, never written."""
    import pwd  # noqa: PLC0415 -- not on Windows

    user = pwd.getpwuid(os.getuid())

    client = FidelityAsyncClient(session_file_path=kind(f"~{user.pw_name}/x/s.json"))

    assert client.session_file_path == Path(user.pw_dir) / "x" / "s.json"


@pytest.mark.parametrize(
    ("given", "shown"),
    [
        ("./~/s.json", Path("~/s.json")),
        ("folder/~/s.json", Path("folder/~/s.json")),
        ("folder/s.json", Path("folder/s.json")),
        (Path("folder/s.json"), Path("folder/s.json")),
        ("/folder/s.json", Path("/folder/s.json")),
        ("", None),
    ],
)
def test_any_other_path_is_used_as_given(given: str | Path, shown: Path | None, home: Path):
    assert FidelityAsyncClient(session_file_path=given).session_file_path == shown


UNKNOWN_HOME = "~no-such-user-zz/s.json"


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform == "win32", reason="Windows guesses another user's folder")
@pytest.mark.parametrize("given", as_str_and_path(UNKNOWN_HOME), ids=["str", "path"])
@pytest.mark.parametrize("operation", OPERATIONS)
async def test_an_unknown_home_fails_each_operation_and_nothing_else(
    given: str | Path, operation: str, home: Path, tmp_path: Path
):
    store = SessionFile(given)
    assert store.path == Path(UNKNOWN_HOME)

    with pytest.raises(SessionStateError) as excinfo:
        await OPERATIONS[operation](store)

    assert type(excinfo.value.__cause__) is RuntimeError
    assert str(excinfo.value) == f"Cannot {operation} session file s.json"
    assert file_names(tmp_path / "work") == []
