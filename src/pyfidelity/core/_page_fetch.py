"""Calls to Fidelity's JSON endpoints, made with fetch() inside the logged-in page.

A call leaves through the browser's own network stack with the page's cookies, while
Fidelity's scripts keep running in the page, as the web app's own calls do. It needs the
page on the origin it calls, and fails with BrowserError otherwise or if the page
navigates away while the call runs.

The module also reads a CSRF token's <meta> tag from the page or from fetched HTML, and
decides when a page or a call has landed on Fidelity's login page.

Response bodies hold every account number and balance, and the linked bank accounts'
account and routing numbers: no whole body goes into a log record or an exception, only
the single values a caller's error names.
"""

import json
from dataclasses import dataclass
from decimal import Decimal
from html.parser import HTMLParser
from http import HTTPStatus
from typing import Any, cast
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError

from pyfidelity.config import config
from pyfidelity.core.browser import AsyncBrowserManager
from pyfidelity.exceptions import AuthenticationError, BrowserError, FidelityAPIError

# AbortSignal.timeout() also covers reading the body. A timeout is returned rather
# than thrown so that Python can tell it apart from every other failure.
_FETCH_JS = """async ({url, method, headers, body, timeoutMs}) => {
    try {
        const r = await fetch(url, {
            method, headers, body, credentials: "include", signal: AbortSignal.timeout(timeoutMs),
        });
        const text = await r.text();
        return {timedOut: false, status: r.status, contentType: r.headers.get("content-type") ?? "",
                url: r.url, text};
    } catch (e) {
        if (e.name === "TimeoutError") return {timedOut: true};
        throw e;
    }
}"""

_META_CONTENT_JS = 'selector => document.querySelector(selector)?.getAttribute("content") ?? null'


@dataclass(frozen=True)
class FetchResponse:
    """What a fetch() call in the page got back."""

    status: int
    content_type: str
    url: str
    """The URL the response came from, after redirects."""
    text: str

    @property
    def ok(self) -> bool:
        """Whether the status is 2xx."""
        return HTTPStatus.OK <= self.status < HTTPStatus.MULTIPLE_CHOICES


async def _evaluate(
    browser: AsyncBrowserManager, script: str, arg: object, *, operation: str, url: str
) -> Any:
    """Run `script` in the page, turning a failure into BrowserError with `url` in its context."""
    # Both callers read browser.url first, which already raises for an unstarted
    # browser; this guard is there to narrow browser.page for pyright.
    if not browser.page:
        raise BrowserError(
            "Browser not initialized", operation=operation, context={"not_initialized": True}
        )
    try:
        return await browser.page.evaluate(script, arg)
    except PlaywrightError as e:
        raise BrowserError(
            f"Browser operation '{operation}' failed",
            operation=operation,
            context={"url": url, "playwright_error": type(e).__name__},
        ) from e


def _origin(url: str) -> str:
    """Return `url`'s scheme and host, as fetch() compares origins.

    >>> _origin("https://digital.fidelity.com/ftgw/digital/portfolio/summary?x=1")
    'https://digital.fidelity.com'
    """
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


async def fetch(
    browser: AsyncBrowserManager,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: str | None = None,
    timeout_ms: int | None = None,
) -> FetchResponse:
    """Call `url` from the browser's page and return what came back.

    Args:
        browser: Browser whose page makes the call; it must be on `url`'s
            origin, which callers navigate to first.
        url: URL to call.
        headers: Request headers.
        body: Request body, sent with POST; without one the call is a GET.
        timeout_ms: How long the call and reading its body may take, in
            milliseconds. Uses config.timeouts.element_wait if None.

    Returns:
        The response, whatever its status.

    Raises:
        BrowserError: If the browser is not started (context: not_initialized),
            the page is on another origin (context: url, page_origin,
            off_origin), the call times out (context: url, timeout,
            timeout_ms), or the page fails it, for example because it
            navigated away or the request did not reach Fidelity (context:
            url, playwright_error).
    """
    # From another origin the call is cross-origin, which the browser fails unless
    # Fidelity's CORS headers allow it, with an error that does not say why.
    if not same_origin(browser.url, url):
        raise BrowserError(
            "fetch() needs the page on the origin it calls",
            operation="fetch",
            context={"url": url, "page_origin": _origin(browser.url), "off_origin": True},
        )
    if timeout_ms is None:
        timeout_ms = config.timeouts.element_wait
    result = await _evaluate(
        browser,
        _FETCH_JS,
        {
            "url": url,
            "method": "GET" if body is None else "POST",
            "headers": headers or {},
            "body": body,
            "timeoutMs": timeout_ms,
        },
        operation="fetch",
        url=url,
    )
    if result["timedOut"]:
        raise BrowserError(
            f"Browser operation 'fetch' timed out after {timeout_ms} ms",
            operation="fetch",
            context={"url": url, "timeout": True, "timeout_ms": timeout_ms},
        )
    return FetchResponse(
        status=result["status"],
        content_type=result["contentType"],
        url=result["url"],
        text=result["text"],
    )


async def meta_content(browser: AsyncBrowserManager, selector: str) -> str | None:
    """Return the content attribute of the page's first element matching `selector`.

    Returns:
        The attribute's value, or None if no element matches or it has no
        content attribute.

    Raises:
        BrowserError: If the browser is not started or the page fails the lookup.
    """
    return await _evaluate(
        browser, _META_CONTENT_JS, selector, operation="meta_content", url=browser.url
    )


def same_origin(url: str, other: str) -> bool:
    """Whether two URLs share a scheme and host, so fetch() can call one from the other.

    >>> same_origin("https://digital.fidelity.com/a", "https://digital.fidelity.com/b?x=1")
    True
    >>> same_origin("about:blank", "https://digital.fidelity.com/b")
    False
    """
    return _origin(url) == _origin(other)


class _MetaContentParser(HTMLParser):
    """Finds the content of the first <meta> with a given name."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name
        self.content: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "meta" or self.content is not None:
            return
        values = dict(attrs)
        if values.get("name") == self.name:
            self.content = values.get("content")


def meta_content_in_html(html: str, name: str) -> str | None:
    """Return the content of the first <meta name=`name`> in `html`, or None.

    >>> meta_content_in_html('<head><meta content="t0k" name="csrf-token"></head>', "csrf-token")
    't0k'
    >>> meta_content_in_html("<head></head>", "csrf-token") is None
    True
    """
    parser = _MetaContentParser(name)
    parser.feed(html)
    parser.close()
    return parser.content


def is_login_url(url: str) -> bool:
    """Whether `url` is one of Fidelity's login pages, where it sends a signed-out session.

    >>> is_login_url("https://digital.fidelity.com/prgw/digital/login/full-page")
    True
    >>> is_login_url("https://digital.fidelity.com/ftgw/digital/transfer/?quicktransfer=cash-shares")
    False
    """
    path = urlsplit(url).path.lower()
    return "/login" in path or "/signin" in path


def check_signed_in(url: str, *, operation: str, status_code: int | None = None) -> None:
    """Raise AuthenticationError if Fidelity sent a page or a call to its login page.

    `AsyncAuthModule.validate_session()` raises the same error, which callers handle
    alike, with its own test for a login URL (issue 119): change the two together.

    Raises:
        AuthenticationError: If `url` is a login page (context:
            session_validation_error, reason, url, and status_code if given).
    """
    if not is_login_url(url):
        return
    context: dict[str, Any] = {
        "session_validation_error": True,
        "reason": "redirected_to_login",
        "url": url,
    }
    if status_code is not None:
        context["status_code"] = status_code
    raise AuthenticationError(
        "Session is not valid: redirected to login", operation=operation, context=context
    )


def check_ok(
    response: FetchResponse, *, error_class: type[FidelityAPIError], operation: str
) -> None:
    """Raise if the response is a redirect to login or an HTTP error.

    Args:
        response: The response to check.
        error_class: Exception raised for an HTTP error.
        operation: Name of the calling operation, for the error.

    Raises:
        AuthenticationError: If Fidelity sent the call to its login page.
        FidelityAPIError: An `error_class` if the status is not 2xx (context:
            status_code, url).
    """
    check_signed_in(response.url, operation=operation, status_code=response.status)
    if not response.ok:
        raise error_class(
            f"Fidelity answered with HTTP {response.status}",
            operation=operation,
            context={"status_code": response.status, "url": response.url},
        )


def read_json(
    response: FetchResponse, *, error_class: type[FidelityAPIError], operation: str
) -> object:
    """Check the response as check_ok() does, then parse its body as JSON.

    Numbers parse to int or Decimal, never float, so an amount keeps the exact
    digits Fidelity sent. NaN and Infinity parse to non-finite Decimals.

    Args:
        response: The response to read.
        error_class: Exception raised for an HTTP error or a body that is not JSON.
        operation: Name of the calling operation, for the error.

    Returns:
        The parsed body.

    Raises:
        AuthenticationError: If Fidelity sent the call to its login page.
        FidelityAPIError: An `error_class` if the status is not 2xx, or the
            body is not JSON (context: status_code, url, content_type).
    """
    check_ok(response, error_class=error_class, operation=operation)
    try:
        return json.loads(response.text, parse_float=Decimal, parse_constant=Decimal)
    except ValueError:
        pass
    # Raised outside the except block: a JSONDecodeError keeps the whole body in its
    # .doc, and even `raise ... from None` leaves it on __context__, which
    # original_exception and get_exception_chain() return.
    raise error_class(
        "Fidelity's response is not JSON",
        operation=operation,
        context={
            "status_code": response.status,
            "url": response.url,
            "content_type": response.content_type,
        },
    )


_CENTS_EXPONENT = -2  # two decimal places


def at_least_two_places(amount: Decimal) -> Decimal:
    """Return `amount` with at least two decimal places, never rounding one that has more.

    Fidelity's JSON drops trailing zeros (1234.5 for $1,234.50), where the page text
    pyfidelity read before kept them, so amounts read from JSON get them back.

    >>> at_least_two_places(Decimal("1234.5"))
    Decimal('1234.50')
    >>> at_least_two_places(Decimal(7))
    Decimal('7.00')
    >>> at_least_two_places(Decimal("0.0123"))
    Decimal('0.0123')
    >>> at_least_two_places(Decimal("-500.2"))
    Decimal('-500.20')
    """
    sign, digits, exponent = amount.as_tuple()
    if not isinstance(exponent, int) or exponent <= _CENTS_EXPONENT:  # non-finite, or has cents
        return amount
    # Built from its digits, not quantize(), which raises past the context's precision.
    padding = (0,) * (exponent - _CENTS_EXPONENT)
    return Decimal((sign, digits + padding, _CENTS_EXPONENT))


def object_or_empty(value: object) -> dict[str, object]:
    """Return `value` as a JSON object, or an empty one if it is not an object.

    >>> object_or_empty({"a": 1})
    {'a': 1}
    >>> object_or_empty(None)
    {}
    """
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}
