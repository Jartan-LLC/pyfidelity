"""The command `python -m tests.live_proof`: its options, its inputs and the start of pytest."""

import argparse
import asyncio
import inspect
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

from pyfidelity import FidelityAsyncClient
from tests.integration.credentials import get_credentials
from tests.live_proof import check_gate
from tests.live_proof.gate import AskCode, ClientFactory, Clock, Gate, GatePlugin, Inputs
from tests.live_proof.report import PLUGIN_NAME, Check, Report

SESSION_FILE = "live_proof_session.json"
CHECK_NAME = re.compile(r"test_(preview_)?(\d+)_")


async def ask_on_terminal(prompt: str) -> str:
    """Read a line from the terminal while the browser's event loop goes on."""
    loop = asyncio.get_running_loop()
    answer: asyncio.Future[str] = loop.create_future()

    def settle(typed: str | None) -> None:
        if answer.done():
            return
        if typed is None:
            answer.set_exception(EOFError())
        else:
            answer.set_result(typed)

    def read() -> None:
        try:
            typed = input(prompt)
        except (EOFError, OSError, UnicodeDecodeError):
            typed = None
        loop.call_soon_threadsafe(settle, typed)

    # Not asyncio.to_thread(): its thread would keep the run from ending after Ctrl-C until
    # Enter is pressed.
    threading.Thread(target=read, daemon=True).start()
    return await answer


def every_check() -> list[Check]:
    """Return the checks of check_gate.py in the order written there."""
    lines: dict[Check, int] = {}
    for name, function in inspect.getmembers(check_gate, inspect.isfunction):
        named = CHECK_NAME.match(name)
        if named is not None:
            check = Check(name, int(named[2]), preview=named[1] is not None)
            lines[check] = function.__code__.co_firstlineno
    return sorted(lines, key=lines.__getitem__)


def session_path(given: str | None) -> Path:
    """Return where the session file goes.

    Raises:
        ValueError: If the path given is a folder, or is inside the repository and outside the
            ignored folder for sessions.
    """
    repository = Path(__file__).resolve().parents[2]
    ignored = (repository / "tests" / "integration" / ".session").resolve()
    if given is None:
        return ignored / SESSION_FILE
    try:
        # Resolved, so that a link can't lead into the repository.
        path = Path(given).expanduser().resolve()
    except RuntimeError as error:
        raise ValueError("--session: that home folder can't be found") from error
    if path.is_dir():
        raise ValueError("--session: name a file, not a folder")
    if path.is_relative_to(repository) and not path.is_relative_to(ignored):
        raise ValueError(
            "--session: inside the repository only tests/integration/.session/ is allowed,"
            " as git ignores it"
        )
    return path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tests.live_proof",
        description="Run the live checks against Fidelity. Read tests/live_proof/README.md first.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "issue", nargs="*", type=int, help="run only these issues' checks; all without one"
    )
    parser.add_argument("--session", metavar="PATH", help="where the session file goes")
    parser.add_argument("--show-browser", action="store_true", help="show the browser's window")
    return parser


def _account(given: str | None) -> str | None:
    return (given or "").strip() or None


def main(
    arguments: Sequence[str] | None = None,
    *,
    make_client: ClientFactory = FidelityAsyncClient,
    ask_code: AskCode = ask_on_terminal,
    clock: Clock = time.monotonic,
) -> int:
    """Run the chosen checks and print a line for each.

    Args:
        arguments: The command line's arguments; the process's own if None.
        make_client: Makes the client. Tests replace it.
        ask_code: Asks the operator for the SMS code. Tests replace it.
        clock: Tells the seconds. Tests replace it.

    Returns:
        The exit code: zero only if every chosen required check passed and no preview check
        failed.
    """
    parser = _parser()
    options = parser.parse_args(arguments)
    checks = every_check()
    issues: set[int] = set(options.issue)
    unknown = issues - {check.issue for check in checks}
    if unknown:
        parser.error(f"no check for issue {', '.join(str(issue) for issue in sorted(unknown))}")
    try:
        path = session_path(options.session)
    except ValueError as error:
        parser.error(str(error))

    chosen = [check for check in checks if not issues or check.issue in issues]
    inputs = Inputs(
        credentials=get_credentials(),
        session_path=path,
        account=_account(os.environ.get("PYFIDELITY_LIVE_PROOF_ACCOUNT")),
        trading_account=_account(os.environ.get("PYFIDELITY_LIVE_PROOF_TRADING_ACCOUNT")),
        headless=not options.show_browser,
        can_answer=sys.stdin is not None and sys.stdin.isatty(),
        asks_for_code=any(check.name.startswith("test_204_") for check in chosen),
    )
    report = Report(checks, chosen)
    if inputs.credentials is not None:
        report.private.add(inputs.credentials.username, inputs.credentials.password)
    report.private.add(inputs.account, inputs.trading_account)
    if options.session:
        report.private.add(options.session, str(path), path.name)

    _run_pytest(
        [check.name for check in chosen],
        report,
        GatePlugin(
            lambda: Gate(inputs, report, make_client=make_client, ask_code=ask_code, clock=clock)
        ),
    )
    return 0 if report.finish() else 1


def _run_pytest(names: list[str], report: Report, plugin: GatePlugin) -> None:
    # An option in it, such as --junitxml, would write every error's text to a file.
    os.environ.pop("PYTEST_ADDOPTS", None)
    # Without a handler, logging prints a WARNING or above to the terminal. This one stays
    # after the run, as asyncio logs a lost exception when the program ends.
    logging.getLogger().addHandler(logging.NullHandler())

    class Registration:
        """Registers the runner's plugin under the name the checks look for."""

        def pytest_configure(self, config: pytest.Config) -> None:
            config.pluginmanager.register(plugin, PLUGIN_NAME)

    module = Path(__file__).with_name("check_gate.py")
    pytest.main(
        # Nothing of pytest's own is printed or written, and the prompt reaches the terminal.
        ["-s", "-p", "no:terminal", "-p", "no:cacheprovider"]
        + [f"{module}::{name}" for name in names],
        plugins=[report, Registration()],
    )
