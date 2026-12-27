"""Unit tests for confirm_2fa(), request_sms_code() and submit_2fa() (#150, #203, #204).

Each test scripts what the page reader finds over time, on a mocked browser and a clock that
only waiting moves on. What the reader finds on a real page is in tests/test_login_page.py,
and whole logins in a real browser are in tests/test_two_factor_paths.py.
"""

import ast
import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import NamedTuple
from unittest.mock import AsyncMock, Mock, patch

import pytest

import pyfidelity
from pyfidelity._core.auth import AsyncAuthModule
from pyfidelity._core.login_page import LoginPage, Reading
from pyfidelity._pages import login, session
from pyfidelity._settings import ClientSettings
from pyfidelity.exceptions import (
    AppNotificationFailedError,
    AppNotificationRequiredError,
    AuthenticationError,
    BrowserError,
    BrowserTimeoutError,
    FidelityAPIError,
    InvalidCredentialsError,
    LoginPageChangedError,
    RateLimitedError,
    SessionExpiredError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    TwoFactorCodeRejectedError,
    ValidationError,
)
from tests.test_login_page import Clock

pytestmark = [pytest.mark.unit, pytest.mark.auth, pytest.mark.asyncio]

PAGE_URL = f"{session.BASE_URL}/prgw/digital/signin/retail"
PAGE_TIMEOUT = 2.0
PAUSE = 3.0  # what wait_for_loading() sleeps
PUSH_TIMEOUT = 20.0
CODE = "271828"

SIGNED_IN = LoginPage.SIGNED_IN
WAITING = LoginPage.PUSH_WAITING
OFFERED = LoginPage.PUSH_OFFERED
OVER = LoginPage.PUSH_OVER
SMS_OFFERED = LoginPage.SMS_OFFERED
SMS_ENTRY = LoginPage.SMS_CODE_ENTRY
TOTP_ENTRY = LoginPage.TOTP_CODE_ENTRY
UNKNOWN = LoginPage.UNRECOGNISED
SMS_REJECTED = Reading(SMS_ENTRY, code_rejected=True)

OTHER_WAY = login.TRY_ANOTHER_WAY_LINK
TEXT_ME = login.TEXT_ME_BUTTON
SUBMIT = login.SUBMIT_BUTTON
BOX = login.SAVE_DEVICE_CHECKBOX

type Shown = LoginPage | Reading


class Site:
    """A login page in a mocked browser, and an auth module that has logged in up to it.

    What it shows is a schedule of pages, each with the seconds after which it shows. A
    click or typing can start another one.
    """

    def __init__(self, clock: Clock, *schedule: tuple[float, Shown] | Shown):
        self.clock = clock
        self.after_click: dict[str, tuple[tuple[float, Shown] | Shown, ...]] = {}
        self.after_typing: tuple[tuple[float, Shown] | Shown, ...] = ()
        self.visible = {OTHER_WAY}
        self.ticked = False
        self.done: list[str] = []  # clicks and typing, in order
        self.looks = 0
        self.look_error: BaseException | None = None
        self.browser = AsyncMock(
            url=f"{PAGE_URL}?user=private",
            is_open=True,
            settings=ClientSettings(page_load_timeout_ms=int(PAGE_TIMEOUT * 1000)),
        )
        self.browser.close.side_effect = self._close
        self.browser.click.side_effect = self._click
        self.browser.type_text.side_effect = self._type
        self.browser.is_visible.side_effect = self._is_visible
        self.browser.is_checked.side_effect = self._is_checked
        self.browser.wait_for_loading.side_effect = self._pause
        self.browser.goto.side_effect = self._goto
        self.browser.get_cookies.return_value = [{"name": "FC", "value": "session"}]
        self.auth = AsyncAuthModule(self.browser)
        self.auth._username = "user"
        self.show(*schedule)

    def show(self, *schedule: tuple[float, Shown] | Shown) -> None:
        self.shown_since = self.clock.now
        self.schedule = [step if isinstance(step, tuple) else (0.0, step) for step in schedule]

    async def look(self, _browser: object) -> Reading:
        self.looks += 1
        assert self.looks < 1000, "the wait doesn't end"
        if self.look_error is not None:
            raise self.look_error
        passed = self.clock.now - self.shown_since
        shown = [page for since, page in self.schedule if since <= passed][-1]
        return shown if isinstance(shown, Reading) else Reading(shown)

    async def _click(self, selector: str) -> None:
        self.done.append(selector)
        if selector == BOX:
            self.ticked = not self.ticked
        elif selector in self.after_click:
            self.show(*self.after_click[selector])

    async def _is_visible(self, selector: str) -> bool:
        return selector in self.visible

    async def _is_checked(self, _selector: str) -> bool:
        return self.ticked

    async def _pause(self) -> None:
        await self.clock.sleep(PAUSE)

    async def _type(self, selector: str, text: str) -> None:
        assert selector == login.CODE_INPUT
        self.done.append(text)
        if self.after_typing:
            self.show(*self.after_typing)

    async def _goto(self, url: str, **_options: object) -> None:
        # Only the session check opens an address, and never before the summary shows.
        assert (await self.look(None)).page is SIGNED_IN
        assert url == session.SUMMARY_URL
        self.browser.url = url

    async def _close(self) -> None:
        self.browser.is_open = False

    @property
    def session_checks(self) -> int:
        return self.browser.goto.await_count


type MakeSite = Callable[..., Site]


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def site(clock: Clock) -> Iterator[MakeSite]:
    """Makes the site the page reader looks at."""
    current: list[Site] = []

    def make(*schedule: tuple[float, Shown] | Shown) -> Site:
        current.append(Site(clock, *schedule))
        return current[-1]

    async def look(browser: object) -> Reading:
        return await current[-1].look(browser)

    with (
        patch("pyfidelity._core.login_page.time", Mock(monotonic=lambda: clock.now)),
        patch("pyfidelity._core.login_page.asyncio", Mock(sleep=clock.sleep)),
        patch("pyfidelity._core.login_page.look", look),
    ):
        yield make


async def confirm(auth: AsyncAuthModule, push_timeout: float = PUSH_TIMEOUT) -> None:
    await auth.confirm_2fa(timeout_ms=int(push_timeout * 1000))


async def request(auth: AsyncAuthModule) -> bool:
    return await auth.request_sms_code()


async def submit(auth: AsyncAuthModule, code: str = CODE, save_device: bool = False) -> None:
    await auth.submit_2fa(code, save_device)


type Call = Callable[[AsyncAuthModule], Awaitable[bool | None]]
CALLS: list[Call] = [confirm, request, submit]


def by_name(value: Callable[..., object] | LoginPage) -> str:
    return value.name.lower() if isinstance(value, LoginPage) else value.__name__


each_call = pytest.mark.parametrize("call", CALLS, ids=by_name)
each_page = pytest.mark.parametrize("page", LoginPage, ids=by_name)


async def outcome(call: Call, auth: AsyncAuthModule) -> object:
    """What a call returned, or the class it raised."""
    try:
        return await call(auth)
    except FidelityAPIError as error:
        if error.__cause__ is not None:
            raise  # an unexpected exception, wrapped at the boundary
        return type(error)


# --- Each call on each page ---


class Row(NamedTuple):
    """What a call does on a page: its value or error, and what it did to the browser."""

    outcome: object
    done: tuple[str, ...] = ()
    checks_session: bool = False
    stays_open: bool = True


async def row_of(call: Call, shown: Site) -> Row:
    result = await outcome(call, shown.auth)
    return Row(
        result, tuple(shown.done), bool(shown.session_checks), stays_open=shown.browser.is_open
    )


LOGGED_IN = Row(None, checks_session=True)
FAILURES = {
    LoginPage.WRONG_CREDENTIALS: Row(InvalidCredentialsError, stays_open=False),
    LoginPage.RATE_LIMITED: Row(RateLimitedError, stays_open=False),
    LoginPage.UNRECOGNISED: Row(LoginPageChangedError, stays_open=False),
}
TABLE: dict[Call, dict[LoginPage, Row]] = {
    confirm: {
        **FAILURES,
        LoginPage.SIGNED_IN: LOGGED_IN,
        LoginPage.PUSH_WAITING: Row(AppNotificationRequiredError),
        LoginPage.PUSH_OFFERED: Row(AppNotificationFailedError),
        LoginPage.PUSH_OVER: Row(AppNotificationFailedError),
        LoginPage.SMS_OFFERED: Row(SMSCodeRequiredError),
        LoginPage.SMS_CODE_ENTRY: Row(SMSCodeRequiredError),
        LoginPage.TOTP_CODE_ENTRY: Row(TOTPCodeRequiredError),
    },
    request: {
        **FAILURES,
        LoginPage.SIGNED_IN: Row(False),
        LoginPage.PUSH_WAITING: Row(True, (OTHER_WAY, TEXT_ME)),
        LoginPage.PUSH_OFFERED: Row(True, (OTHER_WAY, TEXT_ME)),
        LoginPage.PUSH_OVER: Row(True, (OTHER_WAY, TEXT_ME)),
        LoginPage.SMS_OFFERED: Row(True, (TEXT_ME,)),
        LoginPage.SMS_CODE_ENTRY: Row(True),
        LoginPage.TOTP_CODE_ENTRY: Row(True, (OTHER_WAY, TEXT_ME)),
    },
    submit: {
        **FAILURES,
        LoginPage.SIGNED_IN: LOGGED_IN,
        LoginPage.PUSH_WAITING: Row(AppNotificationRequiredError),
        LoginPage.PUSH_OFFERED: Row(AppNotificationFailedError),
        LoginPage.PUSH_OVER: Row(AppNotificationFailedError),
        LoginPage.SMS_OFFERED: Row(SMSCodeRequiredError),
        LoginPage.SMS_CODE_ENTRY: Row(None, (CODE, SUBMIT), checks_session=True),
        LoginPage.TOTP_CODE_ENTRY: Row(None, (CODE, SUBMIT), checks_session=True),
    },
}


@each_page
@each_call
async def test_each_call_on_each_page(call: Call, page: LoginPage, site: MakeSite):
    """The links and buttons lead where Fidelity's do."""
    shown = site(page)
    shown.after_click = {OTHER_WAY: (SMS_OFFERED,), TEXT_ME: (SMS_ENTRY,), SUBMIT: (SIGNED_IN,)}

    row = await row_of(call, shown)

    assert row == TABLE[call][page]
    assert shown.auth.is_authenticated is row.checks_session
    assert shown.auth.username == ("user" if row.checks_session else None)


async def test_one_place_in_the_source_asks_for_a_text():
    package = Path(pyfidelity.__file__).parent
    clicks = [
        ast.unparse(node)
        for module in package.rglob("*.py")
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and "TEXT_ME_BUTTON" in map(_attribute, node.args)
    ]

    assert clicks == ["self.browser.click(login.TEXT_ME_BUTTON)"]


def _attribute(node: ast.expr) -> str | None:
    return node.attr if isinstance(node, ast.Attribute) else None


NEXT_CALL = {
    WAITING: "confirm_2fa()",
    OVER: "request_sms_code()",
    SMS_OFFERED: "request_sms_code()",
    TOTP_ENTRY: "submit_2fa()",
}


@pytest.mark.parametrize(("page", "next_call"), NEXT_CALL.items(), ids=map(by_name, NEXT_CALL))
async def test_a_2fa_error_names_the_next_call(page: LoginPage, next_call: str, site: MakeSite):
    with pytest.raises(FidelityAPIError) as excinfo:
        await confirm(site(page).auth)

    assert next_call in str(excinfo.value)


# --- Waiting for the push ---


@pytest.mark.parametrize(
    ("ends_on", "result"),
    [(SIGNED_IN, None), (OVER, AppNotificationFailedError), (OFFERED, AppNotificationFailedError)],
    ids=["approved", "over", "refused"],
)
async def test_a_pending_push_is_waited_for(
    ends_on: LoginPage, result: object, site: MakeSite, clock: Clock
):
    shown = site(WAITING, (15.0, ends_on))

    assert await outcome(confirm, shown.auth) == result

    assert clock.passed == 15
    assert shown.done == []


async def test_a_push_still_pending_ends_the_wait_and_can_be_waited_for_again(
    site: MakeSite, clock: Clock
):
    shown = site(WAITING, (30.0, SIGNED_IN))

    with pytest.raises(AppNotificationRequiredError):
        await confirm(shown.auth)
    assert clock.passed == PUSH_TIMEOUT
    assert shown.browser.is_open

    await confirm(shown.auth)

    assert clock.passed == 30
    assert shown.auth.is_authenticated
    assert shown.done == []


async def test_a_pending_push_is_no_error_in_the_log(
    site: MakeSite, clock: Clock, caplog: pytest.LogCaptureFixture
):
    """The caller is told to call confirm_2fa() again, so each call would page an alert."""
    shown = site(WAITING)

    with caplog.at_level(logging.DEBUG), pytest.raises(AppNotificationRequiredError):
        await confirm(shown.auth, 0)

    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert "Exception in confirm_2fa: AppNotificationRequiredError" in caplog.messages


@pytest.mark.parametrize("push_timeout", [0, -1])
async def test_no_time_to_wait_looks_once(push_timeout: int, site: MakeSite, clock: Clock):
    shown = site(WAITING)

    with pytest.raises(AppNotificationRequiredError):
        await confirm(shown.auth, push_timeout)

    assert shown.looks == 1
    assert clock.passed == 0


@pytest.mark.parametrize("push_timeout", [0, PUSH_TIMEOUT])
async def test_a_blank_redirect_is_not_reported(push_timeout: float, site: MakeSite, clock: Clock):
    """The push's timeout limits only the pending page, so a page that loads has its own."""
    shown = site(UNKNOWN, (1.5, SIGNED_IN))

    await confirm(shown.auth, push_timeout)

    assert shown.auth.is_authenticated


async def test_an_unknown_page_after_the_push_is_a_page_change(site: MakeSite, clock: Clock):
    shown = site(WAITING, (5.0, UNKNOWN))

    with pytest.raises(LoginPageChangedError) as excinfo:
        await confirm(shown.auth)

    assert clock.passed == 5 + PAGE_TIMEOUT
    assert "private" not in f"{excinfo.value} {excinfo.value.context}"
    assert shown.done == []


# --- Asking for a text another way ---

LEADS_TO = {
    LoginPage.SIGNED_IN: Row(False, (OTHER_WAY,)),
    LoginPage.SMS_OFFERED: Row(True, (OTHER_WAY, TEXT_ME)),
    LoginPage.SMS_CODE_ENTRY: Row(True, (OTHER_WAY,)),
    LoginPage.PUSH_WAITING: Row(AppNotificationRequiredError, (OTHER_WAY,)),
    LoginPage.TOTP_CODE_ENTRY: Row(TOTPCodeRequiredError, (OTHER_WAY,)),
    LoginPage.WRONG_CREDENTIALS: Row(InvalidCredentialsError, (OTHER_WAY,), stays_open=False),
    LoginPage.RATE_LIMITED: Row(RateLimitedError, (OTHER_WAY,), stays_open=False),
    LoginPage.PUSH_OFFERED: Row(AuthenticationError, (OTHER_WAY,), stays_open=False),
    LoginPage.PUSH_OVER: Row(AuthenticationError, (OTHER_WAY,), stays_open=False),
    LoginPage.UNRECOGNISED: Row(AuthenticationError, (OTHER_WAY,), stays_open=False),
}
from_each_page_with_a_link = pytest.mark.parametrize(
    "start", [WAITING, OFFERED, OVER, TOTP_ENTRY], ids=by_name
)


@each_page
@from_each_page_with_a_link
async def test_the_other_way_leads_to_a_page(start: LoginPage, page: LoginPage, site: MakeSite):
    shown = site(start)
    shown.after_click = {OTHER_WAY: (page,), TEXT_ME: (SMS_ENTRY,)}

    assert await row_of(request, shown) == LEADS_TO[page]


@each_page
async def test_without_the_link_a_new_look_decides(page: LoginPage, site: MakeSite):
    """An approval may just have taken the link away."""
    shown = site(WAITING)
    shown.visible = set()
    shown.after_click = {TEXT_ME: (SMS_ENTRY,)}

    def approve_meanwhile(selector: str) -> bool:
        if selector == OTHER_WAY:
            shown.show(page)
        return False

    shown.browser.is_visible.side_effect = approve_meanwhile

    without_the_click = tuple(d for d in LEADS_TO[page].done if d != OTHER_WAY)
    assert await row_of(request, shown) == LEADS_TO[page]._replace(done=without_the_click)


async def test_the_page_after_the_link_is_waited_for(site: MakeSite, clock: Clock):
    shown = site(OVER)
    shown.after_click = {OTHER_WAY: (OVER, (PAUSE + 1, SMS_OFFERED)), TEXT_ME: (SMS_ENTRY,)}

    assert await request(shown.auth) is True
    assert clock.passed == PAUSE + 1


async def test_no_text_on_offer_says_why(site: MakeSite):
    with pytest.raises(AuthenticationError, match="phone number") as excinfo:
        await request(site(OVER).auth)

    assert type(excinfo.value) is AuthenticationError
    assert "private" not in f"{excinfo.value} {excinfo.value.context}"


async def test_a_text_that_was_asked_for_is_not_asked_for_again(site: MakeSite):
    shown = site(SMS_OFFERED)
    shown.after_click = {TEXT_ME: (SMS_OFFERED, (1.0, SMS_ENTRY))}

    assert await request(shown.auth) is True
    assert await request(shown.auth) is True

    assert shown.done == [TEXT_ME]


async def test_a_text_still_on_offer_is_a_timeout(site: MakeSite, clock: Clock):
    shown = site(SMS_OFFERED)

    with pytest.raises(BrowserTimeoutError, match="may have been sent") as excinfo:
        await request(shown.auth)

    assert shown.done == [TEXT_ME]
    assert clock.passed == PAGE_TIMEOUT
    assert shown.browser.is_open
    assert "private" not in f"{excinfo.value} {excinfo.value.context}"


# --- The answer to a code ---


@pytest.mark.parametrize("entry", [SMS_ENTRY, TOTP_ENTRY], ids=by_name)
async def test_a_late_redirect_logs_in(entry: LoginPage, site: MakeSite, clock: Clock):
    """The site fails the test if the session is checked before the summary shows."""
    shown = site(entry)
    shown.after_click = {SUBMIT: (entry, (PAUSE + 1, UNKNOWN), (PAUSE + 2.5, SIGNED_IN))}

    await submit(shown.auth)

    assert shown.auth.is_authenticated
    assert shown.done == [CODE, SUBMIT]
    assert clock.passed == PAUSE + 2.5


@pytest.mark.parametrize("entry", [SMS_ENTRY, TOTP_ENTRY], ids=by_name)
async def test_a_rejected_code_then_the_right_one(entry: LoginPage, site: MakeSite):
    shown = site(entry)
    for _wrong in range(2):
        shown.after_click = {SUBMIT: (entry, (PAUSE + 1, Reading(entry, code_rejected=True)))}
        with pytest.raises(TwoFactorCodeRejectedError, match=r"submit_2fa\(\)"):
            await submit(shown.auth, "000000")
        assert shown.browser.is_open
        assert shown.session_checks == 0

    shown.after_click = {SUBMIT: (SIGNED_IN,)}
    await submit(shown.auth)

    assert shown.auth.is_authenticated
    assert shown.done == ["000000", SUBMIT, "000000", SUBMIT, CODE, SUBMIT]


AFTER_A_CODE = {
    LoginPage.WRONG_CREDENTIALS: Row(InvalidCredentialsError, stays_open=False),
    LoginPage.RATE_LIMITED: Row(RateLimitedError, stays_open=False),
    LoginPage.UNRECOGNISED: Row(LoginPageChangedError, stays_open=False),
    LoginPage.PUSH_WAITING: Row(AppNotificationRequiredError),
    LoginPage.PUSH_OFFERED: Row(AppNotificationFailedError),
    LoginPage.PUSH_OVER: Row(AppNotificationFailedError),
    LoginPage.SMS_OFFERED: Row(SMSCodeRequiredError),
    LoginPage.TOTP_CODE_ENTRY: Row(TOTPCodeRequiredError),
}


@pytest.mark.parametrize(("page", "row"), AFTER_A_CODE.items(), ids=map(by_name, AFTER_A_CODE))
async def test_another_page_after_a_code_decides(page: LoginPage, row: Row, site: MakeSite):
    shown = site(SMS_ENTRY)
    shown.after_click = {SUBMIT: (page,)}

    assert await outcome(submit, shown.auth) is row.outcome
    assert shown.browser.is_open is row.stays_open
    assert shown.session_checks == 0


async def test_no_answer_to_a_code_is_a_timeout(site: MakeSite, clock: Clock):
    shown = site(SMS_ENTRY)

    with pytest.raises(BrowserTimeoutError, match="may have been accepted") as excinfo:
        await submit(shown.auth)

    assert clock.passed == PAUSE + PAGE_TIMEOUT
    assert shown.browser.is_open
    assert shown.session_checks == 0
    assert "private" not in f"{excinfo.value} {excinfo.value.context}"


class OldMark(NamedTuple):
    """What a page that marks the last code shows after a new one, from the click on."""

    after_click: tuple[tuple[float, Shown] | Shown, ...]
    outcome: object
    answered_after: float
    cleared_by_typing: bool = False


OLD_MARKS = {
    "still-there-while-a-right-code-redirects": OldMark(
        (SMS_REJECTED, (PAUSE + 1, SIGNED_IN)), None, PAUSE + 1
    ),
    "gone-and-back": OldMark(
        (SMS_REJECTED, (PAUSE + 0.5, SMS_ENTRY), (PAUSE + 1, SMS_REJECTED)),
        TwoFactorCodeRejectedError,
        PAUSE + 1,
    ),
    "gone-while-the-page-reloads-and-back": OldMark(
        (SMS_REJECTED, (PAUSE + 0.5, UNKNOWN), (PAUSE + 1, SMS_REJECTED)),
        TwoFactorCodeRejectedError,
        PAUSE + 1,
    ),
    "cleared-by-typing-and-back": OldMark(
        (SMS_REJECTED,), TwoFactorCodeRejectedError, PAUSE, cleared_by_typing=True
    ),
    "there-until-the-wait-ends": OldMark(
        (SMS_REJECTED,), TwoFactorCodeRejectedError, PAUSE + PAGE_TIMEOUT
    ),
}


@pytest.mark.parametrize("mark", OLD_MARKS.values(), ids=list(OLD_MARKS))
async def test_the_mark_of_the_last_code_is_no_answer(mark: OldMark, site: MakeSite, clock: Clock):
    shown = site(SMS_REJECTED)
    shown.after_typing = (SMS_ENTRY,) if mark.cleared_by_typing else ()
    shown.after_click = {SUBMIT: mark.after_click}

    assert await outcome(submit, shown.auth) is mark.outcome
    assert clock.passed == mark.answered_after
    assert shown.browser.is_open


@pytest.mark.parametrize("call", [confirm, submit], ids=by_name)
@pytest.mark.parametrize("loading", [False, True], ids=["landed", "still-loading"])
async def test_the_call_after_a_timeout_finishes_the_login(
    call: Call, loading: bool, site: MakeSite
):
    shown = site(SMS_ENTRY)
    with pytest.raises(BrowserTimeoutError):
        await submit(shown.auth)
    before = list(shown.done)
    shown.show(*([UNKNOWN] * loading), (1.0 * loading, SIGNED_IN))

    await call(shown.auth)

    assert shown.auth.is_authenticated
    assert shown.done == before


@pytest.mark.parametrize("code", ["", " "])
@pytest.mark.parametrize("logged_in", [False, True], ids=["logged-out", "logged-in"])
async def test_an_empty_code_changes_nothing(code: str, logged_in: bool, site: MakeSite):
    shown = site(SMS_ENTRY)
    shown.auth._logged_in = logged_in

    with pytest.raises(ValidationError):
        await submit(shown.auth, code)

    assert shown.looks == 0
    assert shown.browser.mock_calls == []
    assert shown.auth.is_authenticated is logged_in


@pytest.mark.parametrize("save_device", [False, True])
@each_page
async def test_the_box_is_ticked_before_typing_on_code_entry_only(
    page: LoginPage, save_device: bool, site: MakeSite
):
    shown = site(page)
    shown.visible = {BOX}
    shown.after_click = {SUBMIT: (SIGNED_IN,)}

    await outcome(lambda auth: submit(auth, save_device=save_device), shown.auth)

    takes_a_code = page in (SMS_ENTRY, TOTP_ENTRY)
    assert shown.done == [BOX] * (save_device and takes_a_code) + [CODE, SUBMIT] * takes_a_code


# --- The browser ---


@pytest.mark.parametrize("call", [confirm, submit], ids=by_name)
async def test_a_session_ended_by_the_time_of_the_check_closes_the_browser(
    call: Call, site: MakeSite
):
    shown = site(SIGNED_IN)
    shown.browser.get_cookies.return_value = []

    with pytest.raises(SessionExpiredError):
        await call(shown.auth)

    assert not shown.browser.is_open
    assert not shown.auth.is_authenticated


@pytest.mark.parametrize("error", [BrowserError("page crashed"), BrowserTimeoutError("too slow")])
@each_call
async def test_a_browser_error_keeps_the_browser(call: Call, error: BrowserError, site: MakeSite):
    shown = site(WAITING)
    shown.look_error = error

    with pytest.raises(BrowserError) as excinfo:
        await call(shown.auth)

    assert excinfo.value is error
    assert shown.browser.is_open


@each_call
async def test_a_cancelled_call_keeps_the_browser(call: Call, site: MakeSite):
    shown = site(WAITING)
    shown.look_error = asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await call(shown.auth)

    assert shown.browser.is_open


@pytest.mark.parametrize("closing_fails", [False, True], ids=["closes", "closing-fails"])
@each_call
async def test_any_other_error_closes_the_browser_and_is_the_one_raised(
    call: Call, closing_fails: bool, site: MakeSite
):
    shown = site(WAITING)
    shown.look_error = first = RuntimeError("first")
    if closing_fails:
        shown.browser.close.side_effect = BrowserError("close failed")

    with pytest.raises(AuthenticationError) as excinfo:
        await call(shown.auth)

    assert excinfo.value.__cause__ is first
    shown.browser.close.assert_awaited_once()
    assert shown.auth._username == ""


@pytest.mark.parametrize(("call", "value"), [(confirm, None), (request, False), (submit, None)])
async def test_a_logged_in_client_is_left_alone(call: Call, value: object, site: MakeSite):
    """A stray call must not end a working session."""
    shown = site(UNKNOWN)
    shown.auth._logged_in = True

    assert await call(shown.auth) is value

    assert shown.looks == 0
    assert shown.browser.mock_calls == []
    assert shown.auth.is_authenticated
    assert shown.auth.username == "user"
