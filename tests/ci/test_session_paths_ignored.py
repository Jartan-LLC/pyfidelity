"""Every session file the documented examples create is ignored by git (#191).

A session file holds a live login, so `git add .` must not stage the one a reader gets by
running an example in a clone. An example that names a new path needs a rule in `.gitignore`.
"""

import ast
import asyncio
import os
import re
import subprocess
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

from pyfidelity._core.session import SessionData, SessionFile

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
RULES = (ROOT / ".gitignore").read_text(encoding="utf-8")

SESSION_PATH = re.compile(
    r"""session_file_path\s*=\s*(?:Path\(\s*)?(?P<quote>["'])(?P<path>[^"'\n]+)(?P=quote)"""
)


def git(folder: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    # GIT_DIR and GIT_INDEX_FILE, which a git hook sets, would point git at another repository.
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    return subprocess.run(  # noqa: S603 -- git with test-owned arguments
        ["git", *args],  # noqa: S607 -- the git on PATH, as a contributor uses
        cwd=folder,
        env=env,
        input=stdin,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )


def documented_paths() -> dict[str, list[str]]:
    """The session paths the docs and docstrings name, each with the files that name it."""
    # CHANGELOG.md and specs/ record the past; nobody runs their examples.
    pathspecs = ["*.md", "src/*.py", ":(exclude)specs/", ":(exclude)CHANGELOG.md"]
    listed = git(ROOT, "ls-files", "-z", "--", *pathspecs)
    assert listed.returncode == 0, listed.stderr
    documented: dict[str, list[str]] = {}
    for name in listed.stdout.split("\0")[:-1]:
        text = (ROOT / name).read_text(encoding="utf-8")
        for path in sorted(session_paths(docstrings(text) if name.endswith(".py") else text)):
            documented.setdefault(path, []).append(name)
    return documented


def docstrings(source: str) -> str:
    documented = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    nodes = [node for node in ast.walk(ast.parse(source)) if isinstance(node, documented)]
    return "\n".join(ast.get_docstring(node) or "" for node in nodes)


def session_paths(text: str) -> set[str]:
    """The strings given to ``session_file_path=``, bare or as the first one in ``Path(...)``.

    A path held in a variable or an f-string escapes the scan. Of a path joined from parts,
    only the first part is read.
    """
    return {match["path"] for match in SESSION_PATH.finditer(text)}


def unignored(paths: Iterable[str], rules: str, folder: Path) -> list[str]:
    """The ``paths`` inside a repository that its ``.gitignore``, holding ``rules``, misses.

    The repository is a new one in ``folder``, so a tracked file or the developer's own
    excludes can't change the answer.
    """
    inside = [path for path in paths if not path.startswith(("~", "/"))]
    created = git(folder, "init", "--quiet", "--template=")
    assert created.returncode == 0, created.stderr
    (folder / ".gitignore").write_text(rules, encoding="utf-8")
    # Without the option, git reads the user's own ignore file.
    check = ["-c", "core.excludesFile=", "check-ignore", "-z", "--stdin"]
    checked = git(folder, *check, stdin="".join(f"{path}\0" for path in inside))
    assert checked.returncode in {0, 1}, checked.stderr
    ignored = checked.stdout.split("\0")
    return [path for path in inside if path not in ignored]


def temporary_name(folder: Path) -> str:
    """The name of the file the session store writes before it becomes ``session.json``."""
    make_temporary_file = cast("Callable[..., tuple[int, str]]", tempfile.mkstemp)
    names: list[str] = []

    def recorded(**options: object) -> tuple[int, str]:
        fd, name = make_temporary_file(**options)
        names.append(Path(name).name)
        return fd, name

    empty = SessionData(username="", browser_state={}, fingerprint=None)
    with patch("tempfile.mkstemp", recorded):
        asyncio.run(SessionFile(folder / "session.json").write(empty))
    assert len(names) == 1, "the session store made no temporary file with mkstemp()"
    return names[0]


def test_every_documented_session_path_is_ignored(tmp_path: Path) -> None:
    documented = documented_paths()
    assert documented, "the scan found no session path in the docs"
    missed = [
        f"{path} (in {', '.join(documented[path])})"
        for path in unignored(documented, RULES, tmp_path)
    ]
    assert not missed, f"no rule in .gitignore covers {'; '.join(missed)}"


@pytest.mark.parametrize("folder", ["", "examples/nested/"])
def test_the_session_file_and_its_temporary_file_are_ignored_in_any_folder(
    tmp_path: Path, folder: str
) -> None:
    names = ["session.json", temporary_name(tmp_path)]
    assert unignored([folder + name for name in names], RULES, tmp_path) == []


def test_only_a_path_inside_the_repository_with_no_rule_is_reported(tmp_path: Path) -> None:
    # GIVEN the repository's rules without the one for session.json
    rules = "\n".join(rule for rule in RULES.splitlines() if rule != "session.json")
    paths = ["session.json", "~/s.json", "/var/s.json", "sessions/a.json"]
    # THEN neither the paths elsewhere nor the one another rule covers is reported
    assert unignored(paths, rules, tmp_path) == ["session.json"]


def test_a_developers_own_rule_does_not_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # GIVEN a user-wide ignore file, where git looks for it when no config names another
    home = tmp_path / "home"
    (home / "git").mkdir(parents=True)
    (home / "git" / "ignore").write_text("personal.json\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    # THEN a path that only it ignores is reported
    assert unignored(["personal.json"], RULES, tmp_path) == ["personal.json"]


@pytest.mark.parametrize(
    "text",
    [
        pytest.param('Client(session_file_path=Path("s.json"))', id="Path"),
        pytest.param('Client(session_file_path="s.json")', id="double quotes"),
        pytest.param("Client(session_file_path='s.json')", id="single quotes"),
        pytest.param(
            'Client(\n    session_file_path=Path(\n        "s.json"\n    ),\n)',
            id="split over lines",
        ),
    ],
)
def test_a_documented_path_is_found(text: str) -> None:
    assert session_paths(text) == {"s.json"}


@pytest.mark.parametrize(
    "text",
    [
        pytest.param('Pass `session_file_path` to keep the "device".', id="prose"),
        pytest.param(
            'session_file_path: str | Path | None = None, name: str = "s"', id="signature"
        ),
    ],
)
def test_text_that_gives_no_path_is_left_out(text: str) -> None:
    assert session_paths(text) == set()


def test_only_docstrings_are_read_from_source() -> None:
    source = '''
"""session_file_path="module.json" """
client = Client(session_file_path="code.json")

class Client:
    """session_file_path="class.json" """

    def method(self):
        """session_file_path="method.json" """

    async def coroutine(self):
        """session_file_path="coroutine.json" """
'''
    assert session_paths(docstrings(source)) == {
        "module.json",
        "class.json",
        "method.json",
        "coroutine.json",
    }
