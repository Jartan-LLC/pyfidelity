"""What stands in for Playwright: the replaced launch, a site on fake pages, the same site's
trade ticket in Camoufox, and one wrapper that counts and fails operations on either.

The library's client and browser manager are real. Every address is on a host that can't
exist, and a page in Camoufox has every request answered inside the browser. No request may
be answered with a redirect: Playwright doesn't route the request that follows one.
"""

import asyncio
import inspect
import json
from collections import Counter
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Literal, NamedTuple, Self
from unittest.mock import patch

from playwright.async_api import (
    Browser,
    BrowserContext,
    Download,
    Keyboard,
    Locator,
    Page,
    Route,
)
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from pyfidelity._core.login_page import KNOWN_BY, LoginPage
from pyfidelity._pages import accounts, login, preview, session, ticket
from tests.leak_check import planted
from tests.leak_check.planted import with_query
from tests.test_ticket_entry import PAGE as TICKET_PAGE
from tests.test_ticket_entry import TICKET

HOST = "pyfidelity.invalid"


@contextmanager
def on_a_host_that_cannot_exist() -> Generator[None]:
    """Move every address the library knows, and those derived from it, to HOST."""
    real, fake = session.BASE_URL, f"https://{HOST}"
    modules: tuple[ModuleType, ...] = (session, login, accounts, ticket)
    patches = [
        patch.object(module, name, value.replace(real, fake))
        for module in modules
        for name, value in vars(module).items()
        if isinstance(value, str) and value.startswith(real)
    ]
    for each in patches:
        each.start()
    try:
        yield
    finally:
        for each in patches:
            each.stop()


# --- Operations ---

type OperationKind = Literal[
    "start", "navigate", "wait", "click", "type", "read", "evaluate", "download", "close"
]

# Of each asynchronous method the library may call on a Playwright object. One that isn't
# here fails the case, so a new kind of step can't go unseen.
KIND_OF: dict[str, OperationKind] = {
    "start": "start",
    "launch": "start",
    "new_context": "start",
    "new_page": "start",
    "goto": "navigate",
    "reload": "navigate",
    "wait_for_load_state": "wait",
    "wait_for_selector": "wait",
    "click": "click",
    "fill": "type",
    "type": "type",
    "press": "type",
    "blur": "type",
    "is_visible": "read",
    "is_checked": "read",
    "text_content": "read",
    "all_inner_texts": "read",
    "input_value": "read",
    "get_attribute": "read",
    "cookies": "read",
    "storage_state": "read",
    "evaluate": "evaluate",
    "evaluate_all": "evaluate",
    "wait_for_event": "download",
    "save_as": "download",
    "delete": "download",
    "close": "close",
    "stop": "close",
}

# What each kind fails with. A read, a download and a close have no text of their own that
# quotes the page, so they borrow one that does. A start fails before any page is loaded.
FAILURES: dict[OperationKind, PlaywrightError] = {
    "start": PlaywrightError("BrowserType.launch: Failed to launch the browser process"),
    "navigate": PlaywrightError(planted.NAVIGATION_ERROR),
    "wait": PlaywrightTimeoutError(planted.WAIT_ERROR),
    "click": PlaywrightTimeoutError(planted.CLICK_ERROR),
    "type": PlaywrightTimeoutError(planted.FILL_ERROR),
    "read": PlaywrightTimeoutError(planted.WAIT_ERROR),
    "evaluate": PlaywrightError(planted.SCRIPT_ERROR),
    "download": PlaywrightTimeoutError(planted.NAVIGATION_ERROR),
    "close": PlaywrightError(planted.NAVIGATION_ERROR),
}


type Part = Literal["call", "after the click"]


class Position(NamedTuple):
    """Where in a call an operation comes, however often the library polled before it.

    Only reads are polled, so the reads before the last other operation don't count. From
    the Place Order click on, operations are counted apart.
    """

    part: Part
    others: int
    """How many operations that aren't reads there were, with this one."""
    reads: int
    """How many reads there were since the last of those, with this one."""


_BEFORE_THE_CALL = Position("call", 0, 0)


@dataclass
class Operations:
    """The operations of one call, and what goes wrong in it.

    Attributes:
        failing: Where the operation fails with Playwright's error.
        cancelled: Where the caller cancels the call during the operation.
        uses: How often each kind was used, by part.
        first: Where each kind was first used, by part.
        last: Where each kind was last used, by part.
        reached: Whether the failing or cancelled operation came.
        unknown: The methods called that have no kind.
    """

    failing: Position | None = None
    cancelled: Position | None = None
    uses: Counter[tuple[Part, OperationKind]] = field(
        default_factory=Counter[tuple[Part, OperationKind]]
    )
    first: dict[tuple[Part, OperationKind], Position] = field(
        default_factory=dict[tuple[Part, OperationKind], Position]
    )
    last: dict[tuple[Part, OperationKind], Position] = field(
        default_factory=dict[tuple[Part, OperationKind], Position]
    )
    reached: bool = False
    unknown: set[str] = field(default_factory=set[str])
    _at: Position = _BEFORE_THE_CALL

    def before(self, name: str, args: tuple[object, ...]) -> None:
        """Count one operation, and make it fail or be cancelled if it is the one."""
        kind = KIND_OF.get(name)
        if kind is None:
            self.unknown.add(name)
            return
        if name == "click" and preview.VISIBLE_PLACE_ORDER_BUTTON in args:
            self._at = Position("after the click", 0, 0)
        part, others, reads = self._at
        at = Position(part, others, reads + 1) if kind == "read" else Position(part, others + 1, 0)
        self._at = at
        self.uses[part, kind] += 1
        self.first.setdefault((part, kind), at)
        self.last[part, kind] = at
        if at == self.cancelled:
            self.reached = True
            task = asyncio.current_task()
            assert task is not None
            task.cancel()  # takes effect where the operation next waits
        if at == self.failing:
            self.reached = True
            error = FAILURES[kind]
            raise type(error)(error.message)

    @contextmanager
    def counted(self) -> Generator[None]:
        """Count what is called on a Playwright object, real or fake, while the block runs."""
        patches = [
            patch.object(owner, name, self._wrapped(name, method))
            for owner in _PLAYWRIGHT_CLASSES
            for name, method in inspect.getmembers(owner, inspect.iscoroutinefunction)
            if not name.startswith("_")
        ]
        for each in patches:
            each.start()
        try:
            yield
        finally:
            for each in patches:
                each.stop()

    def _wrapped(
        self, name: str, method: Callable[..., Awaitable[object]]
    ) -> Callable[..., Awaitable[object]]:
        async def operation(*args: Any, **kwargs: Any) -> object:
            self.before(name, args)
            return await method(*args, **kwargs)

        return operation


# --- The site on fake pages ---


class _Fake:
    """A fake Playwright object. A method it lacks fails the case, not only the call."""

    def __init__(self, site: "FakeSite"):
        self.site = site

    def __getattr__(self, name: str) -> object:
        self.site.missing.add(f"{type(self).__name__}.{name}")
        raise AttributeError(name)


class Answer(NamedTuple):
    """What the site answers a request made in the page."""

    text: str
    status: int = 200
    url: str | None = None
    timed_out: bool = False


class FakeSite:
    """Fidelity's login, account and quote pages, as far as the library reads them.

    Every address, response and file holds planted values. Cases set the public attributes.
    """

    def __init__(self) -> None:
        # The page each step of a login leads to.
        self.after_credentials = LoginPage.SIGNED_IN
        self.after_notification = LoginPage.PUSH_WAITING
        self.after_other_way = LoginPage.SMS_OFFERED
        self.after_text = LoginPage.SMS_CODE_ENTRY
        self.after_code = LoginPage.SIGNED_IN
        self.rejects_code = False
        # Addresses that show the login page instead.
        self.signed_out_at: tuple[str, ...] = ()
        # The browser's address after a navigation, if not the one asked for.
        self.address: str | None = None
        self.answers = {
            accounts.TRANSFER_URL: Answer(planted.TRANSFER_PAGE),
            accounts.TRANSFER_ELIGIBILITY_FROM_URL: Answer(planted.account_response()),
            ticket.TRADE_CONTAINER_URL: Answer(planted.TICKET_CONTAINER),
            ticket.TRADE_QUOTE_URL: Answer(planted.quote_response()),
        }
        self.meta_token: str | None = planted.TOKEN
        self.positions_file = planted.POSITIONS_FILE

        self.missing: set[str] = set()
        self.used: set[str] = set()
        self.url = "about:blank"
        self.page: LoginPage | None = None
        self.code_rejected = False
        self.typed = ""
        self.ticked = False

    def show(self, page: LoginPage) -> None:
        """Show a page of the login, as its own scripts do."""
        self.page = page
        signed_in = page is LoginPage.SIGNED_IN
        self.url = with_query(session.SUMMARY_URL if signed_in else login.LOGIN_URL)

    def open(self, url: str) -> None:
        self.page = None
        self.url = with_query(login.LOGIN_URL if url in self.signed_out_at else url)
        if self.address is not None:
            self.url = self.address

    def clicked(self, selector: str) -> None:
        if selector == login.LOGIN_BUTTON:
            self._note_typed("credentials", planted.USERNAME + planted.PASSWORD)
            self.show(self.after_credentials)
        elif selector == login.SEND_NOTIFICATION_BUTTON:
            self.show(self.after_notification)
        elif selector == login.TRY_ANOTHER_WAY_LINK:
            self.show(self.after_other_way)
        elif selector == login.TEXT_ME_BUTTON:
            self.show(self.after_text)
        elif selector == login.SUBMIT_BUTTON:
            self._note_typed("code", planted.CODE)
            self.code_rejected = self.rejects_code
            self.show(self.after_code)
        elif selector == login.SAVE_DEVICE_CHECKBOX:
            self.ticked = True

    def _note_typed(self, what: str, expected: str) -> None:
        if self.typed == expected:
            self.used.add(what)
        self.typed = ""

    def shows(self, selector: str) -> bool:
        if self.page is None:
            return selector in (accounts.AVAILABLE_ACTIONS_BUTTON, accounts.DOWNLOAD_MENUITEM)
        if selector == login.CODE_REJECTED:
            return self.code_rejected
        if selector in (login.SAVE_DEVICE_CHECKBOX, login.TRY_ANOTHER_WAY_LINK):
            return True
        return selector in KNOWN_BY.get(self.page, ())


def saved_cookie() -> dict[str, object]:
    """Fidelity's session cookie, as Playwright's storage state holds it."""
    return {
        "name": "FC",
        "value": planted.COOKIE,
        "domain": HOST,
        "path": "/",
        "expires": -1,  # ends with the browser, as Fidelity's does
        "httpOnly": True,
        "secure": True,
        "sameSite": "Lax",
    }


class FakeKeyboard(_Fake):
    async def type(self, text: str) -> None:
        self.site.typed += text


class FakeDownload(_Fake):
    suggested_filename = "Portfolio_Positions.csv"

    @property
    def url(self) -> str:
        return with_query(f"blob:https://{HOST}/positions")

    async def save_as(self, path: Path) -> None:
        self.site.used.add("positions file")
        await asyncio.to_thread(path.write_bytes, self.site.positions_file)

    async def delete(self) -> None:
        pass


class _DownloadInfo:
    """What `async with page.expect_download()` gives; it fails on leaving, as Playwright's."""

    def __init__(self, page: "FakePage"):
        self._page = page
        self.value: asyncio.Future[object] = asyncio.get_running_loop().create_future()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, *_: object) -> None:
        if exc_type is None:
            self.value.set_result(await self._page.wait_for_event("download"))


class FakePage(_Fake):
    def __init__(self, site: FakeSite):
        super().__init__(site)
        self.keyboard = FakeKeyboard(site)

    @property
    def url(self) -> str:
        if planted.QUERY in self.site.url:
            self.site.used.add("address")
        return self.site.url

    async def goto(self, url: str, **_: object) -> None:
        self.site.open(url)

    async def wait_for_load_state(self, state: str, **_: object) -> None:
        pass

    async def wait_for_selector(self, selector: str, **_: object) -> None:
        assert self.site.shows(selector), selector

    async def click(self, selector: str, **_: object) -> None:
        self.site.clicked(selector)

    async def fill(self, selector: str, value: str, **_: object) -> None:
        assert value == "", selector

    async def is_visible(self, selector: str) -> bool:
        return self.site.shows(selector)

    async def is_checked(self, selector: str) -> bool:
        assert selector == login.SAVE_DEVICE_CHECKBOX
        return self.site.ticked

    async def evaluate(self, script: str, arg: Any) -> object:
        if isinstance(arg, str):  # the content of a meta element
            self.site.used.add("token")
            return self.site.meta_token
        self.site.used.add("response")
        answer = self.site.answers[arg["url"]]
        return {
            "timedOut": answer.timed_out,
            "status": answer.status,
            "contentType": "application/json",
            "url": with_query(answer.url or arg["url"]),
            "text": answer.text,
        }

    def expect_download(self) -> _DownloadInfo:
        return _DownloadInfo(self)

    async def wait_for_event(self, event: str) -> FakeDownload:
        return FakeDownload(self.site)

    async def close(self) -> None:
        pass


class FakeContext(_Fake):
    async def new_page(self) -> FakePage:
        return FakePage(self.site)

    async def cookies(self) -> list[dict[str, object]]:
        self.site.used.add("cookies")
        return [saved_cookie()]

    async def storage_state(self) -> dict[str, object]:
        self.site.used.add("cookies")
        return {"cookies": [saved_cookie()], "origins": []}

    async def close(self) -> None:
        pass


class FakeBrowser(_Fake):
    async def new_context(self, *, storage_state: object = None, **_: object) -> FakeContext:
        if planted.COOKIE in json.dumps(storage_state):
            self.site.used.add("session file")
        return FakeContext(self.site)

    async def close(self) -> None:
        pass


# --- The trade ticket in Camoufox ---


class TicketSite:
    """The synthetic trade ticket of tests/ticket_page.html, with planted values.

    Every request of a context is answered here. Cases set the public attributes.
    """

    def __init__(self) -> None:
        # What differs from the page's defaults: see TICKET in tests/test_ticket_entry.py.
        self.config: dict[str, object] = {}
        self.quote = planted.quote_response()
        # Addresses that show the login page instead.
        self.signed_out_at: tuple[str, ...] = ()

        self.missing: set[str] = set()
        self.used: set[str] = set()

    async def answer(self, route: Route) -> None:
        url = route.request.url
        address = url.partition("?")[0]
        if address == ticket.TRADE_QUOTE_URL:
            self.used.add("quote")
            await route.fulfill(content_type="application/json", body=self.quote)
        elif address == ticket.TRADE_CONTAINER_URL:
            self.used.add("token")
            await route.fulfill(content_type="text/html", body=planted.TICKET_CONTAINER)
        else:
            shown = login.LOGIN_URL if address in self.signed_out_at else address
            await route.fulfill(content_type="text/html", body=self._page(shown))

    def _page(self, address: str) -> str:
        """The page's HTML, which gives itself a planted address."""
        body = planted.QUOTED_PAGE if address != ticket.TRADE_URL else self._ticket_page()
        if address == ticket.TRADE_URL:
            self.used.add("ticket")
        moved = json.dumps(with_query(address))
        return f"{body}<script>history.replaceState(null, '', {moved})</script>"

    def _ticket_page(self) -> str:
        assert self.config.keys() <= TICKET.keys()
        listed = {"accounts": [f"{planted.HOLDER_NAME} ({planted.ACCOUNT})"]}
        config = json.dumps(TICKET | listed | self.config)
        # "</" would end the script element early.
        page = TICKET_PAGE.replace("__CONFIG__", config.replace("</", "<\\/"))
        return f"{page}<p hidden>{planted.UNREADABLE_BALANCE} {planted.USERNAME}</p>"


class SharedBrowser:
    """The one real browser of the run, as each client's own.

    A client closes only the context it opened.
    """

    def __init__(self, browser: Browser, site: TicketSite):
        self._browser = browser
        self._site = site

    async def new_context(self, *, storage_state: Any = None, **options: Any) -> BrowserContext:
        if planted.COOKIE in json.dumps(storage_state):
            self._site.used.add("session file")
        context = await self._browser.new_context(storage_state=storage_state, **options)
        await context.route("**/*", self._site.answer)
        return context

    async def close(self) -> None:
        pass


# --- The launch ---


class FakeDriver:
    """What async_playwright() gives, and the Playwright it starts."""

    async def start(self) -> Self:
        return self

    async def stop(self) -> None:
        pass


class FakeLauncher:
    """What Camoufox's AsyncNewBrowser() is replaced with."""

    def __init__(self, browser: object):
        self._browser = browser

    async def launch(self) -> object:
        return self._browser


_PLAYWRIGHT_CLASSES = (
    *(FakeKeyboard, FakeDownload, FakePage, FakeContext, FakeBrowser, FakeDriver, FakeLauncher),
    *(Keyboard, Download, Locator, Page, BrowserContext),
    SharedBrowser,
)


@contextmanager
def launching(browser: object) -> Generator[None]:
    """Make every start of a browser manager give `browser`, without the pacing pauses."""
    launcher = FakeLauncher(browser)

    async def new_browser(*_: object, **__: object) -> object:
        return await launcher.launch()

    async def no_pause(_seconds: float) -> None:
        await asyncio.sleep(0)

    with (
        patch("pyfidelity._core.browser.async_playwright", FakeDriver),
        patch("pyfidelity._core.browser.AsyncNewBrowser", new_browser),
        patch("pyfidelity._core.browser.require_fetched_browser"),
        patch(
            "pyfidelity._core.browser.generate_fingerprint",
            return_value={"navigator.userAgent": planted.FINGERPRINT},
        ),
        patch("pyfidelity._core.browser.asyncio", SimpleNamespace(sleep=no_pause)),
    ):
        yield
