"""Which login page the browser shows, now or once it settles.

Nothing here acts on a page: what to do about it is its caller's decision.
"""

import asyncio
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum, auto
from types import MappingProxyType

from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._pages import login, session

_LOOK_INTERVAL_SECONDS = 0.25


class LoginPage(Enum):
    """The pages a login can show."""

    SIGNED_IN = auto()
    WRONG_CREDENTIALS = auto()
    RATE_LIMITED = auto()
    PUSH_OFFERED = auto()
    PUSH_WAITING = auto()
    PUSH_OVER = auto()
    SMS_OFFERED = auto()
    SMS_CODE_ENTRY = auto()
    TOTP_CODE_ENTRY = auto()
    UNRECOGNISED = auto()


# What must all be visible on a page. No two fit one page, so their order decides nothing.
# The signed-in page is known by its address instead.
KNOWN_BY: Mapping[LoginPage, tuple[str, ...]] = MappingProxyType(
    {
        LoginPage.WRONG_CREDENTIALS: (login.INVALID_CREDENTIALS,),
        LoginPage.RATE_LIMITED: (login.RATE_LIMIT_ERROR,),
        LoginPage.PUSH_OFFERED: (login.SEND_NOTIFICATION_BUTTON,),
        LoginPage.PUSH_WAITING: (login.NOTIFICATION_SENT_HEADER,),
        LoginPage.PUSH_OVER: (login.TIMEOUT_HEADER,),
        LoginPage.SMS_OFFERED: (login.TEXT_ME_BUTTON,),
        LoginPage.SMS_CODE_ENTRY: (login.CODE_INPUT, login.SMS_CODE_PROMPT),
        LoginPage.TOTP_CODE_ENTRY: (login.CODE_INPUT, login.TOTP_CODE_PROMPT),
    }
)

CODE_ENTRY_PAGES = (LoginPage.SMS_CODE_ENTRY, LoginPage.TOTP_CODE_ENTRY)


@dataclass(frozen=True)
class Reading:
    """What one look at the browser found.

    Attributes:
        page: The page shown.
        code_rejected: Whether a code entry page marks the code as rejected. False on
            any other page.
    """

    page: LoginPage
    code_rejected: bool = False


def is_signed_in_address(url: str) -> bool:
    """Whether `url` is the portfolio summary, and not a login page that names it."""
    return session.names_summary_page(url) and not session.is_login_url(url)


async def look(browser: AsyncBrowserManager) -> Reading:
    """Say which page the browser shows now, without waiting or acting on it.

    Raises:
        BrowserError: If the page can't be read, as when the browser closed.
    """
    if is_signed_in_address(browser.url):
        return Reading(LoginPage.SIGNED_IN)
    for page, selectors in KNOWN_BY.items():
        if await _all_visible(browser, selectors):
            rejected = page in CODE_ENTRY_PAGES and await browser.is_visible(login.CODE_REJECTED)
            return Reading(page, code_rejected=rejected)
    return Reading(LoginPage.UNRECOGNISED)


async def _all_visible(browser: AsyncBrowserManager, selectors: tuple[str, ...]) -> bool:
    for selector in selectors:
        if not await browser.is_visible(selector):
            return False
    return True


type NoAnswer = Callable[[Reading], bool]


def still_on(page: LoginPage) -> NoAnswer:
    """The test for wait() after a click on `page`, which shows until the next one does."""
    return lambda reading: reading.page is page


def unanswered_code(entry: LoginPage, *, marked: bool) -> NoAnswer:
    """The test for wait() after a code was sent from the page `entry`.

    Args:
        entry: The code entry page the code was sent from.
        marked: Whether that page still marked the last code as rejected when this one was
            sent. The mark then says nothing about this code until it has gone and come back.
    """

    def no_answer(reading: Reading) -> bool:
        nonlocal marked
        if reading.page is entry and reading.code_rejected:
            return marked
        marked = False
        return reading.page is entry

    return no_answer


async def wait(
    browser: AsyncBrowserManager,
    no_answer: NoAnswer | None = None,
    *,
    timeout_ms: int | None = None,
) -> Reading:
    """Look until the browser shows a page that is an answer.

    A recognised page is one at once, unless `no_answer` says otherwise. An unrecognised
    page may still be loading or redirecting, so it is one only after lasting the client's
    page-load timeout without a break. The wait ends within about both timeouts together.

    Args:
        browser: The browser to look at.
        no_answer: Says which readings are no answer yet, such as the page the caller just
            clicked on. It is asked once about each look, in order. Such a reading is
            returned only once `timeout_ms` has passed since the wait began.
        timeout_ms: How long to wait past those readings; zero or less looks once. The
            client's page-load timeout if None.

    Returns:
        The last look: the answer, or the reading that was still none when the time was up.

    Raises:
        BrowserError: If the page can't be read, as when the browser closed.
    """
    page_load_timeout_ms = browser.settings.page_load_timeout_ms
    timeout = (page_load_timeout_ms if timeout_ms is None else timeout_ms) / 1000
    started = time.monotonic()
    unrecognised_since: float | None = None
    while True:
        reading = await look(browser)
        now = time.monotonic()
        pending = no_answer is not None and no_answer(reading)
        if reading.page is LoginPage.UNRECOGNISED:
            if unrecognised_since is None:
                unrecognised_since = now
            pending = now - unrecognised_since < page_load_timeout_ms / 1000
        else:
            unrecognised_since = None
            pending = pending and now - started < timeout
        if not pending:
            return reading
        await asyncio.sleep(_LOOK_INTERVAL_SECONDS)
