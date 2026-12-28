"""Unit tests for a session Fidelity ends before or during a positions or order call.

The browser is a fake that numbers every call made on it, so a test can sign the session
out at any one of them. The tests of a failed step walk the calls a successful run
makes, so a step added to either path is covered without being named here.

These tests run offline - no browser, no credentials. Account numbers and amounts are
made up.
"""

import asyncio
import tempfile
from collections.abc import Awaitable, Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity._core.accounts import AsyncAccountModule
from pyfidelity._core.auth import AsyncAuthModule
from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._pages import accounts as accounts_page
from pyfidelity._pages import preview, session, ticket
from pyfidelity._settings import ClientSettings
from pyfidelity.async_client import FidelityAsyncClient
from pyfidelity.exceptions import (
    AccountError,
    BrowserError,
    BrowserTimeoutError,
    FidelityAPIError,
    OrderMayBePlacedError,
    SessionExpiredError,
    SessionStateError,
    TicketMismatchError,
    TradingError,
)
from pyfidelity.models.order import Order, OrderAction, OrderType
from tests.mocked_ticket import MockedTicket

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]

ACCOUNT = "Z12345678"
LOGIN_URL = "https://digital.fidelity.com/prgw/digital/login/full-page"
POSITIONS_CSV = (
    "Account Number,Account Name,Symbol,Description,Quantity,Last Price,"
    "Last Price Change,Current Value,Today's Gain/Loss Dollar,"
    "Today's Gain/Loss Percent,Total Gain/Loss Dollar,Total Gain/Loss Percent,"
    "Percent Of Account,Cost Basis Total,Average Cost Basis,Type\n"
    f"{ACCOUNT},Individual,FCASH**,HELD IN MONEY MARKET,,,,$62.90,,,,,1.00%,,,Cash\n"
)
ELIGIBILITY_JSON = (
    '{"brokerageAcctDetails": [{"acctNum": "Z12345678", "acctName": "Individual",'
    ' "balanceDetail": {"totalAcctVal": 100.00, "totalAcctCashToWithdraw": 10.00}}]}'
)

SAVE_DOWNLOAD = ("save_as",)
PRICE_BOX_CLICK = ("click", ticket.OLD_LIMIT_PRICE_LABEL)
DAY_CLICK = ("click", ticket.nth_match(ticket.TIME_IN_FORCE_OPTIONS, 1))
PREVIEW_WAIT = ("wait_for_selector", preview.PLACE_ORDER_OR_ERROR)
PREVIEW_READ = ("evaluate_all", preview.PREVIEW)
FEE_LOOK = ("is_visible", preview.FOREIGN_SETTLEMENT_FEE)
PLACE_ORDER_CLICK = ("click", preview.VISIBLE_PLACE_ORDER_BUTTON)
CONFIRMATION_WAIT = ("wait_for_selector", preview.SUCCESS_MESSAGE)
NUMBER_LOOK = ("evaluate_all", preview.CONFIRMATION_PAGE)

type Step = tuple[str, ...]


class FakeBrowser:
    """A signed-in browser on which a positions download or an order succeeds.

    `steps` records each call. On the login page, and after a step failed, a call that needs
    an element raises and is_visible() finds nothing, as in a real browser.

    Args:
        login_from_navigation: The first page load or reload, counted from 1, that lands on
            the login page. Every later one does too.
        failing_step: The call, counted from 1, that raises `failure`.
        failure: What that call raises.
        url_after_failure: The page's address from then on; an exception is raised on reading it.
        old_ticket: Whether Fidelity serves the ticket with dropdowns.
        account_listed: Whether the ticket lists the account before it is reloaded.
    """

    def __init__(  # noqa: PLR0913 -- one keyword per way a test varies the browser
        self,
        *,
        login_from_navigation: int | None = None,
        failing_step: int | None = None,
        failure: BaseException | None = None,
        url_after_failure: str | Exception | None = None,
        old_ticket: bool = False,
        account_listed: bool = False,
    ) -> None:
        self.settings = ClientSettings()
        self.page = Mock(evaluate=self.evaluate, locator=self._element)
        self.steps: list[Step] = []
        self._address: str | Exception = session.SUMMARY_URL
        self._navigations = 0
        self._login_from_navigation = login_from_navigation
        self._failing_step = failing_step
        self._failure = failure or BrowserTimeoutError("the element isn't on the page")
        self._url_after_failure = url_after_failure
        self._failed = False
        self._ticket = MockedTicket(ACCOUNT, old=old_ticket, listed=account_listed)

    @property
    def url(self) -> str:
        if isinstance(self._address, Exception):
            raise self._address
        return self._address

    def _record(self, *step: str) -> None:
        self.steps.append(step)
        if len(self.steps) == self._failing_step:
            self._failed = True
            if self._url_after_failure is not None:
                self._address = self._url_after_failure
            raise self._failure

    def _on_element(self, *step: str) -> None:
        self._record(*step)
        if self._failed or self._address == LOGIN_URL:
            raise self._failure

    def _navigate(self, url: str, *step: str) -> None:
        self._record(*step)
        self._navigations += 1
        first = self._login_from_navigation
        self._address = LOGIN_URL if first and self._navigations >= first else url

    async def start(self, *_: object, **__: object) -> None:
        self._record("start")

    async def close(self) -> None:
        self._record("close")

    async def goto(self, url: str) -> None:
        self._navigate(url, "goto", url)

    async def reload_page(self) -> None:
        self._ticket.reload()
        self._navigate(self.url, "reload_page")

    async def wait_for_loading(self, **_: object) -> None:
        self._record("wait_for_loading")

    async def wait_for_selector(self, selector: str, **_: object) -> None:
        self._on_element("wait_for_selector", selector)

    async def click(self, selector: str, *, force: bool = False, **_: object) -> None:
        self._on_element("click", selector, *(["forced"] if force else []))
        self._ticket.click(selector)

    async def fill(self, selector: str, value: str) -> None:
        self._on_element("fill", selector, value)
        self._ticket.fill(selector, value)

    async def type_text(self, selector: str, text: str, *, click_selector: str) -> None:
        await self.click(click_selector)
        self._on_element("type_text", selector, text)
        self._ticket.fill(selector, text)

    async def get_text(self, selector: str) -> str:
        self._on_element("get_text", selector)
        return self._ticket.last_price

    async def is_visible(self, selector: str) -> bool:
        self._record("is_visible", selector)
        if self._failed or self._address == LOGIN_URL:
            return False
        return self._ticket.is_visible(selector)

    async def press_key(self, key: str) -> None:
        self._on_element("press_key", key)

    async def locator(self, selector: str) -> Mock:
        self._record("locator", selector)
        return self._element(selector)

    def _element(self, selector: str) -> Mock:
        found = self._ticket.locator(selector)

        def recorded(name: str) -> Callable[..., Awaitable[object]]:
            async def call(*args: object, **kwargs: object) -> object:
                self._on_element(name, selector)
                return await getattr(found, name)(*args, **kwargs)

            return call

        element = Mock()
        for name in (
            "all_inner_texts",
            "is_checked",
            "blur",
            "input_value",
            "get_attribute",
            "evaluate_all",
        ):
            setattr(element, name, recorded(name))
        return element

    async def expect_download(self, start_download: Callable[[], Awaitable[object]]) -> Mock:
        self._on_element("expect_download")
        await start_download()

        async def save_as(path: Path) -> None:
            self._record(*SAVE_DOWNLOAD)
            await asyncio.to_thread(path.write_text, POSITIONS_CSV, encoding="utf-8")

        download = Mock(url="blob:positions", save_as=save_as, delete=AsyncMock())
        download.suggested_filename = "positions.csv"
        return download

    async def evaluate(self, script: str, arg: dict[str, Any]) -> dict[str, Any]:
        """Answer the page's own calls for the transfer page and its accounts."""
        url = arg["url"]
        self._record("fetch", url)
        html = '<html><head><meta name="csrf-token" content="token"></head></html>'
        return {
            "timedOut": False,
            "status": 200,
            "contentType": "",
            "url": url,
            "text": html if url == accounts_page.TRANSFER_URL else ELIGIBILITY_JSON,
        }


type Operation = Callable[[FakeBrowser], Awaitable[object]]


async def get_positions(browser: Any) -> object:
    return await AsyncAccountModule(browser).get_positions()


async def get_accounts(browser: Any) -> object:
    return await AsyncAccountModule(browser).get_accounts()


def limit_buy(*, dry: bool = True) -> Order:
    return Order(
        account_number=ACCOUNT,
        symbol="AAPL",
        quantity=Decimal(1),
        action=OrderAction.BUY,
        order_type=OrderType.LIMIT,
        limit_price=Decimal(100),
        dry=dry,
    )


async def place_order(browser: Any) -> object:
    return await AsyncTradingModule(browser).place_order(limit_buy())


@pytest.fixture(autouse=True)
def downloads_in_tmp_path(  # pyright: ignore[reportUnusedFunction] -- pytest runs it
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))


async def steps_of(operation: Operation, **browser_options: Any) -> list[Step]:
    """The calls a successful run of `operation` makes on the browser."""
    browser = FakeBrowser(**browser_options)
    await operation(browser)
    return browser.steps


def causes(error: BaseException) -> Iterator[BaseException]:
    """`error` and every exception it was raised from or while handling."""
    pending: list[BaseException | None] = [error]
    seen: list[BaseException] = []
    while pending:
        current = pending.pop()
        if current is None or any(current is one for one in seen):
            continue
        seen.append(current)
        yield current
        pending += [current.__cause__, current.__context__]


def steps_after_navigation(browser: FakeBrowser, number: int) -> list[Step]:
    """The calls made after the page load or reload of that number, counted from 1."""
    navigations = [
        index for index, step in enumerate(browser.steps) if step[0] in ("goto", "reload_page")
    ]
    return browser.steps[navigations[number - 1] + 1 :]


@pytest.mark.accounts
@pytest.mark.parametrize("navigation", [1, 2], ids=["summary", "positions"])
@pytest.mark.parametrize("operation", [get_positions, get_accounts])
async def test_positions_landing_on_login_touch_no_element(operation: Operation, navigation: int):
    browser = FakeBrowser(login_from_navigation=navigation)

    with pytest.raises(SessionExpiredError, match="sent the browser to its login page") as excinfo:
        await operation(browser)

    assert excinfo.value.__cause__ is None

    assert steps_after_navigation(browser, navigation) == [("wait_for_loading",)]


@pytest.mark.accounts
async def test_a_session_ending_after_the_balances_were_read_still_raises():
    browser = FakeBrowser(login_from_navigation=1)

    with pytest.raises(SessionExpiredError):
        await get_accounts(browser)

    assert browser.steps[:3] == [
        ("fetch", accounts_page.TRANSFER_URL),
        ("fetch", accounts_page.TRANSFER_ELIGIBILITY_FROM_URL),
        ("goto", session.SUMMARY_URL),
    ]


@pytest.mark.trading
@pytest.mark.parametrize("navigation", [1, 2, 3], ids=["summary", "ticket", "reload"])
async def test_an_order_landing_on_login_touches_no_element(navigation: int):
    browser = FakeBrowser(login_from_navigation=navigation)

    with pytest.raises(SessionExpiredError, match="sent the browser to its login page") as excinfo:
        await place_order(browser)

    assert excinfo.value.__cause__ is None

    assert steps_after_navigation(browser, navigation) == []
    assert not [step for step in browser.steps if step[0] == "fill"]


@pytest.mark.accounts
async def test_a_positions_step_failing_on_login_reports_the_expired_session():
    steps = await steps_of(get_positions)
    assert steps[-1] == SAVE_DOWNLOAD

    for number, step in enumerate(steps, 1):
        failure = BrowserTimeoutError("timed out")
        browser = FakeBrowser(failing_step=number, failure=failure, url_after_failure=LOGIN_URL)

        with pytest.raises(SessionExpiredError) as excinfo:
            await get_positions(browser)

        assert excinfo.value.__cause__ is failure, step
        if step == ("click", accounts_page.AVAILABLE_ACTIONS_BUTTON):
            assert browser.steps[-1] == (*step, "forced")


@pytest.mark.trading
@pytest.mark.parametrize("dry", [True, False], ids=["dry", "live"])
@pytest.mark.parametrize("old_ticket", [False, True], ids=["new", "old"])
async def test_an_order_step_failing_on_login_reports_the_expired_session(
    old_ticket: bool, dry: bool
):
    # A dry order's calls are the ones up to the end of the preview check.
    steps = await steps_of(place_order, old_ticket=old_ticket)
    assert PLACE_ORDER_CLICK not in steps
    assert {DAY_CLICK, PREVIEW_WAIT, PREVIEW_READ} <= set(steps)
    # Before the fields are read, and again after.
    assert FEE_LOOK in steps[: steps.index(PREVIEW_READ)]
    assert FEE_LOOK in steps[steps.index(PREVIEW_READ) :]

    for number, step in enumerate(steps, 1):
        failure = BrowserTimeoutError("timed out")
        browser: Any = FakeBrowser(
            failing_step=number,
            failure=failure,
            url_after_failure=LOGIN_URL,
            old_ticket=old_ticket,
        )

        with pytest.raises(SessionExpiredError) as excinfo:
            await AsyncTradingModule(browser).place_order(limit_buy(dry=dry))

        cause = excinfo.value.__cause__
        if step == PREVIEW_WAIT:
            assert isinstance(cause, TicketMismatchError)
            cause = cause.__cause__
        assert cause is failure, step
        assert PLACE_ORDER_CLICK not in browser.steps


@pytest.mark.parametrize(
    ("operation", "step", "options"),
    [
        pytest.param(get_positions, SAVE_DOWNLOAD, {}, marks=pytest.mark.accounts),
        pytest.param(place_order, PRICE_BOX_CLICK, {"old_ticket": True}, marks=pytest.mark.trading),
    ],
)
async def test_a_playwright_failure_on_login_reports_the_expired_session(
    operation: Operation, step: Step, options: dict[str, Any]
):
    number = (await steps_of(operation, **options)).index(step) + 1
    failure = RuntimeError("the page closed")
    browser = FakeBrowser(
        failing_step=number, failure=failure, url_after_failure=LOGIN_URL, **options
    )

    with pytest.raises(SessionExpiredError) as excinfo:
        await operation(browser)

    assert excinfo.value.__cause__ is failure


@pytest.mark.trading
async def test_a_failure_from_the_place_order_click_on_is_never_an_expired_session():
    """Logging in again would invite a second order for one that may have been placed."""

    async def place_live(browser: Any) -> object:
        return await AsyncTradingModule(browser).place_order(limit_buy(dry=False))

    steps = await steps_of(place_live)
    clicked = steps.index(PLACE_ORDER_CLICK)
    assert steps[clicked:] == [
        PLACE_ORDER_CLICK,
        ("wait_for_loading",),
        CONFIRMATION_WAIT,
        NUMBER_LOOK,
    ]

    # The look for the number is left out: it can't fail an order Fidelity received.
    for number in range(clicked + 1, len(steps)):
        failure = BrowserTimeoutError("timed out")
        browser = FakeBrowser(failing_step=number, failure=failure, url_after_failure=LOGIN_URL)

        with pytest.raises(OrderMayBePlacedError) as excinfo:
            await place_live(browser)

        assert excinfo.value.__cause__ is failure
        assert not [e for e in causes(excinfo.value) if isinstance(e, SessionExpiredError)]


@pytest.mark.parametrize(
    "url_after_failure",
    [None, BrowserError("No browser is open. Log in or load a session first.")],
    ids=["elsewhere", "unreadable"],
)
@pytest.mark.parametrize(
    ("operation", "options"),
    [
        pytest.param(get_positions, {}, id="positions", marks=pytest.mark.accounts),
        pytest.param(place_order, {}, id="new-ticket", marks=pytest.mark.trading),
        pytest.param(place_order, {"old_ticket": True}, id="old-ticket", marks=pytest.mark.trading),
    ],
)
async def test_a_step_failing_on_any_other_page_raises_its_own_error(
    operation: Operation, options: dict[str, Any], url_after_failure: Exception | None
):
    for number, step in enumerate(await steps_of(operation, **options), 1):
        failure = BrowserTimeoutError("timed out")
        browser = FakeBrowser(
            failing_step=number, failure=failure, url_after_failure=url_after_failure, **options
        )

        with pytest.raises(FidelityAPIError) as excinfo:
            await operation(browser)

        if step == PREVIEW_WAIT:
            assert type(excinfo.value) is TicketMismatchError
            assert excinfo.value.__cause__ is failure
        else:
            assert excinfo.value is failure, step


@pytest.mark.parametrize(
    "url_after_failure",
    [None, BrowserError("No browser is open. Log in or load a session first.")],
    ids=["elsewhere", "unreadable"],
)
@pytest.mark.parametrize(
    ("operation", "step", "options", "area_error"),
    [
        pytest.param(get_positions, SAVE_DOWNLOAD, {}, AccountError, marks=pytest.mark.accounts),
        pytest.param(
            place_order,
            PRICE_BOX_CLICK,
            {"old_ticket": True},
            TradingError,
            marks=pytest.mark.trading,
        ),
    ],
)
async def test_a_playwright_failure_on_any_other_page_raises_the_areas_error(
    operation: Operation,
    step: Step,
    options: dict[str, Any],
    area_error: type[FidelityAPIError],
    url_after_failure: Exception | None,
):
    number = (await steps_of(operation, **options)).index(step) + 1
    failure = RuntimeError("the page closed")
    browser = FakeBrowser(
        failing_step=number, failure=failure, url_after_failure=url_after_failure, **options
    )

    with pytest.raises(FidelityAPIError) as excinfo:
        await operation(browser)

    assert type(excinfo.value) is area_error
    assert excinfo.value.__cause__ is failure


@pytest.mark.parametrize("operation", [get_positions, place_order])
async def test_a_cancellation_on_login_stays_a_cancellation(operation: Operation):
    cancelled = asyncio.CancelledError()
    last_step = len(await steps_of(operation))
    browser = FakeBrowser(failing_step=last_step, failure=cancelled, url_after_failure=LOGIN_URL)

    with pytest.raises(asyncio.CancelledError) as excinfo:
        await operation(browser)

    assert excinfo.value is cancelled


async def place_order_through(client: FidelityAsyncClient) -> object:
    return await client.place_order(limit_buy())


@pytest.mark.parametrize(
    ("call", "expected_steps"),
    [
        pytest.param(
            FidelityAsyncClient.get_positions,
            [("goto", session.SUMMARY_URL), ("wait_for_loading",)],
            id="get_positions",
        ),
        pytest.param(
            FidelityAsyncClient.get_accounts,
            [
                ("fetch", accounts_page.TRANSFER_URL),
                ("fetch", accounts_page.TRANSFER_ELIGIBILITY_FROM_URL),
                ("goto", session.SUMMARY_URL),
                ("wait_for_loading",),
            ],
            id="get_accounts",
        ),
        pytest.param(
            place_order_through,
            [("goto", session.SUMMARY_URL)],
            id="place_order",
        ),
    ],
)
async def test_the_client_raises_and_forgets_the_login(
    call: Callable[[FidelityAsyncClient], Awaitable[object]], expected_steps: list[Step]
):
    """No login, retry or browser close; the client counts as logged out, and its next call
    raises SessionStateError without using the browser."""
    browser: Any = FakeBrowser(login_from_navigation=1)
    client = FidelityAsyncClient()
    client._browser = browser
    client._auth = AsyncAuthModule(browser)
    client._auth._logged_in = True
    client._auth._username = "user"
    client._accounts = AsyncAccountModule(browser)
    client._trading = AsyncTradingModule(browser)

    with pytest.raises(SessionExpiredError):
        await call(client)

    assert browser.steps == expected_steps
    assert not client.is_authenticated
    assert client.username is None

    with pytest.raises(SessionStateError, match="not authenticated"):
        await call(client)
    assert browser.steps == expected_steps


async def quote_through(client: FidelityAsyncClient) -> object:
    return await client.get_current_price("NOK")


DATA_CALLS = [
    pytest.param("_accounts", "get_accounts", FidelityAsyncClient.get_accounts, id="get_accounts"),
    pytest.param(
        "_accounts",
        "get_simple_accounts",
        FidelityAsyncClient.get_simple_accounts,
        id="get_simple_accounts",
    ),
    pytest.param(
        "_accounts",
        "get_account_numbers",
        FidelityAsyncClient.get_account_numbers,
        id="get_account_numbers",
    ),
    pytest.param(
        "_accounts", "get_positions", FidelityAsyncClient.get_positions, id="get_positions"
    ),
    pytest.param("_trading", "get_current_price", quote_through, id="get_current_price"),
    pytest.param("_trading", "place_order", place_order_through, id="place_order"),
]


def client_whose(module: str, method: str, raises: Exception) -> FidelityAsyncClient:
    client = FidelityAsyncClient()
    client._auth = AsyncAuthModule(Mock())
    client._auth._logged_in = True
    client._auth._username = "user"
    setattr(client, module, Mock(**{method: AsyncMock(side_effect=raises)}))
    return client


@pytest.mark.parametrize(("module", "method", "call"), DATA_CALLS)
async def test_every_data_call_forgets_a_login_fidelity_has_ended(
    module: str, method: str, call: Callable[[FidelityAsyncClient], Awaitable[object]]
):
    client = client_whose(module, method, SessionExpiredError("ended"))

    with pytest.raises(SessionExpiredError):
        await call(client)

    assert not client.is_authenticated
    assert client.username is None


@pytest.mark.parametrize(
    "error", [BrowserError("failed"), TradingError("failed"), AccountError("failed")], ids=repr
)
@pytest.mark.parametrize(("module", "method", "call"), DATA_CALLS)
async def test_a_data_call_failing_in_another_way_keeps_the_login(
    module: str,
    method: str,
    call: Callable[[FidelityAsyncClient], Awaitable[object]],
    error: FidelityAPIError,
):
    """A browser, trading or account failure doesn't show that the session ended."""
    client = client_whose(module, method, error)

    with pytest.raises(type(error)):
        await call(client)

    assert client.is_authenticated
    assert client.username == "user"
