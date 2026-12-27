"""Calling Fidelity's endpoints from the logged-in page, and checking what came back.

A call is made with fetch() inside the page, so it leaves through the browser's own
network stack with the page's cookies, while Fidelity's scripts keep running in the page,
as the web app's own calls do. It needs the page on the origin it calls, and fails with
BrowserError otherwise or if the page navigates away while the call runs. meta_content()
reads a <meta> tag's content from the page itself, with no call.

A page or a call that ends on Fidelity's login page raises SessionExpiredError; a
response that is an HTTP error, or is not JSON where JSON is read, raises the caller's
error. reports_expired_session() does the same for a step that fails because the page is
the login page.

Response bodies hold every account number and balance, and the linked bank accounts'
account and routing numbers: no whole body goes into a log record or an exception, only
the single values a caller's error names.
"""

import json
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from http import HTTPStatus
from typing import Any
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError

from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._pages import session
from pyfidelity.exceptions import (
    BrowserError,
    BrowserTimeoutError,
    FidelityAPIError,
    SessionExpiredError,
)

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
            milliseconds. Uses the browser's element timeout if None.

    Returns:
        The response, whatever its status.

    Raises:
        BrowserTimeoutError: If the call times out.
        BrowserError: If the browser is not started, the page is on another
            origin, or the page fails the call, for example because it
            navigated away or the request did not reach Fidelity.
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
        timeout_ms = browser.settings.element_timeout_ms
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
        raise BrowserTimeoutError(
            f"Browser operation 'fetch' timed out after {timeout_ms} ms",
            operation="fetch",
            context={"url": url, "timeout_ms": timeout_ms},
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


def check_signed_in(url: str, *, operation: str, status_code: int | None = None) -> None:
    """Raise if Fidelity sent a page or a call to its login page.

    Raises:
        SessionExpiredError: If `url` is a login page.
    """
    if not session.is_login_url(url):
        return
    context: dict[str, Any] = {"reason": "redirected_to_login", "url": url}
    if status_code is not None:
        context["status_code"] = status_code
    raise SessionExpiredError(
        "Session is not valid: redirected to login", operation=operation, context=context
    )


@contextmanager
def reports_expired_session(browser: AsyncBrowserManager, *, operation: str) -> Generator[None]:
    """Report a step that fails on Fidelity's login page as an expired session.

    Any other failure passes through unchanged, as does one after which the page's
    address can't be read. An order's block must end before the Place Order click: "log
    in again" would invite a second order for one that may have been placed.

    Args:
        browser: Browser the steps run on.
        operation: Name of the calling operation, for the error.

    Raises:
        SessionExpiredError: If a step fails with the browser on a login page; the
            failure is its __cause__.
    """
    try:
        yield
    except SessionExpiredError:
        raise
    except Exception as failure:
        try:
            url = browser.url
        except Exception:
            url = ""
        try:
            check_signed_in(url, operation=operation)
        except SessionExpiredError as expired:
            raise expired from failure
        raise


def check_ok(
    response: FetchResponse, *, error_class: type[FidelityAPIError], operation: str
) -> None:
    """Raise if the response is a redirect to login or an HTTP error.

    Args:
        response: The response to check.
        error_class: Exception raised for an HTTP error.
        operation: Name of the calling operation, for the error.

    Raises:
        SessionExpiredError: If Fidelity sent the call to its login page.
        FidelityAPIError: An `error_class` if the status is not 2xx.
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
        SessionExpiredError: If Fidelity sent the call to its login page.
        FidelityAPIError: An `error_class` if the status is not 2xx, or the
            body is not JSON.
    """
    check_ok(response, error_class=error_class, operation=operation)
    try:
        return json.loads(response.text, parse_float=Decimal, parse_constant=Decimal)
    except ValueError:
        pass
    # Raised outside the except block: a JSONDecodeError keeps the whole body in its
    # .doc, and even `raise ... from None` leaves it on __context__.
    raise error_class(
        "Fidelity's response is not JSON",
        operation=operation,
        context={
            "status_code": response.status,
            "url": response.url,
            "content_type": response.content_type,
        },
    )
