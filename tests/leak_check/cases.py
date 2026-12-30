"""Every case of the leak check: how to bring one public call to one outcome.

A call is named as tests/public_api/ names it. To add a call, give it a success case that
declares the kinds of Playwright operation it uses, pass that case to failing_steps(), and
add a case per class its Raises section names. What a leak is, is the inspector's business.
"""

import asyncio
import contextlib
import gc
import inspect
import json
import logging
import tempfile
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from json import JSONDecodeError
from pathlib import Path
from typing import Any, Literal, NamedTuple

from playwright.async_api import Browser

import pyfidelity
from pyfidelity import (
    AccountError,
    AccountPageChangedError,
    AppNotificationFailedError,
    AppNotificationRequiredError,
    AuthenticationError,
    BrowserError,
    BrowserTimeoutError,
    FidelityAsyncClient,
    InvalidCredentialsError,
    LoginPageChangedError,
    Order,
    OrderAction,
    OrderMayBePlacedError,
    OrderOutcome,
    OrderRejectedError,
    OrderType,
    RateLimitedError,
    SessionExpiredError,
    SessionStateError,
    SMSCodeRequiredError,
    SymbolNotFoundError,
    TicketMismatchError,
    TOTPCodeRequiredError,
    TradingError,
    TradingPageChangedError,
    TwoFactorCodeRejectedError,
    TwoFactorRequiredError,
    ValidationError,
)
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.login_page import LoginPage
from pyfidelity._pages import accounts, session, ticket
from pyfidelity._settings import ClientSettings
from tests import skip_if_camoufox_not_fetched
from tests.leak_check import planted
from tests.leak_check.fakes import (
    FAILURES,
    Answer,
    FakeBrowser,
    FakeSite,
    OperationKind,
    Operations,
    Part,
    PlaywrightTimeoutError,
    SharedBrowser,
    TicketSite,
    launching,
    on_a_host_that_cannot_exist,
    saved_cookie,
)
from tests.leak_check.inspector import (
    Finding,
    Record,
    captured_records,
    search_raised,
    search_returned,
)
from tests.mocked_ticket import preview_html, preview_rows

# --- What a case is ---


@dataclass
class Stage:
    """What one case runs on. Its client is new, and saves its session to `session_file`."""

    site: FakeSite | TicketSite
    session_file: Path
    client: FidelityAsyncClient = field(init=False)

    def __post_init__(self) -> None:
        self.new_client()

    def new_client(self, *, element_timeout_ms: int = 10_000) -> None:
        # Fake pages change at once, so a page that never does needn't be waited for.
        page_load_timeout_ms = 50 if isinstance(self.site, FakeSite) else 30_000
        self.client = FidelityAsyncClient(
            session_file_path=self.session_file,
            page_load_timeout_ms=page_load_timeout_ms,
            element_timeout_ms=element_timeout_ms,
        )

    @property
    def pages(self) -> FakeSite:
        assert isinstance(self.site, FakeSite)
        return self.site

    @property
    def ticket(self) -> TicketSite:
        assert isinstance(self.site, TicketSite)
        return self.site

    def save(self, *, cookie: Mapping[str, object] | None = None, tail: bytes = b"") -> None:
        """Write a planted session file, with `tail` after its text."""
        saved = {
            "version": 1,
            "username": planted.USERNAME,
            "browser_state": {"cookies": [cookie or saved_cookie()], "origins": []},
            "metadata": {
                "camoufox_fingerprint": {"navigator.userAgent": planted.FINGERPRINT},
            },
        }
        self.session_file.write_bytes(json.dumps(saved).encode() + tail)


type Step = Callable[[Stage], object]


class Fault(NamedTuple):
    """An operation that goes wrong, by its place among the same call's successful run."""

    base: "Case"
    kind: OperationKind
    which: Literal["first", "last"]
    part: Part = "call"
    cancels: bool = False


@dataclass(frozen=True, eq=False)
class Case:
    """One call brought to one outcome.

    Attributes:
        call: The call, as the snapshot names it.
        outcome: The outcome, for people.
        run: Makes the call.
        raises: Exactly the class that is raised, or None for a result.
        cause: Exactly the class of the raised exception's cause, if it matters.
        arrange: What comes before the call. It isn't searched.
        looked_at: What the library must have used of what the site and the case planted.
        proof: Why the outcome alone shows that the library read what was planted, or that
            the call takes nothing private. For a case without `looked_at`.
        holds: Whether the stage and the result are as they should be.
        uses: The kinds of operation the call uses, exactly. Set for one success case of
            each call.
        fault: What goes wrong in the browser.
        in_camoufox: Whether the call runs on the synthetic trade ticket in Camoufox.
    """

    call: str
    outcome: str
    run: Step
    raises: type[BaseException] | None = None
    cause: type[BaseException] | None = None
    arrange: Step | None = None
    looked_at: tuple[str, ...] = ()
    proof: str = ""
    holds: Callable[[Stage, Any], bool] | None = None
    uses: frozenset[tuple[Part, OperationKind]] | None = None
    fault: Fault | None = None
    in_camoufox: bool = False

    def __str__(self) -> str:
        return f"{self.call}: {self.outcome}"

    def but(  # noqa: PLR0913 -- keyword-only, what may differ
        self,
        outcome: str,
        *,
        raises: type[BaseException] | None = None,
        cause: type[BaseException] | None = None,
        run: Step | None = None,
        arrange: Step | None = None,
        change: Step | None = None,
        looked_at: tuple[str, ...] | None = None,
        proof: str = "",
        holds: Callable[[Stage, Any], bool] | None = None,
        fault: Fault | None = None,
    ) -> "Case":
        """Another outcome of the same call.

        Args:
            outcome: The outcome.
            raises: As the attribute; so are `cause`, `holds` and `fault`. None of them is
                taken from this case.
            cause: See `raises`.
            run: Another way to make the call.
            arrange: What comes before the call instead of this case's.
            change: What comes after the arrangement, such as what the site shows next.
            looked_at: This case's if None and there is no `proof`.
            proof: As the attribute.
            holds: See `raises`.
            fault: See `raises`.
        """
        before = arrange or self.arrange
        return Case(
            self.call,
            outcome,
            run or self.run,
            raises=raises,
            cause=cause,
            arrange=then(before, change) if change else before,
            looked_at=(() if proof else self.looked_at) if looked_at is None else looked_at,
            proof=proof,
            holds=holds,
            fault=fault,
            in_camoufox=self.in_camoufox,
        )


@dataclass
class Result:
    """What one case found.

    Attributes:
        case: The case.
        findings: Every planted value that got out.
        problems: Each way in which the case didn't do what it is there for.
        operations: The operations of the call.
    """

    case: Case
    operations: Operations
    findings: set[Finding] = field(default_factory=set[Finding])
    problems: list[str] = field(default_factory=list[str])

    def failures(self) -> list[str]:
        """Why the case fails, if it does. No planted value is in it."""
        leaks = [f"leaks a {finding}" for finding in sorted(self.findings, key=str)]
        return [f"{self.case}: {failure}" for failure in self.problems + leaks]


# --- Running one ---

_MARKER = "the leak check's own record"
_marker_logger = logging.getLogger("pyfidelity.leak_check")
_LEFTOVER_TASKS_SECONDS = 5


async def _tasks() -> set[asyncio.Task[Any]]:
    return asyncio.all_tasks() - {asyncio.current_task()}  # pyright: ignore[reportReturnType] -- the current task is never None here


class LeakCheck:
    """Runs cases, all on one event loop: Playwright's objects belong to the loop they were
    made on. A case's result is kept, so asking for it again doesn't run it again.
    """

    def __init__(self) -> None:
        self._runner = asyncio.Runner()
        self._results: dict[Case, Result] = {}
        self._manager: AsyncBrowserManager | None = None
        # Collecting after each case is slow with everything pytest has imported.
        gc.collect()
        gc.freeze()

    def close(self) -> None:
        gc.unfreeze()
        if self._manager:
            self.wait_for(self._manager.close())
        self._runner.close()

    def camoufox(self) -> AsyncBrowserManager:
        """The one real browser, started when first needed."""
        if self._manager is None:
            manager = AsyncBrowserManager(ClientSettings(element_timeout_ms=500))
            try:
                self.wait_for(manager.start())
            except BrowserError as e:
                skip_if_camoufox_not_fetched(e)
                raise
            self._manager = manager
        return self._manager

    def wait_for[T](self, awaitable: Awaitable[T]) -> T:
        """Run something else on the cases' event loop."""

        async def awaited() -> T:
            return await awaitable

        return self._runner.run(awaited())

    def result(self, case: Case) -> Result:
        if case not in self._results:
            self._results[case] = self.run(case)
        return self._results[case]

    def run(self, case: Case) -> Result:
        """Run a case now, whatever is kept."""
        operations = self._operations(case.fault)
        real = self.camoufox().browser if case.in_camoufox else None
        result = Result(case, operations)
        with tempfile.TemporaryDirectory() as folder, on_a_host_that_cannot_exist():
            # Only now, as a site knows its own addresses.
            site = TicketSite() if real else FakeSite()
            with launching(_browser_on(site, real)):
                stage = Stage(site, Path(folder) / "session.json")
                self._runner.run(_done(case.arrange, stage))
                records = self._search(case, stage, result)
                with contextlib.suppress(Exception):
                    self._runner.run(stage.client.close())
        _look_back(result, records, site)
        return result

    def _search(self, case: Case, stage: Stage, result: Result) -> list[Record]:
        """Make the call, let everything it started end, and return the records of it all."""
        # The arrangement's own use of the site shows nothing about the call.
        stage.site.used.clear()
        with captured_records() as records:
            with result.operations.counted():
                before = self._runner.run(_tasks())
                self._runner.run(_call(case, stage, result))
                if self._runner.run(_leftovers_run_on(before)):
                    result.problems.append("a task it started is still running")
            # asyncio logs an error nobody read once its task is collected.
            gc.collect()
            _marker_logger.debug(_MARKER)
        return records

    def _operations(self, fault: Fault | None) -> Operations:
        if fault is None:
            return Operations()
        successful = self.result(fault.base).operations
        positions = successful.first if fault.which == "first" else successful.last
        # None if the call has no such step: the case then fails, as the step never comes.
        at = positions.get((fault.part, fault.kind))
        return Operations(cancelled=at) if fault.cancels else Operations(failing=at)


def _browser_on(site: FakeSite | TicketSite, real: Browser | None) -> FakeBrowser | SharedBrowser:
    if isinstance(site, FakeSite):
        return FakeBrowser(site)
    assert real is not None
    return SharedBrowser(real, site)


async def _done(step: Step | None, stage: Stage) -> object:
    done = step(stage) if step else None
    return await done if inspect.isawaitable(done) else done


async def _leftovers_run_on(before: set[asyncio.Task[Any]]) -> bool:
    """Wait for the tasks started since `before`, and say whether any still runs."""
    started = await _tasks() - before
    if not started:
        return False
    _, running = await asyncio.wait(started, timeout=_LEFTOVER_TASKS_SECONDS)
    return bool(running)


async def _call(case: Case, stage: Stage, result: Result) -> None:
    """Make the call and search what comes out, keeping neither."""
    try:
        # A task of its own, as cancelling it must not cancel the search.
        value = await asyncio.create_task(_done(case.run, stage))
    except (Exception, asyncio.CancelledError) as error:
        result.findings |= search_raised(error)
        if type(error) is not case.raises:
            result.problems.append(f"raised {type(error).__name__}, not {_name(case.raises)}")
        elif case.cause and type(error.__cause__) is not case.cause:
            result.problems.append(
                f"has the cause {type(error.__cause__).__name__}, not {case.cause.__name__}"
            )
        return
    result.findings |= search_returned(value)
    if case.raises:
        result.problems.append(f"raised nothing, not {_name(case.raises)}")
    elif case.holds and not case.holds(stage, value):
        result.problems.append("gave another result than the case expects")


def _name(cls: type | None) -> str:
    return cls.__name__ if cls else "nothing"


def _look_back(result: Result, records: list[Record], site: FakeSite | TicketSite) -> None:
    """Add the findings of the records, and whatever shows that the case saw too little."""
    case, problems, operations = result.case, result.problems, result.operations
    result.findings |= {finding for record in records for finding in record.findings}
    if not any(record.message == _MARKER for record in records):
        problems.append("the capture missed the record that the case logged itself")
    if not case.looked_at and not case.proof:
        problems.append("names nothing that it planted")
    problems += [f"the library never used the {it}" for it in case.looked_at if it not in site.used]
    if case.fault and not operations.reached:
        problems.append("the step that should go wrong never came")
    if case.fault and case.fault.cancels:
        warnings = [record for record in records if record.level == logging.WARNING]
        details = {"order": live_order().to_safe_dict()}
        if [warning.context for warning in warnings] != [details]:
            problems.append("didn't log one WARNING with the order's safe dictionary")
    problems += [f"used {name}(), which has no kind of operation" for name in operations.unknown]
    problems += [f"used {name}, which the fake lacks" for name in site.missing]
    if case.uses is not None and set(operations.uses) != case.uses:
        used, declared = _uses_text(set(operations.uses)), _uses_text(case.uses)
        problems.append(f"uses {used}, but declares {declared}")


def _uses_text(
    uses: set[tuple[Part, OperationKind]] | frozenset[tuple[Part, OperationKind]],
) -> str:
    return ", ".join(sorted(f"{kind} ({part})" for part, kind in uses)) or "nothing"


# --- Building cases ---


def used(*kinds: OperationKind, part: Part = "call") -> frozenset[tuple[Part, OperationKind]]:
    return frozenset((part, kind) for kind in kinds)


type Otherwise = Mapping[tuple[OperationKind, str], type[BaseException] | None]
"""What a call raises instead of a browser error, by the kind of operation that fails and
"first" or "last", or by the kind and "after the click". None is for a call that survives.
"""


def failing_steps(base: Case, otherwise: Otherwise | None = None) -> Iterator[Case]:
    """One case per kind of operation the call uses, failing at its first and its last use.

    Args:
        base: The call's success case, which declares its uses.
        otherwise: Where a failure doesn't end in a browser error.
    """
    assert base.uses is not None
    for part, kind in sorted(base.uses):
        for which in ("first", "last"):
            error: type[BaseException] | None = BrowserError
            if isinstance(FAILURES[kind], PlaywrightTimeoutError):
                error = BrowserTimeoutError
            if part == "after the click":
                error = OrderMayBePlacedError
            key = (kind, which) if part == "call" else (kind, part)
            if otherwise and key in otherwise:
                error = otherwise[key]
            where = "" if part == "call" else f" {part}"
            yield base.but(
                f"the {which} {kind}{where} fails",
                raises=error,
                # The step can come before anything planted was used.
                proof="the injected failure is what the case looks at",
                fault=Fault(base, kind, which, part),
            )


NOTHING_PRIVATE = "a symbol, a quantity and a price aren't private, and the outcome is theirs"
ONLY_ITS_ARGUMENT = "the outcome can come only from the argument"
ONLY_THE_FILE = "the outcome can come only from the file"
NOT_LOGGED_IN = "the call must stop before it looks at anything"


# --- Before a call ---


async def signed_in(stage: Stage) -> None:
    stage.save()
    assert await stage.client.load_session()


def not_logged_in(_stage: Stage) -> None:
    """Leave the client as it is built."""


def then(arrange: Step | None, change: Step) -> Step:
    """Arrange, and then change something, such as what the site shows next."""

    async def both(stage: Stage) -> None:
        await _done(arrange, stage)
        await _done(change, stage)

    return both


def signed_in_then(change: Step) -> Step:
    return then(signed_in, change)


def site_with(**attributes: object) -> Step:
    """Set public attributes of the site."""

    def change(stage: Stage) -> None:
        for name, value in attributes.items():
            assert hasattr(stage.site, name)
            setattr(stage.site, name, value)

    return change


def signed_out_at(address: Callable[[], str]) -> Step:
    # The address is moved to another host only once the case runs.
    return lambda stage: setattr(stage.site, "signed_out_at", (address(),))


def answering(address: Callable[[], str], answer: Answer) -> Step:
    return lambda stage: stage.pages.answers.__setitem__(address(), answer)


def asked_for(page: LoginPage) -> Step:
    """Log in up to a 2FA page."""

    async def arrange(stage: Stage) -> None:
        stage.pages.after_credentials = page
        with contextlib.suppress(TwoFactorRequiredError):
            await stage.client.login(planted.USERNAME, planted.PASSWORD)
        assert stage.pages.page is page

    return arrange


def a_folder_in_the_files_place(stage: Stage) -> None:
    stage.session_file.unlink(missing_ok=True)
    stage.session_file.mkdir()


def saved_with(tail: bytes) -> Step:
    """Write the planted session file, spoiled by `tail`."""
    return lambda stage: stage.save(tail=tail)


def session_is_saved(stage: Stage, _value: object) -> bool:
    return planted.COOKIE in stage.session_file.read_text()


def summary() -> str:
    return session.SUMMARY_URL


# --- The client and its session ---

INIT = "FidelityAsyncClient.__init__"
AENTER = "FidelityAsyncClient.__aenter__"
AEXIT = "FidelityAsyncClient.__aexit__"
CLOSE = "FidelityAsyncClient.close"
CLEAR = "FidelityAsyncClient.clear_session"
LOAD = "FidelityAsyncClient.load_session"
SAVE = "FidelityAsyncClient.save_session"
VALIDATE = "FidelityAsyncClient.validate_session"


def client_cases() -> Iterator[Case]:
    yield Case(
        INIT,
        "builds a client",
        lambda stage: stage.new_client(),
        proof="its options hold nothing private",
        uses=used(),
    )
    yield Case(
        INIT,
        "refuses a timeout",
        lambda stage: stage.new_client(element_timeout_ms=0),
        raises=ValidationError,
        proof="its options hold nothing private",
    )
    yield Case(
        AENTER,
        "gives the client",
        lambda stage: stage.client.__aenter__(),
        proof="it takes nothing",
        holds=lambda stage, value: value is stage.client,
        uses=used(),
    )
    closing: tuple[tuple[str, Step], ...] = (
        (CLOSE, lambda stage: stage.client.close()),
        (AEXIT, lambda stage: stage.client.__aexit__(None, None, None)),
    )
    for call, run in closing:
        base = Case(
            call,
            "saves the session and closes",
            run,
            arrange=signed_in_then(lambda stage: stage.session_file.unlink()),
            looked_at=("cookies",),
            holds=session_is_saved,
            uses=used("read", "close"),
        )
        yield base
        yield from failing_steps(base, {("read", "first"): None, ("read", "last"): None})
        yield Case(
            call,
            "closes though the session can't be written",
            run,
            arrange=signed_in_then(a_folder_in_the_files_place),
            looked_at=("cookies",),
            holds=lambda stage, _: stage.session_file.is_dir(),
        )


def session_cases() -> Iterator[Case]:
    yield Case(
        CLEAR,
        "deletes the file",
        lambda stage: stage.client.clear_session(),
        arrange=signed_in,
        proof=ONLY_THE_FILE,
        holds=lambda stage, _: not stage.session_file.exists(),
        uses=used(),
    )
    yield Case(
        CLEAR,
        "the file can't be deleted",
        lambda stage: stage.client.clear_session(),
        raises=SessionStateError,
        arrange=signed_in_then(a_folder_in_the_files_place),
        proof=ONLY_THE_FILE,
    )

    base = Case(
        SAVE,
        "writes the file",
        lambda stage: stage.client.save_session(),
        arrange=signed_in_then(lambda stage: stage.session_file.unlink()),
        looked_at=("cookies",),
        holds=session_is_saved,
        uses=used("read"),
    )
    yield base
    yield from failing_steps(base)
    yield base.but(
        "the file can't be written",
        raises=SessionStateError,
        arrange=signed_in_then(a_folder_in_the_files_place),
    )
    yield base.but(
        "not logged in", raises=SessionStateError, arrange=not_logged_in, proof=NOT_LOGGED_IN
    )

    yield from load_cases()

    base = Case(
        VALIDATE,
        "still logged in",
        lambda stage: stage.client.validate_session(),
        arrange=signed_in,
        looked_at=("address", "cookies"),
        holds=lambda _, value: value is True,
        uses=used("navigate", "wait", "read"),
    )
    yield base
    yield from failing_steps(base)
    yield base.but(
        "the session has ended",
        change=signed_out_at(summary),
        looked_at=("address",),
        holds=lambda _, value: value is False,
    )
    yield base.but(
        "the browser's address isn't one",
        raises=AuthenticationError,
        cause=ValueError,
        # An unclosed bracket: urlsplit() can't take the host apart.
        change=site_with(address=f"https://[summary?{planted.QUERY}"),
        looked_at=("address",),
    )


def load_cases() -> Iterator[Case]:
    def load(stage: Stage) -> object:
        return stage.client.load_session()

    base = Case(
        LOAD,
        "restores the session",
        load,
        arrange=lambda stage: stage.save(),
        looked_at=("session file", "address", "cookies"),
        holds=lambda _, value: value is True,
        uses=used("start", "navigate", "wait", "read"),
    )
    yield base
    yield from failing_steps(base)
    yield Case(
        LOAD,
        "there is no file",
        load,
        proof="there is nothing to read",
        holds=lambda _, value: value is False,
    )
    yield base.but(
        "Fidelity has ended the session",
        change=signed_out_at(summary),
        looked_at=("session file", "address"),
        holds=lambda _, value: value is False,
    )
    for outcome, tail, cause in (
        ("the file isn't UTF-8", b"\xff", UnicodeDecodeError),
        ("the file isn't JSON", b"}", JSONDecodeError),
    ):
        yield Case(
            LOAD,
            outcome,
            load,
            raises=SessionStateError,
            cause=cause,
            arrange=saved_with(tail),
            proof=ONLY_THE_FILE,
        )
    # Playwright's own error, for the architecture's assumption that a failed start quotes
    # nothing private.
    yield Case(
        LOAD,
        "Playwright refuses a cookie of the file",
        load,
        raises=BrowserError,
        arrange=lambda stage: stage.save(cookie=saved_cookie() | {"expires": planted.COOKIE}),
        looked_at=("session file",),
        in_camoufox=True,
    )


# --- Logging in ---

LOGIN = "FidelityAsyncClient.login"
CONFIRM = "FidelityAsyncClient.confirm_2fa"
REQUEST_SMS = "FidelityAsyncClient.request_sms_code"
SUBMIT = "FidelityAsyncClient.submit_2fa"

REFUSALS = {
    LoginPage.WRONG_CREDENTIALS: InvalidCredentialsError,
    LoginPage.RATE_LIMITED: RateLimitedError,
    LoginPage.UNRECOGNISED: LoginPageChangedError,
}
REQUESTS = {
    LoginPage.PUSH_WAITING: AppNotificationRequiredError,
    LoginPage.PUSH_OVER: AppNotificationFailedError,
    LoginPage.SMS_OFFERED: SMSCodeRequiredError,
    LoginPage.TOTP_CODE_ENTRY: TOTPCodeRequiredError,
}
# The outcomes of a code that was sent and didn't log in.
CODE_REJECTED = "the code is rejected"
ANOTHER_CODE_WANTED = "the page wants another kind of code"
CODE_UNANSWERED = "the page doesn't answer"

# The save that follows a login is its last read, and only logs that it failed.
SAVE_FAILS: Otherwise = {("read", "last"): None}


def _words(page: LoginPage) -> str:
    return page.name.lower().replace("_", " ")


def login_cases() -> Iterator[Case]:
    base = Case(
        LOGIN,
        "logs in",
        lambda stage: stage.client.login(planted.USERNAME, planted.PASSWORD),
        looked_at=("credentials", "address", "cookies"),
        holds=session_is_saved,
        uses=used("start", "navigate", "wait", "click", "type", "read"),
    )
    yield base
    yield from failing_steps(base, SAVE_FAILS)

    looked_at = ("credentials", "address")
    for page, error in (REFUSALS | REQUESTS).items():
        yield base.but(
            f"the page after the credentials is {_words(page)}",
            raises=error,
            arrange=site_with(after_credentials=page),
            looked_at=looked_at,
        )
    offered = LoginPage.PUSH_OFFERED
    yield base.but(
        "the page still offers the notification",
        raises=BrowserTimeoutError,
        arrange=site_with(after_credentials=offered, after_notification=offered),
        looked_at=looked_at,
    )
    yield base.but(
        "the login gives no session",
        raises=SessionExpiredError,
        arrange=signed_out_at(summary),
        looked_at=looked_at,
    )
    yield base.but(
        "logs in past a session file it can't read",
        arrange=saved_with(b"\xff"),
        holds=session_is_saved,
    )
    yield Case(
        LOGIN,
        "the username is blank",
        lambda stage: stage.client.login(" ", planted.PASSWORD),
        raises=ValidationError,
        proof=ONLY_ITS_ARGUMENT,
    )


def two_factor_cases() -> Iterator[Case]:
    # The notification is approved between the two calls.
    confirm = Case(
        CONFIRM,
        "logs in",
        lambda stage: stage.client.confirm_2fa(timeout_ms=0),
        arrange=then(
            asked_for(LoginPage.PUSH_WAITING),
            lambda stage: stage.pages.show(LoginPage.SIGNED_IN),
        ),
        looked_at=("address", "cookies"),
        holds=session_is_saved,
        uses=used("navigate", "wait", "read"),
    )
    yield confirm
    yield from failing_steps(confirm, SAVE_FAILS)

    request = Case(
        REQUEST_SMS,
        "a text is sent",
        lambda stage: stage.client.request_sms_code(),
        arrange=asked_for(LoginPage.PUSH_WAITING),
        looked_at=("address",),
        holds=lambda _, value: value is True,
        uses=used("read", "click", "wait"),
    )
    yield request
    yield from failing_steps(request)
    yield request.but(
        "the login has gone through",
        arrange=confirm.arrange,
        holds=lambda _, value: value is False,
    )

    submit = Case(
        SUBMIT,
        "logs in",
        lambda stage: stage.client.submit_2fa(planted.CODE),
        arrange=asked_for(LoginPage.SMS_CODE_ENTRY),
        looked_at=("code", "address", "cookies"),
        holds=session_is_saved,
        uses=used("navigate", "wait", "click", "type", "read"),
    )
    yield submit
    yield from failing_steps(submit, SAVE_FAILS)

    entry = LoginPage.SMS_CODE_ENTRY
    other_way = "another way leads to "
    shown = {page: _words(page) for page in LoginPage}
    for base, outcome, error, change in (
        *(
            (base, f"the page is {shown[page]}", error, _showing(page))
            for base in (confirm, request, submit)
            for page, error in REFUSALS.items()
        ),
        *(
            (confirm, f"the page is {shown[page]}", error, _showing(page))
            for page, error in REQUESTS.items()
        ),
        *(
            (submit, f"the page is {shown[page]}", REQUESTS[page], _showing(page))
            for page in (LoginPage.PUSH_WAITING, LoginPage.PUSH_OVER, LoginPage.SMS_OFFERED)
        ),
        *(
            (base, "the login gives no session", SessionExpiredError, signed_out_at(summary))
            for base in (confirm, submit)
        ),
        *(
            (request, other_way + shown[page], error, site_with(after_other_way=page))
            for page, error in (
                (LoginPage.PUSH_WAITING, AppNotificationRequiredError),
                (LoginPage.TOTP_CODE_ENTRY, TOTPCodeRequiredError),
                (LoginPage.PUSH_OVER, AuthenticationError),
            )
        ),
        (
            request,
            "the page goes back to a notification",
            AppNotificationFailedError,
            site_with(after_text=LoginPage.PUSH_OVER),
        ),
        (
            request,
            "the page still offers the text",
            BrowserTimeoutError,
            site_with(after_text=LoginPage.SMS_OFFERED),
        ),
        (
            submit,
            CODE_REJECTED,
            TwoFactorCodeRejectedError,
            site_with(rejects_code=True, after_code=entry),
        ),
        (
            submit,
            ANOTHER_CODE_WANTED,
            TOTPCodeRequiredError,
            site_with(after_code=LoginPage.TOTP_CODE_ENTRY),
        ),
        (submit, CODE_UNANSWERED, BrowserTimeoutError, site_with(after_code=entry)),
    ):
        sends_the_code = outcome in (CODE_REJECTED, ANOTHER_CODE_WANTED, CODE_UNANSWERED)
        looked_at = ("address", "code") if sends_the_code else ("address",)
        yield base.but(outcome, raises=error, change=change, looked_at=looked_at)
    yield Case(
        SUBMIT,
        "the code is blank",
        lambda stage: stage.client.submit_2fa(" "),
        raises=ValidationError,
        proof=ONLY_ITS_ARGUMENT,
    )


def _showing(page: LoginPage) -> Step:
    return lambda stage: stage.pages.show(page)


# --- Accounts ---

NUMBERS = "FidelityAsyncClient.get_account_numbers"
SIMPLE = "FidelityAsyncClient.get_simple_accounts"
ACCOUNTS = "FidelityAsyncClient.get_accounts"
POSITIONS = "FidelityAsyncClient.get_positions"


def transfer() -> str:
    return accounts.TRANSFER_URL


def account_list() -> str:
    return accounts.TRANSFER_ELIGIBILITY_FROM_URL


def positions() -> str:
    return accounts.POSITIONS_URL


# The fetched transfer page then has no token, so the library opens the page too.
OPENS_THE_PAGE = answering(transfer, Answer(planted.TRANSFER_PAGE_WITHOUT_TOKEN))
# The first click on the menu may time out: it is then forced. Playwright's error in saving
# the file isn't a browser operation's.
DOWNLOAD_FAILS: Otherwise = {("click", "first"): None, ("download", "last"): AccountError}


def account_cases() -> Iterator[Case]:
    numbers = Case(
        NUMBERS,
        "lists the numbers",
        lambda stage: stage.client.get_account_numbers(),
        arrange=signed_in_then(OPENS_THE_PAGE),
        looked_at=("response", "token", "address"),
        holds=lambda _, value: value == [planted.ACCOUNT],
        uses=used("navigate", "wait", "read", "evaluate"),
    )
    simple = Case(
        SIMPLE,
        "lists the accounts",
        lambda stage: stage.client.get_simple_accounts(),
        arrange=signed_in_then(OPENS_THE_PAGE),
        looked_at=("response", "token", "address"),
        holds=lambda _, value: value[0].total_value == Decimal(planted.BALANCE),
        uses=used("navigate", "wait", "read", "evaluate"),
    )
    full = Case(
        ACCOUNTS,
        "lists the accounts",
        lambda stage: stage.client.get_accounts(),
        arrange=signed_in_then(OPENS_THE_PAGE),
        looked_at=("response", "token", "address", "positions file"),
        holds=lambda _, value: len(value[0].positions) == 1,
        uses=used("navigate", "wait", "read", "evaluate", "click", "download"),
    )
    held = Case(
        POSITIONS,
        "lists the positions",
        lambda stage: stage.client.get_positions(),
        arrange=signed_in,
        looked_at=("address", "positions file"),
        holds=lambda _, value: len(value[planted.ACCOUNT]) == 1,
        uses=used("navigate", "wait", "read", "click", "download"),
    )
    for base, otherwise in (
        (numbers, None),
        (simple, None),
        (full, DOWNLOAD_FAILS),
        (held, DOWNLOAD_FAILS),
    ):
        yield base
        yield from failing_steps(base, otherwise)
        yield base.but(
            "not logged in", raises=SessionStateError, arrange=not_logged_in, proof=NOT_LOGGED_IN
        )
    for base in (numbers, simple, full):
        yield from _account_list_failures(base)
    yield from _balance_cases(
        simple, lambda stage: stage.client.get_simple_accounts(allow_unreadable_balances=True)
    )
    yield from _balance_cases(
        full, lambda stage: stage.client.get_accounts(allow_unreadable_balances=True)
    )
    other_account = Answer(
        '{"brokerageAcctDetails": [{"acctNum": "Z11111111", "balanceDetail": {"totalAcctVal": 1}}]}'
    )
    yield full.but(
        "includes an account only in the positions download",
        change=_listing(other_account),
        holds=lambda _, value: (
            {a.account_number: (a.total_value, len(a.positions or [])) for a in value}
            == {"Z11111111": (Decimal("1.00"), 0), planted.ACCOUNT: (None, 1)}
        ),
    )
    for base in (held, full):
        yield from _download_failures(base)


def _sent_to_login(stage: Stage) -> None:
    login_page = f"{session.BASE_URL}/login"
    stage.pages.answers[account_list()] = Answer("", url=login_page)


def _account_list_failures(base: Case) -> Iterator[Case]:
    no_list = planted.account_response(details="null")
    for outcome, error, change in (
        ("signed out", SessionExpiredError, signed_out_at(transfer)),
        ("the request is sent to the login page", SessionExpiredError, _sent_to_login),
        ("an HTTP error", AccountError, _listing(Answer(planted.NOT_JSON, status=500))),
        ("the response isn't JSON", AccountError, _listing(Answer(planted.NOT_JSON))),
        ("the response has no list", AccountPageChangedError, _listing(Answer(no_list))),
        ("the request times out", BrowserTimeoutError, _listing(Answer("", timed_out=True))),
        ("no page has a token", AccountPageChangedError, site_with(meta_token=None)),
    ):
        yield base.but(outcome, raises=error, change=change, looked_at=("response", "address"))


def _listing(answer: Answer) -> Step:
    return answering(account_list, answer)


def _balance_cases(base: Case, allowing_unreadable: Step) -> Iterator[Case]:
    unreadable = _listing(Answer(planted.account_response(total=planted.UNREADABLE_BALANCE)))
    no_balances = _listing(Answer(planted.account_response(detail=f'{{"x": {planted.BALANCE}}}')))
    yield base.but(
        "a balance isn't an amount",
        raises=AccountPageChangedError,
        change=unreadable,
        looked_at=("response",),
    )
    yield base.but(
        "no balance is there",
        raises=AccountPageChangedError,
        change=no_balances,
        looked_at=("response",),
    )
    yield base.but(
        "returns the error of a balance that isn't an amount",
        run=allowing_unreadable,
        change=unreadable,
        holds=lambda _, value: list(value[0].balance_errors) == ["total_value"],
    )


def _download_failures(base: Case) -> Iterator[Case]:
    header, row = planted.CSV_HEADER, planted.CSV_ROW
    files: tuple[tuple[str, type[BaseException], type[BaseException] | None, bytes], ...] = (
        ("isn't UTF-8", AccountError, UnicodeDecodeError, planted.POSITIONS_FILE + b"\xff"),
        ("is empty", AccountError, None, b""),
        ("is cut off", AccountError, None, f"{header}\n{row[: len(row) // 2]}".encode()),
        ("has text past its columns", AccountError, None, f"{header}\n{row},{row}".encode()),
        ("has data for a header", AccountPageChangedError, None, f"{row}\n{row}".encode()),
    )
    for outcome, error, cause, content in files:
        yield base.but(
            f"the file {outcome}",
            raises=error,
            cause=cause,
            change=site_with(positions_file=content),
        )
    yield base.but(
        "signed out before the download",
        raises=SessionExpiredError,
        change=signed_out_at(positions),
        looked_at=("address",),
    )


# --- Quotes and orders ---

PRICE = "FidelityAsyncClient.get_current_price"
PLACE = "FidelityAsyncClient.place_order"
BUILD = "Order.__init__"
SAFE_DICT = "Order.to_safe_dict"


def quote_service() -> str:
    return ticket.TRADE_QUOTE_URL


def container() -> str:
    return ticket.TRADE_CONTAINER_URL


def quote_cases() -> Iterator[Case]:
    # From another site the summary page is opened first.
    base = Case(
        PRICE,
        "quotes the symbol",
        lambda stage: stage.client.get_current_price("NOK"),
        arrange=signed_in_then(site_with(url="https://elsewhere.invalid/")),
        looked_at=("response", "address"),
        holds=lambda _, value: value == Decimal("9.99"),
        uses=used("navigate", "wait", "read", "evaluate"),
    )
    yield base
    yield from failing_steps(base)
    unknown = Answer(planted.UNKNOWN_SYMBOL)
    without_data = Answer(planted.quote_response(QUOTE_DATA=None))
    without_token = Answer(planted.NOT_JSON)
    for outcome, error, change in (
        ("signed out", SessionExpiredError, signed_out_at(summary)),
        ("the symbol is unknown", TradingError, answering(quote_service, unknown)),
        ("the response isn't JSON", TradingError, answering(quote_service, without_token)),
        ("an HTTP error", TradingError, answering(container, Answer("", status=500))),
        ("no token", TradingPageChangedError, answering(container, without_token)),
        ("no quote data", TradingPageChangedError, answering(quote_service, without_data)),
        ("a time-out", BrowserTimeoutError, answering(container, Answer("", timed_out=True))),
    ):
        yield base.but(outcome, raises=error, change=change, looked_at=("address",))
    yield base.but(
        "the symbol is invalid",
        raises=ValidationError,
        run=lambda stage: stage.client.get_current_price("N K"),
        proof=NOTHING_PRIVATE,
    )
    yield base.but(
        "not logged in", raises=SessionStateError, arrange=not_logged_in, proof=NOT_LOGGED_IN
    )


def an_order(**fields: Any) -> Order:
    values: dict[str, Any] = {
        "account_number": planted.ACCOUNT,
        "symbol": "NOK",
        "quantity": Decimal("1.5"),
        "action": OrderAction.SELL,
        "order_type": OrderType.LIMIT,
        "limit_price": Decimal("10.55"),
    }
    return Order(**(values | fields))


def live_order() -> Order:
    return an_order(dry=False)


def previewed(**rows: str) -> dict[str, object]:
    """The ticket's configuration for a preview of an_order(), with `rows` changed."""
    account = {"Account": f"{planted.HOLDER_NAME} ({planted.ACCOUNT})"}
    shown = preview_rows(an_order()) | account | rows
    return {
        "preview": [[0, preview_html(shown)]],
        "confirmation": "<p>Order received</p>"
        "<div><span>Confirmation number</span><span>M4RKR7</span></div>"
        f"<p>{planted.HOLDER_NAME} {planted.ACCOUNT}</p>",
    }


def order_cases() -> Iterator[Case]:
    def ticket_with(**config: object) -> Step:
        return signed_in_then(site_with(config=previewed() | config))

    live = Case(
        PLACE,
        "places a live order",
        lambda stage: stage.client.place_order(live_order()),
        arrange=ticket_with(ticket="segmented"),
        looked_at=("ticket",),
        holds=lambda _, value: (
            (value.outcome, value.confirmation_number) == (OrderOutcome.PLACED, "M4RKR7")
        ),
        uses=used("navigate", "wait", "click", "type", "read", "evaluate")
        | used("click", "wait", "read", "evaluate", part="after the click"),
        in_camoufox=True,
    )
    yield live
    # A look for the confirmation number that fails leaves it out.
    yield from failing_steps(live, {("evaluate", "after the click"): None})
    cancellations: tuple[tuple[str, OperationKind], ...] = (
        ("cancelled during the Place Order click", "click"),
        ("cancelled while it waits for the confirmation", "wait"),
    )
    for outcome, kind in cancellations:
        yield live.but(
            outcome,
            raises=asyncio.CancelledError,
            fault=Fault(live, kind, "last", "after the click", cancels=True),
        )

    dry = live.but(
        "previews a dry order",
        run=lambda stage: stage.client.place_order(an_order()),
        arrange=ticket_with(),
        holds=lambda _, value: value.outcome is OrderOutcome.PREVIEWED,
    )
    yield dry
    other_account = previewed(Account=f"{planted.NICKNAME} ({planted.ACCOUNT[1:]})")
    refusal = {"preview": [[0, planted.ERROR_DIALOG]]}
    for outcome, error, config in (
        ("Fidelity's dialog refuses it", OrderRejectedError, refusal),
        ("the preview shows another account", TicketMismatchError, other_account),
        ("the ticket shows no price", TradingError, {"quotes": {"NOK": "--"}}),
    ):
        yield dry.but(outcome, raises=error, arrange=ticket_with(**config))
    yield dry.but(
        "the symbol is unknown",
        raises=SymbolNotFoundError,
        arrange=ticket_with(suggested=["NOKX"]),
        change=site_with(quote=planted.UNKNOWN_SYMBOL),
        looked_at=("ticket", "quote", "token"),
    )
    yield dry.but(
        "the quote service's answer has no quote data",
        raises=TradingPageChangedError,
        arrange=ticket_with(suggested=["NOKX"]),
        change=site_with(quote=planted.quote_response(QUOTE_DATA=None)),
        looked_at=("ticket", "quote", "token"),
    )
    yield dry.but(
        "signed out at the ticket",
        raises=SessionExpiredError,
        change=signed_out_at(lambda: ticket.TRADE_URL),
        proof="the outcome can come only from the planted address",
    )
    yield Case(
        PLACE,
        "the account number is invalid",
        lambda stage: stage.client.place_order(an_order(account_number=planted.ACCOUNT * 2)),
        raises=ValidationError,
        arrange=signed_in,
        proof=ONLY_ITS_ARGUMENT,
    )
    yield Case(
        PLACE,
        "not logged in",
        lambda stage: stage.client.place_order(an_order()),
        raises=SessionStateError,
        proof=NOT_LOGGED_IN,
    )

    yield Case(
        BUILD,
        "builds an order",
        lambda _: an_order(),
        proof=ONLY_ITS_ARGUMENT,
        holds=lambda _, value: value.account_number == planted.ACCOUNT,
        uses=used(),
    )
    yield Case(
        BUILD,
        "refuses a type",
        lambda _: an_order(quantity=2),
        raises=ValidationError,
        proof=ONLY_ITS_ARGUMENT,
    )
    yield Case(
        SAFE_DICT,
        "masks the account",
        lambda _: an_order().to_safe_dict(),
        proof=ONLY_ITS_ARGUMENT,
        holds=lambda _, value: value["account_suffix"] == planted.MASKED_ACCOUNT,
        uses=used(),
    )


# --- The validators ---


def validator_cases() -> Iterator[Case]:
    for name, good, bad, proof in (
        ("account_number", planted.ACCOUNT, planted.ACCOUNT * 2, ONLY_ITS_ARGUMENT),
        ("non_empty_string", planted.PASSWORD, [planted.PASSWORD], ONLY_ITS_ARGUMENT),
        ("price", "10.55", "ten", NOTHING_PRIVATE),
        ("quantity", "1.5", "some", NOTHING_PRIVATE),
        ("symbol", "NOK", "N K", NOTHING_PRIVATE),
    ):
        accepts = Case(
            f"pyfidelity.validate_{name}",
            "accepts a good one",
            _validating(name, good),
            proof=proof,
            holds=_as_text(good),
            uses=used(),
        )
        yield accepts
        yield accepts.but(
            "refuses a bad one",
            raises=ValidationError,
            run=_validating(name, bad),
            proof=proof,
        )


def _validating(name: str, value: object) -> Step:
    return lambda _: getattr(pyfidelity, f"validate_{name}")(value)


def _as_text(expected: str) -> Callable[[Stage, Any], bool]:
    return lambda _, value: str(value) == expected


CASES: tuple[Case, ...] = (
    *client_cases(),
    *session_cases(),
    *login_cases(),
    *two_factor_cases(),
    *account_cases(),
    *quote_cases(),
    *order_cases(),
    *validator_cases(),
)


# --- What must have a case ---


def missing_cases(
    calls: Mapping[str, frozenset[type[BaseException]]],
    guide: Mapping[str, type[BaseException]],
    cases: tuple[Case, ...],
) -> list[str]:
    """Say what has no case.

    Args:
        calls: Every public call, with the classes its Raises section names.
        guide: The classes of the error guide's rows, by name.
        cases: The cases there are.
    """
    lists = {"public calls": calls, "Raises sections": [c for c in calls.values() if c]}
    lists |= {"error guide's rows": guide, "cases": cases}
    missing = [f"the list of {name} is empty" for name, listed in lists.items() if not listed]
    by_call: dict[str, list[Case]] = {call: [] for call in calls}
    for case in cases:
        if case.call in by_call:
            by_call[case.call].append(case)
        else:
            missing.append(f"{case} is for no public call")
    for call, its_cases in by_call.items():
        successes = [case for case in its_cases if not case.raises and not case.fault]
        if not successes:
            missing.append(f"{call} has no success case")
        elif not any(case.uses is not None for case in successes):
            missing.append(f"{call} has no success case that declares its uses")
        missing += [
            f"{call} has no case that raises {error.__name__}"
            for error in calls[call]
            if not any(case.raises and issubclass(case.raises, error) for case in its_cases)
        ]
        faults = {(c.fault.part, c.fault.kind, c.fault.which) for c in its_cases if c.fault}
        missing += [
            f"{call} has no case whose {which} {kind} fails ({part})"
            for case in successes
            for part, kind in sorted(case.uses or ())
            for which in ("first", "last")
            if (part, kind, which) not in faults
        ]
    raised = [case.raises for case in cases if case.raises]
    missing += [
        f"no case raises {name}, which the error guide lists"
        for name, error in guide.items()
        if not any(issubclass(cls, error) for cls in raised)
    ]
    return missing
