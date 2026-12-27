"""The documented sign-in examples, run from their source (#147).

Fidelity rate-limits logins, so every example that signs in restores the saved session
first and logs in only when load_session() returns False. The tests find each Python
example in the docs and the client's docstring that builds a client and calls login(), and
run it in an empty folder. load_session() is the real one; the login, 2FA and data methods
are replaced by recorders, so no browser starts. The 2FA tests also check that an example asks
for a text only when the notification failed or SMS is the way in, and for a code only once
there is one to enter (#203, #204).
"""

import ast
import asyncio
import functools
import inspect
import re
import textwrap
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple
from unittest.mock import AsyncMock

import pytest

import pyfidelity
from pyfidelity import (
    AppNotificationFailedError,
    AppNotificationRequiredError,
    FidelityAsyncClient,
    RateLimitedError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    TwoFactorCodeRejectedError,
)
from pyfidelity._core.auth import AsyncAuthModule
from tests.test_public_api import PYTHON_BLOCK
from tests.test_session_persistence import write_restorable_session

pytestmark = [pytest.mark.unit, pytest.mark.auth]

ROOT = Path(__file__).parent.parent
DOCSTRING = "docstring"
PAGES = {
    page.relative_to(ROOT).as_posix(): page
    for page in (
        ROOT / "README.md",
        *sorted((ROOT / "docs").glob("*.md")),
        *sorted((ROOT / "docs" / "development").glob("*.md")),
    )
}
# A literal block: `::` at the end of a line opens it, and the next line indented no further
# than that one ends it.
LITERAL_BLOCK = re.compile(r"^([ ]*)(?:\S.*)?::\n\n((?:\1[ ]+\S.*\n|[ ]*\n)+)", re.MULTILINE)

SIGN_IN = {"load_session", "login", "confirm_2fa", "request_sms_code", "submit_2fa", "input"}
READS = {"get_accounts", "get_simple_accounts"}


def signs_in(example: str) -> bool:
    return bool(re.search(r"\bFidelityAsyncClient\(", example) and re.search(r"\.login\(", example))


def docstring_blocks(docstring: str) -> list[str]:
    return [textwrap.dedent(block) for _indent, block in LITERAL_BLOCK.findall(f"{docstring}\n")]


def sign_in_examples() -> dict[str, list[str]]:
    """The examples that sign in, by where they stand."""
    found = {
        name: [
            block
            for block in map(textwrap.dedent, PYTHON_BLOCK.findall(page.read_text("utf-8")))
            if signs_in(block)
        ]
        for name, page in PAGES.items()
    }
    docstring = inspect.getdoc(FidelityAsyncClient) or ""
    found[DOCSTRING] = [block for block in docstring_blocks(docstring) if signs_in(block)]
    return found


EXAMPLES = sign_in_examples()
each_example = pytest.mark.parametrize(
    "example",
    [
        pytest.param(example, id=f"{place}-{number}")
        for place, examples in EXAMPLES.items()
        for number, example in enumerate(examples, 1)
    ],
)


class Run(NamedTuple):
    """What an example called, in order, and the exception that left it."""

    calls: list[str]
    error: Exception | None

    @property
    def sign_in(self) -> list[str]:
        return [name for name in self.calls if name in SIGN_IN]


type RunExample = Callable[..., Run]


@pytest.fixture
def run_example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RunExample:
    """Runs an example, with a saved session Fidelity accepts or with no session file.

    `raises` gives the errors a method raises, one per call; the calls after them succeed.
    """
    monkeypatch.chdir(tmp_path)

    def run(
        example: str,
        *,
        restores: bool = False,
        raises: dict[str, Sequence[Exception]] | None = None,
        text_sent: bool = True,
        **names: object,
    ) -> Run:
        calls: list[str] = []

        def record(name: str, result: object = None) -> Callable[..., Any]:
            method = getattr(FidelityAsyncClient, name)
            errors = iter((raises or {}).get(name, ()))

            @functools.wraps(method)
            async def recorder(*args: object, **options: object) -> object:
                inspect.signature(method).bind(*args, **options)
                # Saving is the default, so an example that asks for it says too much.
                assert "save_session" not in options
                calls.append(name)
                if error := next(errors, None):
                    raise error
                return result

            return recorder

        load_session = FidelityAsyncClient.load_session

        async def recorded_load(client: FidelityAsyncClient) -> bool:
            calls.append("load_session")
            if restores and client.session_file_path:
                write_restorable_session(client.session_file_path)
            return await load_session(client)

        replacements = {
            "load_session": recorded_load,
            "login": record("login"),
            "confirm_2fa": record("confirm_2fa"),
            "request_sms_code": record("request_sms_code", result=text_sent),
            "submit_2fa": record("submit_2fa"),
            **{name: record(name, result=()) for name in READS},
        }

        def recorded_input(_prompt: str = "") -> str:
            calls.append("input")
            return "123456"

        with monkeypatch.context() as patched:
            for name, replacement in replacements.items():
                patched.setattr(FidelityAsyncClient, name, replacement)
            patched.setattr(
                AsyncAuthModule, "restore_from_session", AsyncMock(return_value=restores)
            )
            try:
                execute(example, {"input": recorded_input, **names})
            except Exception as error:
                return Run(calls, error)
        return Run(calls, None)

    return run


def execute(example: str, given: dict[str, object]) -> None:
    """Run an example as a program, with the names it takes for granted."""
    names: dict[str, Any] = {name: getattr(pyfidelity, name) for name in pyfidelity.__all__}
    names |= {
        "__name__": "__main__",
        "username": "user",
        "password": "password",
    }
    names |= given
    code = compile(example, "<example>", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    result = eval(code, names)  # noqa: S307 -- the project's own documentation
    if inspect.iscoroutine(result):
        asyncio.run(result)


def test_the_sign_in_examples_are_found():
    assert len(EXAMPLES["README.md"]) >= 1
    assert len(EXAMPLES["docs/getting-started.md"]) >= 1
    assert len(EXAMPLES["docs/exceptions.md"]) >= 2
    assert len(EXAMPLES[DOCSTRING]) >= 2


@each_example
def test_an_example_logs_in_on_a_first_run(example: str, run_example: RunExample):
    run = run_example(example)

    assert run.error is None
    assert run.sign_in == ["load_session", "login"]


@each_example
def test_an_example_does_not_log_in_when_the_session_restores(
    example: str, run_example: RunExample
):
    run = run_example(example, restores=True)

    assert run.error is None
    assert run.sign_in == ["load_session"]


PUSH = [AppNotificationRequiredError()]


@each_example
def test_an_example_waits_for_the_push_before_anything_else(example: str, run_example: RunExample):
    run = run_example(example, raises={"login": PUSH})

    assert run.error is None
    # No input() before the wait: confirm_2fa() does the waiting.
    assert run.sign_in == ["load_session", "login", "confirm_2fa"]


@each_example
@pytest.mark.parametrize("refusal", [AppNotificationRequiredError(), AppNotificationFailedError()])
@pytest.mark.parametrize("text_sent", [True, False], ids=["text-sent", "approved-meanwhile"])
def test_an_example_asks_for_a_text_after_a_push_without_an_approval(
    example: str, refusal: Exception, text_sent: bool, run_example: RunExample
):
    raises = {"login": PUSH, "confirm_2fa": [refusal]}
    run = run_example(example, raises=raises, text_sent=text_sent)

    assert run.error is None
    finish = ["input", "submit_2fa"] if text_sent else ["confirm_2fa"]
    assert run.sign_in == ["load_session", "login", "confirm_2fa", "request_sms_code", *finish]


@each_example
@pytest.mark.parametrize("asked", [SMSCodeRequiredError(), AppNotificationFailedError()])
@pytest.mark.parametrize("text_sent", [True, False], ids=["text-sent", "already-logged-in"])
def test_an_example_asks_for_the_text_when_sms_is_the_way_in(
    example: str, asked: Exception, text_sent: bool, run_example: RunExample
):
    run = run_example(example, raises={"login": [asked]}, text_sent=text_sent)

    assert run.error is None
    finish = ["input", "submit_2fa"] if text_sent else ["confirm_2fa"]
    assert run.sign_in == ["load_session", "login", "request_sms_code", *finish]


@each_example
def test_an_example_goes_straight_to_an_authenticator_apps_code(
    example: str, run_example: RunExample
):
    run = run_example(example, raises={"login": [TOTPCodeRequiredError()]})

    assert run.error is None
    assert run.sign_in == ["load_session", "login", "input", "submit_2fa"]


@each_example
def test_no_example_sleeps(example: str):
    assert "sleep" not in example


def test_the_rejected_code_recipe_asks_again(run_example: RunExample):
    blocks = PYTHON_BLOCK.findall(PAGES["docs/exceptions.md"].read_text("utf-8"))
    (recipe,) = [block for block in blocks if "TwoFactorCodeRejectedError" in block]
    rejected = TwoFactorCodeRejectedError("Fidelity rejected the 2FA code")

    run = run_example(recipe, raises={"submit_2fa": [rejected]}, client=FidelityAsyncClient())

    assert run.error is None
    assert run.sign_in == ["input", "submit_2fa", "input", "submit_2fa"]


def test_the_rate_limit_recipe_tries_one_login_and_lets_the_refusal_out(run_example: RunExample):
    page = PAGES["docs/exceptions.md"].read_text("utf-8")
    section = page.partition("\n### Rate Limiting\n")[2]
    recipe = next(block for block in PYTHON_BLOCK.findall(section) if signs_in(block))
    refused = RateLimitedError("Fidelity is refusing logins")

    run = run_example(recipe, raises={"login": [refused]})

    assert run.error is refused
    assert run.sign_in == ["load_session", "login"]


def test_getting_started_reads_balances_without_the_positions(run_example: RunExample):
    (example,) = EXAMPLES["docs/getting-started.md"]

    assert run_example(example).calls == ["load_session", "login", "get_simple_accounts"]


LOGS_IN_FIRST = """
async with FidelityAsyncClient(session_file_path="session.json") as client:
    await client.login(username, password)
"""
CATCHES_INSTEAD_OF_TESTING = """
async with FidelityAsyncClient(session_file_path="session.json") as client:
    try:
        await client.load_session()
    except AuthenticationError:
        await client.login(username, password)
"""
HAS_NO_SESSION_PATH = """
async with FidelityAsyncClient() as client:
    if not await client.load_session():
        await client.login(username, password)
"""


def test_a_wrong_order_is_reported(run_example: RunExample):
    assert run_example(LOGS_IN_FIRST).sign_in == ["login"]
    # On a first run load_session() returns False, so nothing is caught and no login happens.
    assert run_example(CATCHES_INSTEAD_OF_TESTING).sign_in == ["load_session"]
    assert isinstance(run_example(HAS_NO_SESSION_PATH).error, pyfidelity.SessionStateError)


def test_a_short_snippet_and_an_example_without_a_login_are_no_sign_in_example():
    assert signs_in(LOGS_IN_FIRST)
    assert signs_in("client = FidelityAsyncClient()\nawait client.login(u, p)\n")
    assert not signs_in("await client.login(username, password)\n")
    assert not signs_in("client = FidelityAsyncClient(headless=False)\n")


def test_each_literal_block_of_a_docstring_is_an_example():
    docstring = (
        "Do.\n\nExample:\n    One::\n\n        a = 1\n\n        b = 2\n\n    Two::\n\n        c = 3"
    )

    assert [block.split() for block in docstring_blocks(docstring)] == [
        ["a", "=", "1", "b", "=", "2"],
        ["c", "=", "3"],
    ]
