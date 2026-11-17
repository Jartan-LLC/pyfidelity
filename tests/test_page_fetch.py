"""Unit tests for the calls pyfidelity makes with fetch() inside the logged-in page.

Most tests mock page.evaluate. The in-page tests run the real script in the locally
fetched Camoufox browser on a made-up origin whose every request a route answers, so
nothing reaches the network and no credentials are used; they skip when the browser
was never fetched (`python -m camoufox fetch`).
"""

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Route

from pyfidelity.config import config
from pyfidelity.core import _page_fetch
from pyfidelity.core._page_fetch import FetchResponse
from pyfidelity.core.browser import AsyncBrowserManager
from pyfidelity.exceptions import AccountError, AuthenticationError, BrowserError, TradingError
from tests import skip_if_camoufox_not_fetched

pytestmark = pytest.mark.unit

URL = config.TRADE_QUOTE_URL


def browser_answering(result: Any) -> Mock:
    """A browser whose page's evaluate returns `result`, or raises it if it is an exception."""
    browser = Mock(url=config.SUMMARY_URL)
    if isinstance(result, BaseException):
        browser.page.evaluate = AsyncMock(side_effect=result)
    else:
        browser.page.evaluate = AsyncMock(return_value=result)
    return browser


def answer(status: int = 200, text: str = "{}", url: str = URL) -> dict[str, Any]:
    return {
        "timedOut": False,
        "status": status,
        "contentType": "application/json",
        "url": url,
        "text": text,
    }


def response(status: int = 200, text: str = "{}", url: str = URL) -> FetchResponse:
    return FetchResponse(status=status, content_type="application/json", url=url, text=text)


@pytest.mark.asyncio
async def test_fetch_posts_a_body_and_returns_the_response():
    """A call with a body is a POST; the response comes back as the page saw it."""
    browser = browser_answering(answer(201, '{"a": 1}', url=f"{URL}?after=redirect"))

    result = await _page_fetch.fetch(
        browser, URL, headers={"x-csrf-token": "t"}, body='{"symbols": "NOK"}', timeout_ms=1234
    )

    assert result == FetchResponse(201, "application/json", f"{URL}?after=redirect", '{"a": 1}')
    (_script, arg) = browser.page.evaluate.await_args.args
    assert arg == {
        "url": URL,
        "method": "POST",
        "headers": {"x-csrf-token": "t"},
        "body": '{"symbols": "NOK"}',
        "timeoutMs": 1234,
    }


@pytest.mark.asyncio
async def test_fetch_without_a_body_is_a_get_with_the_element_wait():
    """Without a body the call is a GET, and it times out after config.timeouts.element_wait."""
    browser = browser_answering(answer())

    await _page_fetch.fetch(browser, URL)

    (_script, arg) = browser.page.evaluate.await_args.args
    assert arg["method"] == "GET"
    assert arg["headers"] == {}
    assert arg["body"] is None
    assert arg["timeoutMs"] == config.timeouts.element_wait


@pytest.mark.asyncio
async def test_a_call_that_times_out_raises_browser_error():
    """A timeout in the page raises BrowserError marked as a timeout."""
    browser = browser_answering({"timedOut": True})

    with pytest.raises(BrowserError) as excinfo:
        await _page_fetch.fetch(browser, URL, timeout_ms=50)

    assert excinfo.value.context == {"url": URL, "timeout": True, "timeout_ms": 50}


@pytest.mark.asyncio
async def test_a_call_the_page_fails_raises_browser_error():
    """A failed evaluate (navigation, network error) raises BrowserError with the URL."""
    failure = PlaywrightError("TypeError: NetworkError when attempting to fetch resource.")
    browser = browser_answering(failure)

    with pytest.raises(BrowserError) as excinfo:
        await _page_fetch.fetch(browser, URL)

    assert excinfo.value.context == {"url": URL, "playwright_error": "Error"}
    assert excinfo.value.__cause__ is failure


@pytest.mark.asyncio
async def test_a_browser_without_a_page_raises_browser_error():
    """Before the browser starts, no call is attempted."""
    browser = AsyncBrowserManager(headless=True)

    with pytest.raises(BrowserError) as excinfo:
        await _page_fetch.fetch(browser, URL)

    assert excinfo.value.context["not_initialized"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("page_url", "origin"),
    [
        ("about:blank", "about://"),
        ("https://digital.fidelity.com.example.test/", "https://digital.fidelity.com.example.test"),
        ("http://digital.fidelity.com/", "http://digital.fidelity.com"),
    ],
)
async def test_a_page_on_another_origin_raises_browser_error(page_url: str, origin: str):
    """A page off the called URL's origin fails before any call, naming only its origin."""
    browser = browser_answering(answer())
    browser.url = f"{page_url}?q=private"

    with pytest.raises(BrowserError) as excinfo:
        await _page_fetch.fetch(browser, URL)

    assert excinfo.value.context == {"url": URL, "page_origin": origin, "off_origin": True}
    browser.page.evaluate.assert_not_awaited()


@pytest.mark.asyncio
async def test_meta_content_passes_the_selector():
    """The lookup returns what the page found for the selector."""
    browser = browser_answering("token")

    assert await _page_fetch.meta_content(browser, 'meta[name="csrf-token"]') == "token"
    assert browser.page.evaluate.await_args.args[1] == 'meta[name="csrf-token"]'


@pytest.mark.asyncio
async def test_a_failed_meta_lookup_names_itself_not_a_fetch():
    """The lookup makes no request, so its error does not report one."""
    browser = browser_answering(PlaywrightError("Execution context was destroyed"))

    with pytest.raises(BrowserError) as excinfo:
        await _page_fetch.meta_content(browser, 'meta[name="csrf-token"]')

    assert excinfo.value.operation == "meta_content"
    assert "fetch" not in str(excinfo.value)
    assert excinfo.value.context["url"] == config.SUMMARY_URL


def test_read_json_keeps_exact_numbers():
    """Decimals keep the digits sent; integers stay int; NaN is a non-finite Decimal."""
    data = _page_fetch.read_json(
        response(text='{"a": 0.1, "b": 1234567.89, "c": 7, "d": NaN}'),
        error_class=AccountError,
        operation="op",
    )

    fields = _page_fetch.object_or_empty(data)
    nan = fields.pop("d")
    assert fields == {"a": Decimal("0.1"), "b": Decimal("1234567.89"), "c": 7}
    assert isinstance(fields["c"], int)
    assert isinstance(nan, Decimal)
    assert nan.is_nan()


@pytest.mark.parametrize("error_class", [AccountError, TradingError])
@pytest.mark.parametrize("status", [199, 302, 404, 500])
def test_an_http_error_raises_the_callers_error(
    error_class: type[AccountError | TradingError], status: int
):
    """A status outside 2xx raises the caller's error class with the status and URL."""
    with pytest.raises(error_class) as excinfo:
        _page_fetch.read_json(response(status=status), error_class=error_class, operation="op")

    assert excinfo.value.context == {"status_code": status, "url": URL}
    assert excinfo.value.operation == "op"


def test_a_body_that_is_not_json_raises_without_the_body():
    """The error neither chains nor keeps the decode error, which holds the body in its
    .doc, and does not quote the body."""
    with pytest.raises(TradingError) as excinfo:
        _page_fetch.read_json(
            response(text="<html>Z12345678</html>"), error_class=TradingError, operation="op"
        )

    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None
    assert excinfo.value.get_exception_chain() == [excinfo.value]
    assert "Z12345678" not in str(excinfo.value)
    assert "Z12345678" not in repr(excinfo.value.context)


@pytest.mark.parametrize(
    "url",
    [
        "https://digital.fidelity.com/prgw/digital/login/full-page?AuthRedUrl=x",
        "https://digital.fidelity.com/prgw/digital/signin/retail",
    ],
)
def test_a_redirect_to_login_raises_authentication_error(url: str):
    """A call that ends on a login page means the session is signed out, whatever the status."""
    with pytest.raises(AuthenticationError) as excinfo:
        _page_fetch.check_ok(response(url=url), error_class=AccountError, operation="op")

    assert excinfo.value.context == {
        "session_validation_error": True,
        "reason": "redirected_to_login",
        "url": url,
        "status_code": 200,
    }


@pytest.mark.parametrize(
    "url",
    [
        config.TRANSFER_URL,
        config.TRANSFER_ELIGIBILITY_FROM_URL,
        "https://digital.fidelity.com/ftgw/digital/portfolio/summary?next=/login",
    ],
)
def test_other_urls_are_not_login_pages(url: str):
    """Only the path decides; a query naming login does not."""
    assert not _page_fetch.is_login_url(url)


ORIGIN = "https://pyfidelity.test"


@contextlib.asynccontextmanager
async def page_on_fake_origin() -> AsyncGenerator[AsyncBrowserManager]:
    """Camoufox on ORIGIN, holding a session cookie, with every request answered by a route.

    /echo answers with the request's method, body and headers as JSON; /slow answers
    only once the test is over; any other path is refused.
    """
    manager = AsyncBrowserManager(headless=True)
    try:
        await manager.start()
    except BrowserError as e:
        skip_if_camoufox_not_fetched(e)
        raise
    released = asyncio.Event()

    async def answer_route(route: Route) -> None:
        request = route.request
        path = request.url.removeprefix(ORIGIN)
        if path == "/":
            await route.fulfill(content_type="text/html", body="<title>origin</title>")
        elif path == "/echo":
            headers = await request.all_headers()
            await route.fulfill(
                json={
                    "method": request.method,
                    "body": request.post_data,
                    "cookie": headers.get("cookie"),
                    "token": headers.get("x-csrf-token"),
                }
            )
        elif path == "/slow":
            await released.wait()
            # The page gave up on the request, so Playwright may refuse the answer.
            with contextlib.suppress(PlaywrightError):
                await route.fulfill(json={})
        else:
            await route.abort()

    try:
        assert manager.context is not None
        assert manager.page is not None
        await manager.context.add_cookies(
            [{"name": "session", "value": "made-up", "url": f"{ORIGIN}/"}]
        )
        await manager.context.route("**/*", answer_route)
        await manager.page.goto(f"{ORIGIN}/")
        yield manager
    finally:
        released.set()
        await manager.close()


@pytest.mark.asyncio
async def test_in_page_fetch_sends_the_request_with_the_pages_cookies():
    """The real script sends a body as a POST and none as a GET, with the headers and the
    origin's cookies, and returns the status, content type, URL and body."""
    async with page_on_fake_origin() as browser:
        posted = await _page_fetch.fetch(
            browser, f"{ORIGIN}/echo", headers={"x-csrf-token": "t"}, body='{"a": 1}'
        )
        got = await _page_fetch.fetch(browser, f"{ORIGIN}/echo")

    assert (posted.status, posted.url) == (200, f"{ORIGIN}/echo")
    assert posted.content_type.startswith("application/json")
    assert json.loads(posted.text) == {
        "method": "POST",
        "body": '{"a": 1}',
        "cookie": "session=made-up",
        "token": "t",
    }
    assert json.loads(got.text) == {
        "method": "GET",
        "body": None,
        "cookie": "session=made-up",
        "token": None,
    }


@pytest.mark.asyncio
async def test_in_page_fetch_that_times_out_raises_browser_error():
    """The real script reports its own timeout, which fetch() raises as a timeout."""
    async with page_on_fake_origin() as browser:
        with pytest.raises(BrowserError) as excinfo:
            await _page_fetch.fetch(browser, f"{ORIGIN}/slow", timeout_ms=200)

    assert excinfo.value.context == {"url": f"{ORIGIN}/slow", "timeout": True, "timeout_ms": 200}


@pytest.mark.asyncio
async def test_in_page_fetch_that_fails_raises_browser_error():
    """A request the network refuses fails in the page and is not taken for a timeout."""
    async with page_on_fake_origin() as browser:
        with pytest.raises(BrowserError) as excinfo:
            await _page_fetch.fetch(browser, f"{ORIGIN}/refused")

    assert excinfo.value.context == {"url": f"{ORIGIN}/refused", "playwright_error": "Error"}


@pytest.mark.parametrize(
    ("html", "token"),
    [
        ('<meta name="csrf-token" content="a1">', "a1"),
        ("<META NAME='csrf-token' CONTENT='a2'>", "a2"),
        ('<meta name="other" content="x"><meta name="csrf-token" content="a3">', "a3"),
        ('<meta name="csrf-token" content="a4"><meta name="csrf-token" content="b">', "a4"),
        ('<meta name="csrf-token">', None),
        ('<meta name="CSRF-TOKEN" content="x">', None),
        ('<script>var s = \'<meta name="csrf-token" content="x">\';</script>', None),
        ("", None),
    ],
)
def test_meta_content_in_html_reads_only_the_named_meta_tag(html: str, token: str | None):
    """The first <meta> whose name matches exactly gives the token; text inside a script
    is not a tag."""
    assert _page_fetch.meta_content_in_html(html, "csrf-token") == token


@pytest.mark.parametrize(
    ("amount", "padded"),
    [
        ("1234.5", "1234.50"),
        ("7", "7.00"),
        ("0", "0.00"),
        ("0.0123", "0.0123"),
        ("12.345678901234567890", "12.345678901234567890"),
        ("-500.2", "-500.20"),
        ("-7", "-7.00"),
        ("1E+2", "100.00"),
        ("1E+30", "1000000000000000000000000000000.00"),
        ("NaN", "NaN"),
        ("Infinity", "Infinity"),
        ("-Infinity", "-Infinity"),
    ],
)
def test_amounts_get_at_least_two_decimal_places_and_are_never_rounded(amount: str, padded: str):
    """Padding adds trailing zeros up to cents and leaves an amount with more places as
    it is, past the decimal context's 28-digit precision too."""
    assert str(_page_fetch.at_least_two_places(Decimal(amount))) == padded
