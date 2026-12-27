"""Unit tests for telling the login pages apart (#150, #202, #205).

The page tests show the fixtures of tests/fixtures/login/ in the locally fetched Camoufox,
in an offline context: set_content() loads them, so no address is opened. They skip when
the browser was never fetched (`python -m camoufox fetch`).
"""

from collections.abc import AsyncIterator, Iterator
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

import pytest
import pytest_asyncio

from pyfidelity._core import login_page
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.login_page import LoginPage, Reading
from pyfidelity._pages import login, session
from pyfidelity._settings import ClientSettings
from pyfidelity.exceptions import BrowserError
from tests import skip_if_camoufox_not_fetched

pytestmark = [pytest.mark.unit, pytest.mark.auth]

FIXTURES = Path(__file__).parent / "fixtures" / "login"
SIGNIN_URL = f"{session.BASE_URL}/prgw/digital/signin/retail"

PAGES = {
    "summary": LoginPage.SIGNED_IN,
    "wrong-credentials": LoginPage.WRONG_CREDENTIALS,
    "rate-limited": LoginPage.RATE_LIMITED,
    "push-offered": LoginPage.PUSH_OFFERED,
    "push-waiting": LoginPage.PUSH_WAITING,
    "push-over": LoginPage.PUSH_OVER,
    "sms-offered": LoginPage.SMS_OFFERED,
    "sms-code-entry": LoginPage.SMS_CODE_ENTRY,
    "sms-code-rejected": LoginPage.SMS_CODE_ENTRY,
    "totp-five-x": LoginPage.TOTP_CODE_ENTRY,
    "totp-six-x": LoginPage.TOTP_CODE_ENTRY,
    "unrecognised": LoginPage.UNRECOGNISED,
}
TOTP_PROMPT = "Enter the code from your authenticator app"


def fixture_html(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def changed(name: str, old: str, new: str) -> str:
    """A fixture's markup with `old`, which it must hold, replaced."""
    html = fixture_html(name)
    assert old in html
    return html.replace(old, new)


def test_every_fixture_has_a_page_and_every_page_a_fixture():
    assert {path.stem for path in FIXTURES.iterdir()} == set(PAGES)
    assert set(PAGES.values()) == set(LoginPage)


# --- What each page is known by, in a real browser ---


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def camoufox() -> AsyncIterator[AsyncBrowserManager]:
    manager = AsyncBrowserManager(ClientSettings())
    try:
        await manager.start()
    except BrowserError as e:
        skip_if_camoufox_not_fetched(e)
        raise
    yield manager
    await manager.close()


@pytest_asyncio.fixture(loop_scope="module")
async def browser(camoufox: AsyncBrowserManager) -> AsyncIterator[AsyncBrowserManager]:
    """The module's browser, on a page of an offline context of its own."""
    assert camoufox.browser is not None
    context = await camoufox.browser.new_context(offline=True)
    first_page = camoufox.page
    camoufox.page = await context.new_page()
    yield camoufox
    camoufox.page = first_page
    await context.close()


async def show(browser: AsyncBrowserManager, html: str) -> None:
    assert browser.page is not None
    await browser.page.set_content(html)


async def descriptions_that_fit(browser: AsyncBrowserManager) -> set[LoginPage]:
    fitting = {
        page
        for page, selectors in login_page.KNOWN_BY.items()
        if all([await browser.is_visible(selector) for selector in selectors])
    }
    if login_page.is_signed_in_address(browser.url):
        fitting.add(LoginPage.SIGNED_IN)
    return fitting


@pytest.mark.parametrize(("name", "page"), PAGES.items(), ids=list(PAGES))
@pytest.mark.asyncio(loop_scope="module")
async def test_each_fixture_fits_one_description(
    name: str, page: LoginPage, browser: AsyncBrowserManager
):
    await show(browser, fixture_html(name))
    url = session.SUMMARY_URL if name == "summary" else SIGNIN_URL

    with patch.object(AsyncBrowserManager, "url", PropertyMock(return_value=url)):
        fitting = await descriptions_that_fit(browser)
        reading = await login_page.look(browser)

    assert fitting == ({page} - {LoginPage.UNRECOGNISED})
    assert reading == Reading(page, code_rejected=name == "sms-code-rejected")


VARIANTS = {
    "curly-wrong-credentials": (
        changed("wrong-credentials", "You've", "You\u2019ve"),
        LoginPage.WRONG_CREDENTIALS,
    ),
    "curly-rate-limit": (
        changed("rate-limited", "can't", "can\u2019t"),
        LoginPage.RATE_LIMITED,
    ),
    "totp-prompt-alone": (
        changed("totp-six-x", TOTP_PROMPT, "Enter the code from your"),
        LoginPage.TOTP_CODE_ENTRY,
    ),
    "totp-prompt-in-a-longer-sentence": (
        changed("totp-six-x", TOTP_PROMPT, f"To go on: {TOTP_PROMPT}, then submit it."),
        LoginPage.TOTP_CODE_ENTRY,
    ),
    "totp-prompt-split-by-markup": (
        changed("totp-six-x", TOTP_PROMPT, "Enter the <b>code</b> from <i>your</i> app"),
        LoginPage.TOTP_CODE_ENTRY,
    ),
    "totp-prompt-without-an-input": (
        changed("totp-six-x", 'placeholder="XXXXXX"', ""),
        LoginPage.UNRECOGNISED,
    ),
    "reworded-push-waiting": (
        changed("push-waiting", "We sent a notification to", "Check your phone for"),
        LoginPage.UNRECOGNISED,
    ),
    "hidden-error": (
        changed("wrong-credentials", '<div role="alert">', '<div role="alert" hidden>'),
        LoginPage.UNRECOGNISED,
    ),
    "hidden-prompt": (changed("totp-six-x", "<h1>", "<h1 hidden>"), LoginPage.UNRECOGNISED),
    "hidden-copy-before-the-error": (
        "<p hidden>You've entered an incorrect username or password</p>"
        + fixture_html("wrong-credentials"),
        LoginPage.WRONG_CREDENTIALS,
    ),
}


@pytest.mark.parametrize(("html", "page"), VARIANTS.values(), ids=list(VARIANTS))
@pytest.mark.asyncio(loop_scope="module")
async def test_a_variant_of_a_page(html: str, page: LoginPage, browser: AsyncBrowserManager):
    await show(browser, html)

    assert await login_page.look(browser) == Reading(page)


@pytest.mark.parametrize(
    ("html", "page"),
    [
        (
            changed(
                "totp-six-x", 'placeholder="XXXXXX"', 'placeholder="XXXXXX" aria-invalid="true"'
            ),
            LoginPage.TOTP_CODE_ENTRY,
        ),
        # Each of the captured page's two marks is enough alone.
        (changed("sms-code-rejected", 'aria-invalid="true"', ""), LoginPage.SMS_CODE_ENTRY),
        (
            changed("sms-code-rejected", 'id="dom-otp-security-code-inline-alert"', ""),
            LoginPage.SMS_CODE_ENTRY,
        ),
    ],
    ids=["totp-input", "sms-alert", "sms-input"],
)
@pytest.mark.asyncio(loop_scope="module")
async def test_a_page_that_marks_the_code_as_rejected(
    html: str, page: LoginPage, browser: AsyncBrowserManager
):
    await show(browser, html)

    assert await login_page.look(browser) == Reading(page, code_rejected=True)


@pytest.mark.asyncio(loop_scope="module")
async def test_the_mark_of_a_page_that_takes_no_code_is_not_read(browser: AsyncBrowserManager):
    alert = '<p id="dom-otp-security-code-inline-alert">Security code not recognized.</p>'
    await show(browser, fixture_html("sms-offered") + alert)

    assert await browser.is_visible(login.CODE_REJECTED)
    assert await login_page.look(browser) == Reading(LoginPage.SMS_OFFERED)


# --- Without a browser ---


@pytest.mark.parametrize(
    ("url", "page"),
    [
        (session.SUMMARY_URL, LoginPage.SIGNED_IN),
        (f"{session.SUMMARY_URL}?next=/login", LoginPage.SIGNED_IN),
        (f"{login.LOGIN_URL}?AuthRedUrl={session.SUMMARY_URL}", LoginPage.UNRECOGNISED),
        (f"{SIGNIN_URL}?AuthRedUrl={session.SUMMARY_URL}", LoginPage.UNRECOGNISED),
    ],
    ids=["summary", "summary-naming-login", "login-naming-summary", "signin-naming-summary"],
)
@pytest.mark.asyncio
async def test_the_signed_in_page_is_known_by_its_address(url: str, page: LoginPage):
    nothing_visible = Mock(url=url, is_visible=AsyncMock(return_value=False))

    assert await login_page.look(nothing_visible) == Reading(page)


class FixtureContent(HTMLParser):
    """A fixture's tags, and its text and attribute values; comments are left out."""

    def __init__(self, html: str):
        super().__init__()
        self.tags: set[str] = set()
        self.values: list[str] = []
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.add(tag)
        self.values += [value for _, value in attrs if value]

    def handle_data(self, data: str) -> None:
        self.values.append(data)


@pytest.mark.parametrize("name", PAGES)
def test_a_fixture_holds_nothing_private(name: str):
    html = fixture_html(name)
    content = FixtureContent(html)
    text = "\n".join(content.values)

    assert html.startswith(("<!-- Captured: ", "<!-- Synthetic: "))
    assert {c for c in text if c.isdigit()} <= {"9"}
    assert not content.tags & {"script", "style", "img", "svg", "iframe", "link"}
    assert "data:" not in text
    assert "//" not in text


# --- Waiting ---

TIMEOUT_MS = 2000
TIMEOUT = TIMEOUT_MS / 1000


class Clock:
    """A clock that only sleeping moves on."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.started = self.now

    async def sleep(self, seconds: float) -> None:
        assert seconds > 0
        self.now += seconds

    @property
    def passed(self) -> float:
        return self.now - self.started


@pytest.fixture
def clock() -> Iterator[Clock]:
    clock = Clock()
    with (
        patch("pyfidelity._core.login_page.time", Mock(monotonic=lambda: clock.now)),
        patch("pyfidelity._core.login_page.asyncio", Mock(sleep=clock.sleep)),
    ):
        yield clock


async def waited(
    clock: Clock,
    *shown: tuple[float, LoginPage],
    clicked_on: LoginPage | None = None,
    timeout_ms: int | None = None,
) -> LoginPage:
    """What wait() returns while the browser shows each page from its time on."""

    async def look(_browser: object) -> Reading:
        assert clock.passed < 10 * TIMEOUT, "the wait doesn't end"
        return Reading([page for since, page in shown if since <= clock.passed][-1])

    settings = ClientSettings(page_load_timeout_ms=TIMEOUT_MS)
    with patch("pyfidelity._core.login_page.look", look):
        no_answer = login_page.still_on(clicked_on) if clicked_on else None
        browser = Mock(settings=settings)
        return (await login_page.wait(browser, no_answer, timeout_ms=timeout_ms)).page


UNKNOWN = LoginPage.UNRECOGNISED
OFFERED = LoginPage.PUSH_OFFERED


@pytest.mark.parametrize("page", [page for page in LoginPage if page is not UNKNOWN])
@pytest.mark.asyncio
async def test_a_recognised_page_is_returned_at_once(page: LoginPage, clock: Clock):
    assert await waited(clock, (0, page)) is page
    assert clock.passed == 0


@pytest.mark.asyncio
async def test_a_page_that_shows_late_is_returned_as_soon_as_it_shows(clock: Clock):
    late = LoginPage.WRONG_CREDENTIALS

    assert await waited(clock, (0, UNKNOWN), (1.5, late)) is late
    assert clock.passed == 1.5


@pytest.mark.asyncio
async def test_an_unrecognised_page_is_returned_only_after_the_clients_timeout(clock: Clock):
    assert await waited(clock, (0, UNKNOWN)) is UNKNOWN
    assert clock.passed == TIMEOUT


@pytest.mark.asyncio
async def test_an_unrecognised_page_must_last_without_a_break(clock: Clock):
    """The page clicked on shows again in between, so the next page starts afresh."""
    shown = [(0, UNKNOWN), (1, OFFERED), (1.5, UNKNOWN)]

    assert await waited(clock, *shown, clicked_on=OFFERED) is UNKNOWN
    assert clock.passed == 1.5 + TIMEOUT


@pytest.mark.asyncio
async def test_the_page_clicked_on_is_returned_only_at_the_timeout(clock: Clock):
    assert await waited(clock, (0, OFFERED), clicked_on=OFFERED) is OFFERED
    assert clock.passed == TIMEOUT


@pytest.mark.parametrize(("timeout_ms", "waits"), [(5000, 5), (0, 0), (-1, 0)])
@pytest.mark.asyncio
async def test_the_callers_timeout_replaces_the_clients_for_that_page_only(
    timeout_ms: int, waits: int, clock: Clock
):
    assert await waited(clock, (0, OFFERED), clicked_on=OFFERED, timeout_ms=timeout_ms) is OFFERED
    assert clock.passed == waits

    started = clock.passed
    assert await waited(clock, (0, UNKNOWN), clicked_on=OFFERED, timeout_ms=timeout_ms) is UNKNOWN
    assert clock.passed == started + TIMEOUT


@pytest.mark.asyncio
async def test_another_page_after_a_click_is_returned_at_once(clock: Clock):
    shown = [(0, OFFERED), (0.5, LoginPage.PUSH_WAITING)]

    assert await waited(clock, *shown, clicked_on=OFFERED) is LoginPage.PUSH_WAITING
    assert clock.passed == 0.5


@pytest.mark.asyncio
async def test_a_look_that_fails_ends_the_wait():
    """As when the browser closed. No browser was started here, so the look fails itself."""
    with pytest.raises(BrowserError):
        await login_page.wait(AsyncBrowserManager(ClientSettings()))
