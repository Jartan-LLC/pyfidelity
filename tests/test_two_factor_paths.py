"""Whole 2FA logins in a real browser, from the login form to a logged-in client (#150).

The pages are the fixtures of tests/fixtures/login/ in the locally fetched Camoufox. A script
in the served page swaps in the next one on a click, as Fidelity's pages do without a new
address. The site's address can't exist: the browser answers it from here and refuses every
other request, so nothing reaches Fidelity. The tests skip when the browser was never fetched
(`python -m camoufox fetch`).
"""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import pytest
import pytest_asyncio
from playwright.async_api import BrowserContext, Page, Route

from pyfidelity import (
    AppNotificationRequiredError,
    BrowserError,
    FidelityAsyncClient,
    TOTPCodeRequiredError,
    TwoFactorCodeRejectedError,
)
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._pages import login, session
from pyfidelity._settings import ClientSettings
from tests import skip_if_camoufox_not_fetched
from tests.test_login_page import fixture_html

pytestmark = [
    pytest.mark.unit,
    pytest.mark.auth,
    # The tests share a browser, and so its event loop.
    pytest.mark.asyncio(loop_scope="module"),
]

HOST = "pyfidelity.invalid"
SUMMARY_PATH = "/ftgw/digital/portfolio/summary"
LOGIN_PATH = "/prgw/digital/login/full-page"
RIGHT_CODE = "271828"
WRONG_CODE = "314159"

LOGIN_FORM = """
<input id="dom-username-input"><input id="dom-pswd-input" type="password">
<button type="button">Log in</button>
"""
SHOWN_AFTER_A_CLICK_ON = {
    "Send notification": "push-waiting",
    "Try another way": "sms-offered",
    "Text me the code": "sms-code-entry",
}
# The clicks and codes are logged in the page's sessionStorage: a function Playwright exposes
# to the page can't be called from the page's own script in Camoufox.
SCRIPT = """
const site = %s;
const record = entry => {
  sessionStorage.log = JSON.stringify([...JSON.parse(sessionStorage.log || "[]"), entry]);
};
const signIn = () => { location = site.summary; };
const show = name => {
  document.body.innerHTML = site.pages[name];
  if (name === "push-waiting" && site.approved) setTimeout(signIn, 500);
};
document.addEventListener("submit", event => event.preventDefault());
document.addEventListener("click", event => {
  const clicked = event.target.closest("a, button");
  if (!clicked) return;
  event.preventDefault();
  const text = clicked.textContent.trim();
  record(text);
  if (text === "Log in") show(site.first);
  if (text in site.next) show(site.next[text]);
  if (text === "Submit") {
    const code = document.querySelector("#dom-otp-code-input, #security-code").value;
    record(code);
    if (code === site.code) setTimeout(signIn, 300); else show("sms-code-rejected");
  }
});
show("form");
"""


class Site:
    """The site in one browser context: what it served, refused and navigated to."""

    def __init__(self, page: Page):
        self.page = page
        self.first = ""
        self.approved = False
        self.navigations: list[str] = []
        self.refused: list[str] = []
        page.on("framenavigated", lambda frame: self.navigations.append(urlsplit(frame.url).path))

    async def answer(self, route: Route) -> None:
        url = urlsplit(route.request.url)
        if url.hostname != HOST:
            self.refused.append(route.request.url)
            await route.abort()
            return
        headers: dict[str, str] = {}
        body = ""
        if url.path == LOGIN_PATH:
            body = f"<body></body><script>{self.script()}</script>"
        elif url.path == SUMMARY_PATH:
            body = fixture_html("summary")
            headers["set-cookie"] = "FC=session; Path=/; Secure"
        await route.fulfill(status=200, content_type="text/html", headers=headers, body=body)

    def script(self) -> str:
        shown = {*SHOWN_AFTER_A_CLICK_ON.values(), self.first, "sms-code-rejected"}
        site = {
            "pages": {"form": LOGIN_FORM, **{name: fixture_html(name) for name in shown}},
            "next": SHOWN_AFTER_A_CLICK_ON,
            "first": self.first,
            "approved": self.approved,
            "code": RIGHT_CODE,
            "summary": SUMMARY_PATH,
        }
        # "</" would end the script element early.
        return SCRIPT % json.dumps(site).replace("</", "<\\/")

    async def log(self) -> list[str]:
        """The buttons and links clicked, and the codes sent, in order."""
        return json.loads(await self.page.evaluate("sessionStorage.log"))


@pytest.fixture(autouse=True)
def an_address_that_cannot_exist() -> Iterator[None]:
    base = f"https://{HOST}"
    with (
        patch.object(session, "BASE_URL", base),
        patch.object(session, "SUMMARY_URL", base + SUMMARY_PATH),
        patch.object(login, "LOGIN_URL", base + LOGIN_PATH),
    ):
        yield


@pytest.fixture(autouse=True)
def short_pauses() -> Iterator[None]:
    """Shorten the pacing pause and the gaps between keys, which no local page needs."""

    async def sleep(seconds: float) -> None:
        await asyncio.sleep(min(seconds, 0.01))

    with patch("pyfidelity._core.browser.asyncio", Mock(wraps=asyncio, sleep=sleep)):
        yield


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
async def context(camoufox: AsyncBrowserManager) -> AsyncIterator[BrowserContext]:
    assert camoufox.browser is not None
    context = await camoufox.browser.new_context()
    yield context
    await context.close()


@pytest_asyncio.fixture(loop_scope="module")
async def site(context: BrowserContext) -> AsyncIterator[Site]:
    site = Site(await context.new_page())
    await context.route("**/*", site.answer)
    yield site
    assert site.refused == []


@pytest.fixture
def client(context: BrowserContext, site: Site) -> FidelityAsyncClient:
    """A client whose browser starts as a page of the shared one."""
    client = FidelityAsyncClient(page_load_timeout_ms=5000, element_timeout_ms=5000)
    manager = client._browser

    async def start(*_options: object, **_named_options: object) -> None:
        manager.context = context
        manager.page = site.page

    manager.start = start
    return client


async def test_a_push_that_is_approved(client: FidelityAsyncClient, site: Site):
    site.first, site.approved = "push-offered", True

    with pytest.raises(AppNotificationRequiredError):
        await client.login("user", "password")
    assert not client.is_authenticated
    await client.confirm_2fa(timeout_ms=10_000)

    assert client.is_authenticated
    assert client.username == "user"
    assert await site.log() == ["Log in", "Send notification"]


async def test_a_push_then_a_text_with_a_wrong_code_first(client: FidelityAsyncClient, site: Site):
    site.first = "push-offered"

    with pytest.raises(AppNotificationRequiredError):
        await client.login("user", "password")
    with pytest.raises(AppNotificationRequiredError):
        await client.confirm_2fa(timeout_ms=300)
    assert await client.request_sms_code() is True
    assert await client.request_sms_code() is True

    before = list(site.navigations)
    with pytest.raises(TwoFactorCodeRejectedError):
        await client.submit_2fa(WRONG_CODE)
    assert site.navigations == before
    assert not client.is_authenticated
    await client.submit_2fa(RIGHT_CODE)

    assert client.is_authenticated
    assert await site.log() == [
        "Log in",
        "Send notification",
        "Try another way",
        "Text me the code",
        "Submit",
        WRONG_CODE,
        "Submit",
        RIGHT_CODE,
    ]
    # Fidelity's own redirect, then the session check.
    assert site.navigations[len(before) :] == [SUMMARY_PATH, SUMMARY_PATH]


async def test_an_authenticator_apps_code(client: FidelityAsyncClient, site: Site):
    site.first = "totp-six-x"

    with pytest.raises(TOTPCodeRequiredError):
        await client.login("user", "password")
    await client.submit_2fa(RIGHT_CODE)

    assert client.is_authenticated
    assert await site.log() == ["Log in", "Submit", RIGHT_CODE]
