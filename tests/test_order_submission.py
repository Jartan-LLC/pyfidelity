"""Unit tests for a live order from the Place Order click on: what a failure or a
cancellation tells the caller, and the confirmation number that is read (#140).

The tests of what fails when run on a mocked browser and walk the calls a successful order
makes, so a step added to the path is covered without being named here. Those of what a
page shows run Camoufox on synthetic pages with made-up numbers, without the network, and
skip when it isn't fetched (`python -m camoufox fetch`).
"""

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from playwright.async_api import Page

from pyfidelity import (
    BrowserError,
    BrowserTimeoutError,
    Order,
    OrderAction,
    OrderMayBePlacedError,
    OrderOutcome,
    OrderResult,
    OrderType,
    SessionExpiredError,
    ValidationError,
)
from pyfidelity._core._ticket_entry import EnteredOrder
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._settings import ClientSettings
from tests.mocked_ticket import preview_html, preview_rows, row_html
from tests.test_session_expiry import (
    ACCOUNT,
    CONFIRMATION_WAIT,
    LOGIN_URL,
    NUMBER_LOOK,
    PLACE_ORDER_CLICK,
    FakeBrowser,
    Step,
    causes,
    limit_buy,
)
from tests.test_ticket_entry import (
    no_page_load_pause,
    order,
    started_browser,
    stops,
    ticket_tab,
)

pytestmark = [pytest.mark.unit, pytest.mark.trading, pytest.mark.asyncio(loop_scope="module")]

EACH_OLD = pytest.mark.parametrize("old_ticket", [False, True], ids=["new-ticket", "old-ticket"])

LIVE = limit_buy(dry=False)
ENTERED = EnteredOrder(
    account_number=ACCOUNT,
    symbol="AAPL",
    action=OrderAction.BUY,
    quantity=Decimal(1),
    order_type=OrderType.LIMIT,
    limit_price=Decimal(100),
    time_in_force="Day",
)


# --- Failures and cancellations, on a mocked browser ---


async def place(browser: Any, asked: Order = LIVE) -> OrderResult:
    return await AsyncTradingModule(browser).place_order(asked)


async def steps_of_a_live_order(*, old_ticket: bool) -> tuple[list[Step], int]:
    """The calls of a live order that succeeds, and the number of its click, from 1."""
    browser = FakeBrowser(old_ticket=old_ticket)
    await place(browser)
    assert browser.steps[-2:] == [CONFIRMATION_WAIT, NUMBER_LOOK]
    return browser.steps, browser.steps.index(PLACE_ORDER_CLICK) + 1


def warnings_in(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno == logging.WARNING]


def assert_warned_once(caplog: pytest.LogCaptureFixture) -> None:
    (warning,) = warnings_in(caplog)
    assert "may have been placed" in warning.getMessage()
    assert warning.__dict__["context"] == {"order": LIVE.to_safe_dict()}


def look_that(browser: FakeBrowser, answer: Callable[..., Awaitable[object]]) -> None:
    """Make the look for the confirmation number end as `answer` does."""
    browser.page.locator = Mock(return_value=Mock(evaluate_all=AsyncMock(side_effect=answer)))


@EACH_OLD
@pytest.mark.parametrize(
    "url_after_failure",
    [None, LOGIN_URL, BrowserError("No browser is open. Log in or load a session first.")],
    ids=["elsewhere", "login", "unreadable"],
)
@pytest.mark.parametrize(
    "failure",
    [
        BrowserTimeoutError("timed out"),
        BrowserError("the browser closed"),
        SessionExpiredError("redirected to login"),
        RuntimeError("not pyfidelity's"),
    ],
    ids=lambda failure: type(failure).__name__,
)
async def test_any_failure_from_the_click_on_says_the_order_may_be_placed(
    old_ticket: bool, url_after_failure: str | Exception | None, failure: Exception
):
    steps, click = await steps_of_a_live_order(old_ticket=old_ticket)

    for number in range(click, len(steps)):
        browser = FakeBrowser(
            failing_step=number,
            failure=failure,
            url_after_failure=url_after_failure,
            old_ticket=old_ticket,
        )

        with stops(OrderMayBePlacedError, "may have been placed.*automatically") as excinfo:
            await place(browser)

        error = excinfo.value
        assert error.__cause__ is failure, steps[number - 1]
        assert error.order_details == LIVE.to_safe_dict()
        assert error.confirmation_number is None
        assert browser.steps.count(PLACE_ORDER_CLICK) == 1


@EACH_OLD
async def test_no_timeout_before_the_click_says_the_order_may_be_placed(old_ticket: bool):
    _, click = await steps_of_a_live_order(old_ticket=old_ticket)

    for number in range(1, click):
        browser = FakeBrowser(failing_step=number, old_ticket=old_ticket)

        with pytest.raises(Exception) as excinfo:  # noqa: PT011 -- each step has its own error
            await place(browser)

        assert not [e for e in causes(excinfo.value) if isinstance(e, OrderMayBePlacedError)]
        assert PLACE_ORDER_CLICK not in browser.steps


@EACH_OLD
async def test_a_cancellation_is_raised_unchanged_and_logged_from_the_click_on(
    caplog: pytest.LogCaptureFixture, old_ticket: bool
):
    steps, click = await steps_of_a_live_order(old_ticket=old_ticket)

    for number, step in enumerate(steps, 1):
        caplog.clear()
        cancelled = asyncio.CancelledError()
        browser = FakeBrowser(failing_step=number, failure=cancelled, old_ticket=old_ticket)

        with caplog.at_level(logging.DEBUG), pytest.raises(asyncio.CancelledError) as excinfo:
            await place(browser)

        assert excinfo.value is cancelled, step
        if number < click:
            assert warnings_in(caplog) == [], step
        else:
            assert_warned_once(caplog)


async def test_a_cancellation_in_the_look_after_a_failure_is_raised_and_logged(
    caplog: pytest.LogCaptureFixture,
):
    _, click = await steps_of_a_live_order(old_ticket=False)
    cancelled = asyncio.CancelledError()
    browser = FakeBrowser(failing_step=click)

    async def cancel(_script: str) -> object:
        raise cancelled

    look_that(browser, cancel)

    with pytest.raises(asyncio.CancelledError) as excinfo:
        await place(browser)

    assert excinfo.value is cancelled
    assert_warned_once(caplog)


async def test_the_callers_own_timeout_stays_a_timeout_and_is_logged(
    caplog: pytest.LogCaptureFixture,
):
    browser = FakeBrowser()
    wait = browser.wait_for_selector

    async def place_within_a_limit() -> None:
        async with asyncio.timeout(None) as limit:

            async def never_confirmed(selector: str, **options: object) -> None:
                await wait(selector, **options)
                if ("wait_for_selector", selector) == CONFIRMATION_WAIT:
                    limit.reschedule(asyncio.get_running_loop().time())
                    await asyncio.Event().wait()

            browser.wait_for_selector = never_confirmed
            await place(browser)

    with pytest.raises(TimeoutError):
        await place_within_a_limit()

    assert_warned_once(caplog)


@pytest.mark.parametrize("dry", [True, 0, None, "false"], ids=repr)
async def test_an_order_that_is_not_live_is_refused_at_the_click_too(dry: Any):
    browser: Any = FakeBrowser()
    asked = limit_buy()
    asked.dry = dry

    with stops(ValidationError):
        await AsyncTradingModule(browser)._execute_order(asked, ENTERED)

    assert browser.steps == []


@EACH_OLD
async def test_only_a_live_order_is_placed_and_only_once(old_ticket: bool):
    dry, live = FakeBrowser(old_ticket=old_ticket), FakeBrowser(old_ticket=old_ticket)
    confirmed: list[datetime] = []
    wait = live.wait_for_selector

    async def wait_for_selector(selector: str, **options: object) -> None:
        await wait(selector, **options)
        confirmed.append(datetime.now(UTC))

    live.wait_for_selector = wait_for_selector

    previewed, placed = await place(dry, limit_buy()), await place(live)

    assert previewed.outcome is OrderOutcome.PREVIEWED
    assert previewed.placed_at is None
    assert dry.steps.count(PLACE_ORDER_CLICK) == 0
    assert placed.outcome is OrderOutcome.PLACED
    assert placed.placed_at is not None
    assert placed.placed_at.tzinfo is UTC
    assert confirmed[-1] <= placed.placed_at <= datetime.now(UTC)
    assert live.steps.count(PLACE_ORDER_CLICK) == 1


async def raises(_script: str) -> object:
    raise RuntimeError("the page closed")


async def returns_nothing(_script: str) -> object:
    return None


async def never_answers(_script: str) -> object:
    return await asyncio.Event().wait()


@pytest.mark.parametrize("answer", [raises, returns_nothing, never_answers])
@pytest.mark.parametrize("confirmed", [True, False], ids=["confirmed", "failed"])
async def test_a_look_for_the_number_that_fails_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    answer: Callable[..., Awaitable[object]],
    confirmed: bool,
):
    monkeypatch.setattr("pyfidelity._core.trading.DEFAULT_ELEMENT_TIMEOUT_MS", 50)
    steps, _ = await steps_of_a_live_order(old_ticket=False)
    failure = BrowserTimeoutError("timed out")
    confirmation_wait = steps.index(CONFIRMATION_WAIT) + 1
    browser = FakeBrowser(failing_step=None if confirmed else confirmation_wait, failure=failure)
    browser.settings = ClientSettings(element_timeout_ms=50)
    look_that(browser, answer)

    # Far beyond the look's own limit, so that a look without one ends the test.
    with caplog.at_level(logging.DEBUG):
        async with asyncio.timeout(10):
            if confirmed:
                result = await place(browser)
                assert result.outcome is OrderOutcome.PLACED
                assert result.confirmation_number is None
            else:
                with stops(OrderMayBePlacedError) as excinfo:
                    await place(browser)
                assert excinfo.value.__cause__ is failure
                assert excinfo.value.order_details == LIVE.to_safe_dict()
                assert excinfo.value.confirmation_number is None

    above_debug = [r.levelname for r in caplog.records if r.levelno > logging.DEBUG]
    # The one is place_order()'s own record of the error it raises.
    assert above_debug == ([] if confirmed else ["ERROR"])
    assert "the page closed" not in caplog.text


# --- What the page shows, in Camoufox ---

PLACE_ORDER = '<button id="first">Place order</button>'
RECEIVED = "<p>Order received</p>"


@pytest_asyncio.fixture(loop_scope="module", scope="module")
async def manager() -> AsyncGenerator[AsyncBrowserManager]:
    async with started_browser() as browser:
        yield browser


@dataclass
class PreviewedPage:
    """A page past its preview check, on which a live order can be submitted."""

    page: Page
    trading: AsyncTradingModule

    async def submit(self) -> OrderResult:
        return await self.trading._execute_order(LIVE, ENTERED)

    async def clicked(self) -> str:
        """The ids of the Place order buttons that were clicked, in order."""
        return await self.page.evaluate("document.body.dataset.clicked ?? ''")


@asynccontextmanager
async def previewed_page(
    manager: AsyncBrowserManager,
    monkeypatch: pytest.MonkeyPatch,
    after: str,
    *,
    buttons: str = PLACE_ORDER,
    confirmation_timeout_ms: int = 10000,
) -> AsyncGenerator[PreviewedPage]:
    """Open a page of its own context, without the pause after a page load.

    Args:
        manager: The browser the tests share.
        monkeypatch: Shortens the waits.
        after: The HTML that a click on a Place order button puts in the page's place.
        buttons: The page before the click.
        confirmation_timeout_ms: How long the confirmation is waited for. Only a test that
            waits it out shortens it further.
    """
    assert manager.browser is not None
    html = f"""
<main>{buttons}</main><template>{after}</template>
<script>
  document.querySelector('main').onclick = event => {{
    if (event.target.textContent !== 'Place order') return;
    document.body.dataset.clicked = (document.body.dataset.clicked ?? '') + event.target.id;
    event.currentTarget.replaceChildren(document.querySelector('template').content);
  }};
</script>"""
    monkeypatch.setattr(
        "pyfidelity._core.trading._CONFIRMATION_TIMEOUT_MS", confirmation_timeout_ms
    )
    shared_page = manager.page
    context = await manager.browser.new_context()
    try:
        page = await context.new_page()
        await page.set_content(html)
        manager.page = page
        with no_page_load_pause(monkeypatch):
            yield PreviewedPage(page, AsyncTradingModule(manager))
    finally:
        manager.page = shared_page
        await context.close()


@pytest.mark.parametrize("kind", ["dropdown", "segmented"])
async def test_a_live_order_returns_the_number_the_page_shows(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch, kind: str
):
    asked = order(dry=False)
    async with ticket_tab(
        manager,
        ticket=kind,
        preview=[[0, preview_html(preview_rows(asked))]],
        confirmation=RECEIVED + row_html("Confirmation number", "W123-ABC45"),
    ) as tab:
        with no_page_load_pause(monkeypatch):
            result = await tab.trading.place_order(asked)

        assert result.outcome is OrderOutcome.PLACED
        assert result.confirmation_number == "W123-ABC45"
        assert await tab.count("placed") == 1


@pytest.mark.parametrize(
    ("shown", "number"),
    [
        pytest.param(row_html("Confirmation number", "W1"), "W1", id="number"),
        pytest.param(row_html("Confirmation #:", "24A-7"), "24A-7", id="sign"),
        pytest.param(row_html("Confirmation", "  123 "), "123", id="bare-label"),
        pytest.param("<div><b>Confirmation number</b> W1</div>", "W1", id="text-beside"),
        pytest.param(
            "<div><div><div><b>Confirmation number</b></div></div><p><i><b>W1</b></i></p></div>",
            "W1",
            id="wrapped",
        ),
        pytest.param(
            row_html("Confirmation number", "W1") + row_html("Confirmation #", "W1"),
            "W1",
            id="twice-alike",
        ),
        pytest.param(
            row_html("Symbol", "NOK") + row_html("Confirmation number", "W1"),
            "W1",
            id="beside-other-fields",
        ),
        pytest.param("", None, id="nothing"),
        pytest.param(row_html("Order number", "W1"), None, id="other-label"),
        pytest.param(row_html("Confirmation number", "W1 W2"), None, id="two-words"),
        pytest.param(row_html("Confirmation number", "pending"), None, id="no-digit"),
        pytest.param(row_html("Confirmation number", "W1#"), None, id="other-character"),
        pytest.param(
            f"<div>{row_html('Confirmation number', 'pending')}<p>W2</p></div>",
            None,
            id="no-digit-beside-a-neighbour",
        ),
        pytest.param(
            row_html("Confirmation number", "W1") + row_html("Confirmation #", "W2"),
            None,
            id="two-values",
        ),
        pytest.param(
            f"<h2>Confirmation</h2>{row_html('Confirmation number', 'W1')}",
            None,
            id="two-labels-one-unreadable",
        ),
        pytest.param(
            '<div><div><b>Confirmation number</b><b style="display: none">W1</b></div>'
            "<p>W2</p></div>",
            None,
            id="hidden-beside-a-neighbour",
        ),
        pytest.param(
            f'<div style="visibility: hidden">{row_html("Confirmation number", "W1")}</div>',
            None,
            id="hidden-row",
        ),
        pytest.param(
            "<div><p>Confirmation number: W1</p><p>W2</p></div>", None, id="label-and-value-in-one"
        ),
        pytest.param(
            "<b>Confirmation number</b><b>W1</b><b>Symbol</b><b>NOK</b>", None, id="flat-list"
        ),
        pytest.param(row_html("Confirmation", ACCOUNT), None, id="account"),
        pytest.param(row_html("Confirmation", "z12-345678"), None, id="account-with-dashes"),
    ],
)
async def test_only_a_number_beside_its_label_is_the_confirmation_number(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch, shown: str, number: str | None
):
    async with previewed_page(manager, monkeypatch, RECEIVED + shown) as previewed:
        result = await previewed.submit()

    assert result.outcome is OrderOutcome.PLACED
    assert result.confirmation_number == number


async def test_a_number_shown_without_the_confirmation_is_in_the_error(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch
):
    after = row_html("Confirmation number", "W1")
    async with previewed_page(
        manager, monkeypatch, after, confirmation_timeout_ms=300
    ) as previewed:
        with stops(OrderMayBePlacedError) as excinfo:
            await previewed.submit()

    assert excinfo.value.confirmation_number == "W1"
    assert "W1" not in str(excinfo.value)


@pytest.mark.parametrize(
    ("buttons", "clicked"),
    [
        ('<button id="hidden" style="display: none">Place order</button>' + PLACE_ORDER, "first"),
        (PLACE_ORDER + '<button id="second">Place order</button>', "first"),
    ],
    ids=["hidden-first", "two-visible"],
)
async def test_the_first_visible_button_is_clicked_once(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch, buttons: str, clicked: str
):
    async with previewed_page(manager, monkeypatch, RECEIVED, buttons=buttons) as previewed:
        result = await previewed.submit()

        assert result.outcome is OrderOutcome.PLACED
        assert await previewed.clicked() == clicked


async def test_a_hidden_confirmation_first_does_not_hide_the_visible_one(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch
):
    after = f'<div style="display: none">{RECEIVED}</div>{RECEIVED}'
    async with previewed_page(manager, monkeypatch, after) as previewed:
        result = await previewed.submit()

    assert result.outcome is OrderOutcome.PLACED


async def test_an_error_dialog_instead_of_the_confirmation_is_no_refusal(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch
):
    dialog = (
        '<div data-testid="preview-error-modal"><div role="dialog">'
        '<div class="pvd-inline-alert__content">Your order was not placed</div></div></div>'
    )
    async with previewed_page(
        manager, monkeypatch, dialog, confirmation_timeout_ms=300
    ) as previewed:
        with stops(OrderMayBePlacedError) as excinfo:
            await previewed.submit()

        assert await previewed.clicked() == "first"

    assert isinstance(excinfo.value.__cause__, BrowserTimeoutError)
    assert "not placed" not in str(excinfo.value)
