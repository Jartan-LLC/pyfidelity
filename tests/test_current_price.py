"""Unit tests for get_current_price, which asks Fidelity's quote service from the page.

These tests run offline - the page's fetch() is mocked, no credentials.
"""

import json
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._pages import accounts as accounts_page
from pyfidelity._pages import session, ticket
from pyfidelity._settings import ClientSettings
from pyfidelity.async_client import FidelityAsyncClient
from pyfidelity.exceptions import (
    PageChangedError,
    SessionExpiredError,
    SessionStateError,
    TradingError,
    TradingPageChangedError,
    ValidationError,
)

pytestmark = [pytest.mark.unit, pytest.mark.trading, pytest.mark.asyncio]

CSRF = "quote-token"
CONTAINER = f"<script>window.cfg = {{ CSURF_TOKEN: '{CSRF}', OTHER: 'x' }};</script>"
LOGIN_URL = "https://digital.fidelity.com/prgw/digital/login/full-page"


def quote(
    symbol: str = "NOK",
    last_price: object = "8.07",
    error_code: str = "0",
    error_text: str = "",
) -> dict[str, Any]:
    """A quote response shaped as Fidelity's."""
    return {
        "SYMBOL": symbol,
        "STATUS": {"ERROR_CODE": error_code, "ERROR_TEXT": error_text},
        "QUOTE_DATA": {"LAST_PRICE": last_price, "BID_PRICE": "8.06"},
    }


def trading_page(
    quote_text: str,
    *,
    container: str = CONTAINER,
    status: int = 200,
    container_status: int = 200,
    response_url: str | None = None,
) -> tuple[AsyncTradingModule, Mock]:
    """A trading module whose page, on Fidelity's summary, answers the container and
    quote requests."""
    browser = Mock(url=session.SUMMARY_URL, settings=ClientSettings())

    def goto(url: str) -> None:
        browser.url = url

    browser.goto = AsyncMock(side_effect=goto)
    browser.requests = []

    async def evaluate(script: str, arg: dict[str, Any]) -> dict[str, Any]:
        browser.requests.append(arg)
        if arg["url"] == ticket.TRADE_CONTAINER_URL:
            answer, answer_status = container, container_status
        else:
            answer, answer_status = quote_text, status
        return {
            "timedOut": False,
            "status": answer_status,
            "contentType": "application/json",
            "url": response_url or arg["url"],
            "text": answer,
        }

    browser.page.evaluate = AsyncMock(side_effect=evaluate)
    return AsyncTradingModule(browser), browser


async def test_the_last_price_is_read_exactly():
    """LAST_PRICE becomes a Decimal with the digits Fidelity sent."""
    module, _ = trading_page(json.dumps(quote()))

    assert await module.get_current_price("NOK") == Decimal("8.07")


@pytest.mark.parametrize(
    ("text", "price"),
    [
        ("1,234.5678", "1234.5678"),
        ("$0.0012", "0.0012"),
        ("7.5", "7.50"),
        ("7", "7.00"),
        ("1,234.5", "1234.50"),
    ],
)
async def test_a_formatted_last_price_is_read(text: str, price: str):
    """Commas and a dollar sign are dropped, as the trade ticket's price text had them, and
    the price has at least two decimal places, never rounded."""
    module, _ = trading_page(json.dumps(quote(last_price=text)))

    assert str(await module.get_current_price("NOK")) == price


async def test_the_quote_request_is_the_trade_tickets_own():
    """A GET for the container's token, then a POST of the normalised symbol with it."""
    module, browser = trading_page(json.dumps(quote()))

    await module.get_current_price(" nok ")

    container, quote_request = browser.requests
    assert container["url"] == ticket.TRADE_CONTAINER_URL
    assert container["method"] == "GET"
    assert container["body"] is None
    assert quote_request["url"] == ticket.TRADE_QUOTE_URL
    assert quote_request["method"] == "POST"
    assert quote_request["headers"]["x-csrf-token"] == CSRF
    assert json.loads(quote_request["body"]) == {"symbols": "NOK"}


async def test_no_navigation_on_fidelitys_origin():
    """A page already on Fidelity's origin makes the requests where it is."""
    module, browser = trading_page(json.dumps(quote()))
    browser.url = accounts_page.TRANSFER_URL

    await module.get_current_price("NOK")

    browser.goto.assert_not_awaited()


@pytest.mark.parametrize("page_url", ["about:blank", "https://digital.fidelity.com.example.test/"])
async def test_a_page_off_fidelitys_origin_opens_the_summary_first(page_url: str):
    """fetch() calls Fidelity only from a page on Fidelity's origin."""
    module, browser = trading_page(json.dumps(quote()))
    browser.url = page_url

    await module.get_current_price("NOK")

    browser.goto.assert_awaited_once_with(session.SUMMARY_URL)


async def test_an_error_code_raises_trading_error():
    """Fidelity's error code and text are in the error."""
    module, _ = trading_page(
        json.dumps(quote(symbol="ZZZZZ", last_price="", error_code="1", error_text="not found"))
    )

    with pytest.raises(TradingError, match="not found") as excinfo:
        await module.get_current_price("ZZZZZ")

    assert not isinstance(excinfo.value, PageChangedError)
    assert excinfo.value.context["symbol"] == "ZZZZZ"
    assert excinfo.value.context["error_code"] == "1"
    assert excinfo.value.context["error_text"] == "not found"


@pytest.mark.parametrize(
    "response", [{}, {"STATUS": None}, {"STATUS": {}}, {"STATUS": {"ERROR_CODE": None}}, []]
)
async def test_a_response_without_an_error_code_raises_as_a_shape_change(response: object):
    """A response with no ERROR_CODE is not reported as Fidelity refusing the symbol."""
    module, _ = trading_page(json.dumps(response))

    with pytest.raises(TradingPageChangedError, match=r"no STATUS\.ERROR_CODE") as excinfo:
        await module.get_current_price("NOK")

    assert "no quote" not in str(excinfo.value)
    assert excinfo.value.context == {"symbol": "NOK"}


async def test_a_numeric_error_code_is_not_success():
    """Only the string "0" means a quote. Whether Fidelity sends a string, not a number,
    is not yet checked against a live quote."""
    module, _ = trading_page(json.dumps({"STATUS": {"ERROR_CODE": 0}}))

    with pytest.raises(TradingError) as excinfo:
        await module.get_current_price("NOK")

    assert excinfo.value.context["error_code"] == 0


async def test_a_quote_for_another_symbol_raises():
    """A quote whose SYMBOL is not the one asked for is not returned."""
    module, _ = trading_page(json.dumps(quote(symbol="NOKIA")))

    with pytest.raises(TradingError) as excinfo:
        await module.get_current_price("NOK")

    assert not isinstance(excinfo.value, PageChangedError)
    assert excinfo.value.context["quoted_symbol"] == "NOKIA"


def quote_with(**fields: object) -> dict[str, Any]:
    return quote() | fields


def quote_without(field: str) -> dict[str, Any]:
    response = quote()
    del response[field]
    return response


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (quote_without("SYMBOL"), "no SYMBOL"),
        (quote_with(SYMBOL=None), "no SYMBOL"),
        (quote_without("QUOTE_DATA"), "no QUOTE_DATA"),
        (quote_with(QUOTE_DATA=None), "no QUOTE_DATA"),
        (quote_with(QUOTE_DATA=["8.07"]), "no QUOTE_DATA"),
        (quote_with(QUOTE_DATA={"BID_PRICE": "8.06"}), "no LAST_PRICE"),
        (quote_with(QUOTE_DATA={}), "no LAST_PRICE"),
    ],
    ids=[
        "no-symbol",
        "null-symbol",
        "no-data",
        "null-data",
        "data-not-an-object",
        "no-last-price",
        "empty-data",
    ],
)
async def test_a_quote_without_an_expected_field_raises_as_a_page_change(
    response: dict[str, Any], message: str
):
    module, _ = trading_page(json.dumps(response))

    with pytest.raises(TradingPageChangedError, match=message):
        await module.get_current_price("NOK")


@pytest.mark.parametrize("last_price", [None, "", "--", "N/A", "NaN", "Infinity", 8.07, ["8.07"]])
async def test_a_quote_without_a_finite_last_price_raises(last_price: object):
    """A LAST_PRICE that is there but isn't a price raises instead of guessing. Fidelity
    may have no price for the symbol, so it isn't reported as a page change."""
    module, _ = trading_page(json.dumps(quote(last_price=last_price)))

    with pytest.raises(TradingError) as excinfo:
        await module.get_current_price("NOK")

    assert not isinstance(excinfo.value, PageChangedError)
    assert excinfo.value.context["symbol"] == "NOK"
    assert "last_price" in excinfo.value.context


@pytest.mark.parametrize("last_price", ["0.00", "0", "-0", "$0.00", "-1.50", "-0.01"])
async def test_a_last_price_of_zero_or_below_raises(last_price: str):
    """No trade happens at a price of 0 or below, so such a quote has no usable price."""
    module, _ = trading_page(json.dumps(quote(last_price=last_price)))

    with pytest.raises(TradingError, match="no usable last price") as excinfo:
        await module.get_current_price("NOK")

    assert not isinstance(excinfo.value, PageChangedError)
    assert excinfo.value.context == {"symbol": "NOK", "last_price": last_price}


async def test_the_smallest_positive_last_price_is_read():
    module, _ = trading_page(json.dumps(quote(last_price="0.01")))

    assert await module.get_current_price("NOK") == Decimal("0.01")


async def test_a_double_quoted_container_token_is_read():
    """The token is a JavaScript string literal, in either kind of quotes."""
    module, browser = trading_page(json.dumps(quote()), container=f'{{CSURF_TOKEN: "{CSRF}"}}')

    await module.get_current_price("NOK")

    assert browser.requests[1]["headers"]["x-csrf-token"] == CSRF


async def test_a_container_without_a_token_raises_before_quoting():
    """Without the container's CSURF_TOKEN no quote is requested."""
    module, browser = trading_page(json.dumps(quote()), container="<html></html>")

    with pytest.raises(TradingPageChangedError) as excinfo:
        await module.get_current_price("NOK")

    assert excinfo.value.context["csrf_token_missing"] is True
    assert len(browser.requests) == 1


@pytest.mark.parametrize(
    ("status", "container_status", "url"),
    [(500, 200, ticket.TRADE_QUOTE_URL), (200, 403, ticket.TRADE_CONTAINER_URL)],
)
async def test_an_http_error_raises_trading_error(status: int, container_status: int, url: str):
    """An HTTP error on either request raises TradingError with its status."""
    module, _ = trading_page(json.dumps(quote()), status=status, container_status=container_status)

    with pytest.raises(TradingError) as excinfo:
        await module.get_current_price("NOK")

    assert not isinstance(excinfo.value, PageChangedError)
    assert excinfo.value.context["status_code"] in (status, container_status)
    assert excinfo.value.context["status_code"] != 200
    assert excinfo.value.context["url"] == url


async def test_a_quote_that_is_not_json_raises_trading_error():
    """A quote body that is not JSON raises TradingError."""
    module, _ = trading_page("<html>Sorry</html>")

    with pytest.raises(TradingError) as excinfo:
        await module.get_current_price("NOK")

    assert not isinstance(excinfo.value, PageChangedError)
    assert excinfo.value.context["status_code"] == 200


async def test_a_redirect_to_login_raises_session_expired():
    """A request Fidelity sends to its login page means the session is signed out."""
    module, browser = trading_page(json.dumps(quote()), response_url=LOGIN_URL)

    with pytest.raises(SessionExpiredError):
        await module.get_current_price("NOK")

    assert len(browser.requests) == 1


@pytest.mark.parametrize("login_url", [LOGIN_URL, "https://login.fidelity.example.test/signin"])
async def test_a_summary_page_opened_on_login_raises_before_any_request(login_url: str):
    """A summary page that ends on a login page, on Fidelity's host or another,
    raises SessionExpiredError and requests neither token nor quote."""
    module, browser = trading_page(json.dumps(quote()))
    browser.url = "about:blank"

    def goto(url: str) -> None:
        browser.url = login_url

    browser.goto.side_effect = goto

    with pytest.raises(SessionExpiredError):
        await module.get_current_price("NOK")

    assert browser.requests == []


@pytest.mark.parametrize("symbol", ["", "NO K", "TOOLONGSYMBOL"])
async def test_an_invalid_symbol_raises_before_any_request(symbol: str):
    """The symbol is validated before the page is touched."""
    module, browser = trading_page(json.dumps(quote()))

    with pytest.raises(ValidationError):
        await module.get_current_price(symbol)

    browser.page.evaluate.assert_not_awaited()


async def test_the_client_quotes_without_an_account():
    """The client lists no account and selects none: it passes only the symbol on."""
    client = FidelityAsyncClient()
    client._auth = Mock(is_authenticated=True)
    client._accounts = Mock(get_account_numbers=AsyncMock())
    client._trading = Mock(get_current_price=AsyncMock(return_value=Decimal("1.23")))

    assert await client.get_current_price("AAPL") == Decimal("1.23")

    client._trading.get_current_price.assert_awaited_once_with("AAPL")
    client._accounts.get_account_numbers.assert_not_awaited()


async def test_the_client_requires_authentication():
    """Without a session the client raises before quoting."""
    client = FidelityAsyncClient()
    client._auth = Mock(is_authenticated=False)
    client._trading = Mock(get_current_price=AsyncMock())

    with pytest.raises(SessionStateError):
        await client.get_current_price("AAPL")

    client._trading.get_current_price.assert_not_awaited()
