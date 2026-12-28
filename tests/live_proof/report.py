"""What the live proof suite may print, and its verdict.

A check gives a prepared text, or raises. pytest's own output is off, because it shows the
values a failing test compared and the text of every error.
"""

import re
from collections.abc import Generator, Iterable, Sequence
from dataclasses import dataclass
from enum import Enum

import pytest

from pyfidelity import FidelityAPIError, OrderRejectedError

PLUGIN_NAME = "pyfidelity-live-proof"

DIGIT = re.compile(r"\d")
PAGE_ADDRESS = re.compile(r"\w+://\S+")


class CheckFailedError(Exception):
    """A check failed for the reason its text gives, which was written to be printed."""


class Status(Enum):
    """What became of a check."""

    PASSED = "passed"
    FAILED = "failed"
    NOT_RUN = "not run"


@dataclass(frozen=True)
class Check:
    """One check of the gate, as its function's name describes it."""

    name: str
    issue: int
    preview: bool

    @property
    def label(self) -> str:
        """How the check's line names it."""
        return f"#{self.issue} preview" if self.preview else f"#{self.issue}"


class PrivateValues:
    """The private values the run knows, and their removal from a text."""

    def __init__(self) -> None:
        self._patterns: set[str] = set()

    def add(self, *values: str | None) -> None:
        """Remember values. A blank one is ignored."""
        for value in values:
            words = (value or "").split()
            if words:
                # A line's white space is collapsed, so any amount of it matches.
                self._patterns.add(r"\s+".join(re.escape(word) for word in words))

    def remove_from(self, text: str) -> str:
        """Return `text` without any known value, in whatever case it is written."""
        if self._patterns:
            # The longest first, or a short value would leave the rest of a longer one.
            longest_first = sorted(self._patterns, key=len, reverse=True)
            text = re.sub("|".join(longest_first), "[private]", text, flags=re.IGNORECASE)
        return " ".join(text.split())


def quoted(text: str, private: PrivateValues) -> str:
    """Return a text the suite didn't write without private values, digits or addresses."""
    return DIGIT.sub("#", PAGE_ADDRESS.sub("[address]", private.remove_from(text)))


def error_text(error: BaseException, private: PrivateValues) -> str:
    """Return what a line may say of an error.

    For a pyfidelity error that is its class and message without private values, digits or
    page addresses. An OrderRejectedError's message quotes Fidelity's dialog, so only its
    reason is given; for any other exception, only its class.
    """
    name = type(error).__name__
    if isinstance(error, CheckFailedError):
        return private.remove_from(str(error))
    if isinstance(error, OrderRejectedError):
        return f"{name}: {error.reason.value}"
    if isinstance(error, FidelityAPIError):
        # Not str(error), which adds addresses and selectors.
        return f"{name}: {quoted(error.message, private)}"
    return name


class Report:
    """Collects the chosen checks' results and prints a line for each.

    As a pytest plugin it turns each finished check into its line. The checks reach the run
    through it, so without it they don't start.
    """

    def __init__(self, every_check: Sequence[Check], chosen: Iterable[Check]) -> None:
        self.private = PrivateValues()
        self._every_check = every_check
        self._chosen = {check.name: check for check in chosen}
        self._results: dict[str, Status] = {}
        self._passed_text: str | None = None

    def say(self, text: str) -> None:
        """Print one line. Nothing else in the suite prints."""
        print(self.private.remove_from(text), flush=True)  # noqa: T201 -- the suite's output

    def passes(self, text: str) -> None:
        """Take the running check's text for the case that it ends without an error."""
        self._passed_text = text

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_makereport(
        self, item: pytest.Item, call: pytest.CallInfo[None]
    ) -> Generator[None, pytest.TestReport, pytest.TestReport]:
        """Print the check's line when it, or the setup it needs, ends."""
        check = self._chosen.get(item.name)
        if check is not None and check.name not in self._results:
            if call.excinfo is not None:
                self._record_error(check, call.excinfo.value)
            elif call.when == "call":
                self._record_end(check)
        return (yield)

    def pytest_internalerror(self) -> bool:
        """Say that the error was handled: pytest would print its whole traceback."""
        return True

    def _record_error(self, check: Check, error: BaseException) -> None:
        if check.preview and isinstance(error, pytest.skip.Exception):
            self._record(check, Status.NOT_RUN, "no account that can trade was given")
        else:
            self._record(check, Status.FAILED, error_text(error, self.private))

    def _record_end(self, check: Check) -> None:
        text, self._passed_text = self._passed_text, None
        if text is None:
            self._record(check, Status.FAILED, "ended without a result")
        else:
            self._record(check, Status.PASSED, text)

    def _record(self, check: Check, status: Status, text: str) -> None:
        self._passed_text = None
        self._results[check.name] = status
        self.say(f"{check.label} {status.value}: {text}")

    def finish(self) -> bool:
        """Print a line for each chosen check that has none, then the verdict.

        Returns:
            Whether every chosen required check passed and no preview check failed.
        """
        for check in self._chosen.values():
            if check.name not in self._results:
                self._record(check, Status.FAILED, "did not run")

        required = [check for check in self._every_check if not check.preview]
        missing = [
            check.label
            for check in required
            if check.name in self._chosen and self._results[check.name] is not Status.PASSED
        ]
        not_chosen = [check.label for check in required if check.name not in self._chosen]
        verdict = (
            f"Required checks that did not pass: {', '.join(missing)}."
            if missing
            else "Every required check passed."
            if not not_chosen
            else "Every required check that was chosen passed."
        )
        if not_chosen:
            verdict += f" Not chosen: {', '.join(not_chosen)}."
        self.say(verdict)
        return not missing and Status.FAILED not in self._results.values()
