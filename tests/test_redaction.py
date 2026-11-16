"""Unit tests for keeping sensitive values out of exception text and log records.

Apps keep pyfidelity's WARNING and ERROR records, and a record carries an exception's
text in its message and traceback and its context in `extra`. So a record names an
account by its last four characters, a URL without its query and a session file by
its base name. The raised exception's `context` keeps the full values for the caller.
"""

import logging
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from pyfidelity.async_client import FidelityAsyncClient
from pyfidelity.config import config
from pyfidelity.core.auth import AsyncAuthModule
from pyfidelity.core.browser import AsyncBrowserManager
from pyfidelity.core.trading import AsyncTradingModule
from pyfidelity.exceptions import (
    AuthenticationError,
    BrowserError,
    NetworkError,
    TradingError,
    TwoFactorRequiredError,
    ValidationError,
    url_without_query,
)
from pyfidelity.models.order import Order, OrderAction, OrderType
from pyfidelity.utils.exception_handlers import (
    _loggable,
    account_operation,
    auth_operation,
    browser_operation,
    trading_operation,
    wrap_exceptions,
)
from pyfidelity.utils.validators import validate_account_number

pytestmark = pytest.mark.unit

ACCOUNT = "Z12345678"
URL = "https://digital.fidelity.com/ftgw/digital/portfolio"
URL_WITH_QUERY = f"{URL}?account={ACCOUNT}&token=abc"


@pytest.mark.parametrize("error_class", [BrowserError, NetworkError])
def test_error_text_shows_the_url_without_its_query(error_class: type[BrowserError | NetworkError]):
    error = error_class("Page failed", context={"url": URL_WITH_QUERY})

    assert f"(URL: {URL})" in str(error)
    assert "?" not in str(error)
    assert error.context["url"] == URL_WITH_QUERY


def test_unparsable_url_still_loses_its_query():
    # urlsplit() raises on this netloc; the error text must not raise in its place.
    unparsable = "http://[abc/p?account=Z12345678#top"

    assert url_without_query(unparsable) == "http://[abc/p"
    assert "?" not in str(BrowserError("Page failed", context={"url": unparsable}))


@pytest.mark.trading
@pytest.mark.asyncio
async def test_preview_error_text_masks_the_account():
    restricted = config.SELECTORS["account_restricted_error"]

    def shows(selector: str) -> bool:
        return selector == restricted

    browser = Mock(is_visible=AsyncMock(side_effect=shows))
    order = Order(
        account_number=ACCOUNT,
        symbol="NOK",
        quantity=Decimal(1),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
    )

    with pytest.raises(TradingError) as excinfo:
        await AsyncTradingModule(browser)._validate_order_preview(order)

    assert ACCOUNT not in str(excinfo.value)
    assert "***5678" in str(excinfo.value)
    assert excinfo.value.context["account_number"] == ACCOUNT


@pytest.mark.trading
@pytest.mark.asyncio
@pytest.mark.parametrize("showing", [True, False], ids=["showing", "after-reload"])
async def test_failed_account_option_click_leaves_the_account_out(
    caplog: pytest.LogCaptureFixture, showing: bool
):
    browser = AsyncBrowserManager()
    # Playwright's own text names the locator, account filter included; it reaches
    # only the record's traceback.
    timeout = PlaywrightTimeoutError(f"Locator.click: Timeout, filter(has_text='{ACCOUNT}')")

    with (
        patch.object(browser, "page") as page,
        patch.object(browser, "reload_page", AsyncMock()) as reload_page,
    ):
        page.click = AsyncMock()
        option = page.locator.return_value.filter.return_value.first
        option.is_visible = AsyncMock(return_value=showing)
        option.wait_for = AsyncMock()
        option.click = AsyncMock(side_effect=timeout)
        page.url = URL
        with caplog.at_level(logging.ERROR), pytest.raises(BrowserError) as excinfo:
            await AsyncTradingModule(browser)._select_account(ACCOUNT)

    assert reload_page.await_count == (0 if showing else 1)

    assert ACCOUNT not in str(excinfo.value)
    (record,) = pyfidelity_records(caplog)
    fields = {k: v for k, v in record.__dict__.items() if k not in ("exc_info", "exc_text")}
    assert ACCOUNT not in str(fields)


@pytest.mark.auth
@pytest.mark.asyncio
async def test_unknown_2fa_screen_text_shows_the_url_without_its_query():
    browser = Mock(url=URL_WITH_QUERY)
    browser.wait_for_selector = AsyncMock()
    browser.is_visible = AsyncMock(return_value=False)

    with pytest.raises(TwoFactorRequiredError) as excinfo:
        await AsyncAuthModule(browser)._handle_2fa(save_device=False)

    assert URL in str(excinfo.value)
    assert "?" not in str(excinfo.value)
    assert excinfo.value.context["url"] == URL_WITH_QUERY


def test_rejected_account_number_is_masked():
    with pytest.raises(ValidationError) as excinfo:
        validate_account_number(f"{ACCOUNT}!")

    assert ACCOUNT not in str(excinfo.value)
    assert "***678!" in str(excinfo.value)


class Trader:
    @trading_operation("place_order")
    async def fails_with(self, error: Exception, account_number: str) -> None:
        raise error


class Authenticator:
    @auth_operation("place_order")
    async def fails_with(self, error: Exception, account_number: str) -> None:
        raise error


class AccountReader:
    @account_operation("place_order")
    async def fails_with(self, error: Exception, account_number: str) -> None:
        raise error


class BrowserDriver:
    @browser_operation("place_order")
    async def fails_with(self, error: Exception, account_number: str) -> None:
        raise error


class WrappedTrader:
    @wrap_exceptions(TradingError, "place_order")
    async def fails_with(self, error: Exception, account_number: str) -> None:
        raise error


def pyfidelity_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name.startswith("pyfidelity")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "owner", [Trader, Authenticator, AccountReader, BrowserDriver, WrappedTrader]
)
async def test_logged_pyfidelity_error_names_its_class_not_its_text(
    owner: type[Trader | Authenticator | AccountReader | BrowserDriver | WrappedTrader],
    caplog: pytest.LogCaptureFixture,
):
    error = TradingError(
        f"Order preview validation failed: account {ACCOUNT} is restricted",
        context={"account_number": ACCOUNT, "url": URL_WITH_QUERY},
    )

    with caplog.at_level(logging.ERROR), pytest.raises(TradingError):
        await owner().fails_with(error, ACCOUNT)

    # wrap_exceptions logs under the wrapped function's module, here this one, which
    # pyfidelity_records() would drop.
    (record,) = caplog.records
    assert record.getMessage() == "Exception in place_order: TradingError"
    assert record.__dict__["context"] == {"account_number": "***5678", "url": URL}
    assert error.context == {"account_number": ACCOUNT, "url": URL_WITH_QUERY}


@wrap_exceptions(TradingError, "place_order")
async def fail_for(account_number: str) -> None:
    raise ValueError("boom")


@pytest.mark.trading
@pytest.mark.asyncio
async def test_logged_external_error_context_is_cleaned(caplog: pytest.LogCaptureFixture):
    with caplog.at_level(logging.ERROR), pytest.raises(TradingError) as excinfo:
        await fail_for(ACCOUNT)

    # wrap_exceptions logs under the wrapped function's module, here this one.
    (record,) = caplog.records
    assert record.__dict__["context"] == {"account_number": "***5678"}
    assert excinfo.value.context["account_number"] == ACCOUNT


def test_loggable_cleans_nested_and_suffixed_keys():
    context = {
        "Account_Number": ACCOUNT,
        "redirect_url": URL_WITH_QUERY,
        "Redirect_URL": URL_WITH_QUERY,
        "curl": "a?b",
        "account_type": "Individual",
        "attempts": 2,
        "order": {"source_account_number": ACCOUNT, "url": URL_WITH_QUERY},
    }

    assert _loggable(context) == {
        "Account_Number": "***5678",
        "redirect_url": URL,
        "Redirect_URL": URL,
        "curl": "a?b",
        "account_type": "Individual",
        "attempts": 2,
        "order": {"source_account_number": "***5678", "url": URL},
    }


@pytest.mark.asyncio
async def test_logged_browser_error_context_shows_the_url_without_its_query(
    caplog: pytest.LogCaptureFixture,
):
    browser = AsyncBrowserManager()

    with patch.object(browser, "page") as page:
        page.goto = AsyncMock(side_effect=PlaywrightTimeoutError("Timeout"))
        page.url = URL_WITH_QUERY
        with caplog.at_level(logging.ERROR), pytest.raises(BrowserError) as excinfo:
            await browser.goto(URL)

    (record,) = pyfidelity_records(caplog)
    assert record.__dict__["url"] == URL
    assert excinfo.value.context["url"] == URL_WITH_QUERY


def test_unreadable_session_warning_names_the_file_and_error_class(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    session_file = tmp_path / "private-dir" / "fidelity_session.json"
    session_file.parent.mkdir()
    session_file.write_text("{not json")
    client = FidelityAsyncClient(session_file_path=session_file)

    with caplog.at_level(logging.WARNING):
        assert client._saved_device() == (None, None)

    (record,) = pyfidelity_records(caplog)
    assert (
        record.getMessage()
        == "Ignoring unreadable session file fidelity_session.json: JSONDecodeError"
    )


@pytest.mark.asyncio
async def test_failed_save_on_close_warning_names_the_error_class(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    session_file = tmp_path / "private-dir" / "fidelity_session.json"
    client = FidelityAsyncClient(session_file_path=session_file)
    client.auth = Mock(is_authenticated=True)
    client.browser = Mock(context=object(), close=AsyncMock())
    client._session_file_in_use = True
    denied = PermissionError(13, "Permission denied", str(session_file))

    with (
        patch.object(client, "save_session", AsyncMock(side_effect=denied)),
        caplog.at_level(logging.WARNING),
    ):
        await client.close()

    (record,) = pyfidelity_records(caplog)
    assert record.getMessage() == "Could not save session on close: PermissionError"


@pytest.mark.asyncio
async def test_missing_session_file_error_names_only_the_file(tmp_path: Path):
    client = FidelityAsyncClient(
        session_file_path=tmp_path / "private-dir" / "fidelity_session.json"
    )

    with pytest.raises(AuthenticationError) as excinfo:
        await client.load_session()

    assert "fidelity_session.json" in str(excinfo.value)
    assert "private-dir" not in str(excinfo.value)
