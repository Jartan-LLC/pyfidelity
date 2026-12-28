"""The session file: what it holds, and reading, writing and deleting it.

No other module knows the file's format or touches the file.
"""

import asyncio
import contextlib
import glob
import json
import math
import os
import tempfile
import threading
import time
from collections.abc import Generator
from dataclasses import dataclass
from json import JSONDecodeError
from pathlib import Path
from typing import Any, Literal, cast

from pyfidelity.exceptions import SessionStateError

# Written so that a release that reads another format can tell the files apart.
_FORMAT_VERSION = 1


@dataclass(kw_only=True)
class SessionData:
    """A login that can be restored: whose it is, and the device that holds it.

    Attributes:
        username: The Fidelity username that logged in.
        browser_state: Playwright's storage state: a "cookies" and an "origins" list.
        fingerprint: The Camoufox fingerprint of the browser, or None if none was saved.
    """

    username: str
    browser_state: dict[str, Any]
    fingerprint: dict[str, Any] | None

    def __repr__(self) -> str:
        """Show the class name only: the browser state holds live login cookies."""
        return f"{type(self).__name__}()"


def lasting_device(browser_state: dict[str, Any]) -> dict[str, Any]:
    """Return the part of a browser state that outlasts a browser restart.

    A real browser keeps its persistent cookies after a session ends, so Fidelity
    recognizes it as a returning device. Logging in from an empty cookie jar looks like a
    new device every time, and Fidelity rate-limits those logins.

    Args:
        browser_state: Playwright's storage state, from the session file or a browser.

    Returns:
        A storage state with every origin and the cookies that haven't expired. Session
        cookies are left out, the old login among them, and so is a cookie whose expiry
        is no usable number.
    """
    now = time.time()
    return {
        "cookies": [c for c in browser_state["cookies"] if _outlasts(c.get("expires"), now)],
        "origins": browser_state["origins"],
    }


def _outlasts(expires: object, now: float) -> bool:
    return isinstance(expires, int | float) and now < expires < math.inf


class SessionFile:
    """One session file on disk.

    Every failure to read, decode, write or delete it is a SessionStateError whose
    `__cause__` is the original error. None of them holds any of the file's content.

    Args:
        path: Where the file is or will be. Nothing looks at it until read(), write() or
            delete().

    Attributes:
        path: Where the file is, a leading "~" or "~user" expanded. As given when that
            home folder can't be found; read(), write() and delete() then raise.
    """

    def __init__(self, path: str | Path):
        """Take the path the class docstring describes, without looking at the file."""
        self.path = Path(path)
        self._unknown_home: Exception | None = None
        # Asked of what was given: Path("./~/x") is Path("~/x"), and "./~/x" is no home folder.
        if str(path).startswith("~"):
            try:
                self.path = self.path.expanduser()
            except (RuntimeError, ValueError) as e:
                self._unknown_home = e
        # Held in the worker thread, which a cancelled write outlives: a delete that
        # follows must wait, or the write puts the login back.
        self._lock = threading.Lock()

    async def read(self) -> SessionData | None:
        """Read the saved session.

        Returns:
            The session, or None if there is no file.

        Raises:
            SessionStateError: If the file can't be read, or isn't a session file this
                version can use.
        """
        return await asyncio.to_thread(self._read)

    async def write(self, session: SessionData) -> None:
        """Replace the file with `session`, creating its folder.

        Only the file's owner can read or write it. If the write fails or the process
        crashes, the old file stays.

        Args:
            session: The session to save.

        Raises:
            SessionStateError: If the file can't be written.
        """
        await asyncio.to_thread(self._write, session)

    async def delete(self) -> None:
        """Delete the file, if there is one, and any copy a crashed write left beside it.

        Raises:
            SessionStateError: If a file can't be deleted.
        """
        await asyncio.to_thread(self._delete)

    def _read(self) -> SessionData | None:
        with self._lock, self._failures_converted("read"):
            try:
                text = self.path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return None
            return _decoded(text)

    def _write(self, session: SessionData) -> None:
        with self._lock, self._failures_converted("write"):
            folder = self.path.parent
            folder.mkdir(parents=True, exist_ok=True)
            # mkstemp() makes the file readable and writable by its owner only.
            fd, name = tempfile.mkstemp(dir=folder, prefix=self._temporary_prefix)
            temporary = Path(name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(_encoded(session), f, indent=2)
                temporary.replace(self.path)
            except BaseException:
                # Keep the original error, not a cleanup failure
                with contextlib.suppress(OSError):
                    temporary.unlink()
                raise

    def _delete(self) -> None:
        with self._lock, self._failures_converted("delete"):
            self.path.unlink(missing_ok=True)
            # Each holds the whole session, a live login.
            for leftover in self.path.parent.glob(glob.escape(self._temporary_prefix) + "*"):
                leftover.unlink(missing_ok=True)

    @property
    def _temporary_prefix(self) -> str:
        return f".{self.path.name}.tmp."

    @contextlib.contextmanager
    def _failures_converted(self, operation: Literal["read", "write", "delete"]) -> Generator[None]:
        failed = f"Cannot {operation} session file {self.path.name}"
        if self._unknown_home is not None:
            raise SessionStateError(failed) from self._unknown_home
        try:
            yield
        except Exception as e:
            _drop_input(e)
            raise SessionStateError(failed) from e


def _drop_input(error: Exception) -> None:
    """Remove the input a decode error keeps, which here is live login cookies."""
    if isinstance(error, JSONDecodeError):
        error.doc = ""
    elif isinstance(error, UnicodeDecodeError):
        error.object = b""
        error.args = (error.encoding, b"", error.start, error.end, error.reason)


def _encoded(session: SessionData) -> dict[str, object]:
    return {
        "version": _FORMAT_VERSION,
        "username": session.username,
        "browser_state": session.browser_state,
        "metadata": {"camoufox_fingerprint": session.fingerprint},
    }


def _decoded(text: str) -> SessionData:
    """Read the file's text, ignoring keys it doesn't know, which some saved files hold.

    Text that is no session file raises ValueError or TypeError, for _failures_converted().
    """
    saved = _object(json.loads(text), "the session file")

    version = saved.get("version", _FORMAT_VERSION)
    # Not by == alone: True and 1.0 equal 1.
    if type(version) is not int or version != _FORMAT_VERSION:
        raise ValueError(f"version is not {_FORMAT_VERSION}")

    username = _required(saved, "username")
    if not isinstance(username, str):
        raise TypeError("username is not text")

    browser_state = _object(_required(saved, "browser_state"), "browser_state")
    for cookie in _list(_required(browser_state, "cookies"), "cookies"):
        _object(cookie, "an entry of cookies")
    _list(_required(browser_state, "origins"), "origins")

    return SessionData(
        username=username, browser_state=browser_state, fingerprint=_saved_fingerprint(saved)
    )


def _saved_fingerprint(saved: dict[str, Any]) -> dict[str, Any] | None:
    metadata = saved.get("metadata")
    if metadata is None:
        return None
    fingerprint = _object(metadata, "metadata").get("camoufox_fingerprint")
    return None if fingerprint is None else _object(fingerprint, "camoufox_fingerprint")


# These name the field in their errors, never its value: it may be a login cookie.


def _required(holder: dict[str, Any], field: str) -> object:
    if field not in holder:
        raise ValueError(f"{field} is missing")
    return holder[field]


def _object(value: object, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{field} is not an object")
    return cast("dict[str, Any]", value)


def _list(value: object, field: str) -> list[object]:
    if not isinstance(value, list):
        raise TypeError(f"{field} is not a list")
    return cast("list[object]", value)
