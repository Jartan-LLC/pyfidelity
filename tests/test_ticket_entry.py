"""Unit tests for filling the trade ticket: which options are chosen, what is typed, what
is read back, and what stops an order before its preview (#138, #139, #143, #217, #220).

They run Camoufox on tests/ticket_page.html, a synthetic ticket with made-up accounts. A
route answers every request, so the page has the ticket's real address and nothing reaches
the network. They skip when Camoufox isn't fetched (`python -m camoufox fetch`).
"""

import asyncio
import json
import time
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import pytest_asyncio
from playwright.async_api import Page, Route

from pyfidelity import (
    BrowserError,
    BrowserTimeoutError,
    Order,
    OrderAction,
    OrderOutcome,
    OrderType,
    SymbolNotFoundError,
    TicketMismatchError,
    TradingError,
    TradingPageChangedError,
    ValidationError,
)
from pyfidelity._core._ticket_entry import (
    _SHORT_WAIT_MS,
    EnteredOrder,
    QuoteError,
    _TicketPage,
    enter_order,
    plain_text,
)
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._pages import ticket
from pyfidelity._settings import DEFAULT_ELEMENT_TIMEOUT_MS, ClientSettings
from tests import skip_if_camoufox_not_fetched
from tests.mocked_ticket import preview_html, preview_rows

pytestmark = [pytest.mark.unit, pytest.mark.trading, pytest.mark.asyncio(loop_scope="module")]

PAGE = Path(__file__).with_name("ticket_page.html").read_text(encoding="utf-8")

LETTERED = "Individual (Z12345678)"
UNLETTERED = "Joint (12345678)"

# What tests/ticket_page.html shows unless a test says otherwise. Where one option's text
# contains another's, the longer one is listed first.
TICKET: dict[str, Any] = {
    "ticket": "dropdown",
    "accounts": [LETTERED, UNLETTERED],
    "accountsAfterReload": None,
    "accountShown": None,  # instead of the one clicked
    "suggested": ["NOKX", "NOK"],
    "symbolShown": None,  # instead of the one entered
    "quotes": {"NOK": "$9.99"},
    "oldPrice": None,  # a quote panel that shows before the symbol is typed
    "quoteStays": False,  # the panel isn't replaced
    "noAnswer": False,  # neither a quote nor "Symbol Not Found"
    "actions": ["Sell Short", "Buy to Cover", "Buy", "Sell"],
    "orderTypes": ["Stop Limit", "Market", "Limit"],
    "timeInForce": "Day",  # shown before one is chosen
    # None: no such control. The captured list ends with a help text.
    "timesInForce": ["Day or longer", "Good til Canceled", "Day", "What Day means"],
    "shown": {},  # action, ordertype or timeinforce: the choice shown instead of the one clicked
    "quantityDecimals": 3,
    "priceDecimals": 2,
    "priceDecimalsKept": 8,  # typed ones past it are dropped
    "namesDecimals": True,
    "onQuantity": "",  # JavaScript run when the quantity, as `field`, loses focus
    "onPrice": "",
    "preview": [],  # [milliseconds after the Preview click, HTML that then appears]
    "confirmation": "<p>Order received</p>",  # what a click on Place order brings
    "onLate": "",  # run by a click on #late
}

NO_SYMBOL = {"STATUS": {"ERROR_CODE": "17", "ERROR_TEXT": "made-up text"}}


def quote_of(symbol: str, last_price: str = "9.99") -> dict[str, Any]:
    return {
        "STATUS": {"ERROR_CODE": "0"},
        "SYMBOL": symbol,
        "QUOTE_DATA": {"LAST_PRICE": last_price},
    }


EACH_TICKET = pytest.mark.parametrize("kind", ["dropdown", "segmented"])

# In the order they are set.
FIELDS_JS = """() => {
    const text = selector => document.querySelector(selector)?.textContent.trim() ?? "";
    const value = selector => document.querySelector(selector)?.value ?? "";
    const checked = name => {
        const segment = document.querySelector(`input[name="${name}"]:checked`);
        return segment ? document.querySelector(`label[for="${segment.id}"]`).textContent : "";
    };
    return {
        "account": text('[data-testid="selected-account"]'),
        "symbol": value("#eq-ticket-dest-symbol"),
        "action": text("#selected-dropdown-itemaction") || checked("action"),
        "quantity": value("#eqt-shared-quantity"),
        "order type": text("#selected-dropdown-itemordertype") || checked("type"),
        "price": value("#eqt-mts-limit-price") || value("#eqt-ordsel-limit-price-field"),
    };
}"""


@dataclass
class TicketTab:
    """The ticket in its own browser context, and what was asked of the quote service."""

    page: Page
    trading: AsyncTradingModule
    quotes_asked: list[str]

    async def fields(self) -> dict[str, str]:
        return await self.page.evaluate(FIELDS_JS)

    async def count(self, name: str) -> int:
        """How often the page saw a click or key: see count() in ticket_page.html."""
        return int(await self.page.evaluate("name => document.body.dataset[name] ?? 0", name))

    async def stopped_after(self, last_set: str) -> None:
        """Assert that no field after `last_set` was touched, nor the preview opened."""
        fields = await self.fields()
        later = list(fields)[list(fields).index(last_set) + 1 :]
        assert {field: fields[field] for field in later} == dict.fromkeys(later, "")
        assert await self.count("timesInForceChosen") == 0
        assert await self.count("previews") == 0


@asynccontextmanager
async def started_browser() -> AsyncGenerator[AsyncBrowserManager]:
    browser = AsyncBrowserManager(ClientSettings())
    try:
        await browser.start()
    except BrowserError as e:
        skip_if_camoufox_not_fetched(e)
        raise
    try:
        yield browser
    finally:
        await browser.close()


@pytest_asyncio.fixture(loop_scope="module", scope="module")
async def manager() -> AsyncGenerator[AsyncBrowserManager]:
    async with started_browser() as browser:
        yield browser


@asynccontextmanager
async def ticket_tab(
    manager: AsyncBrowserManager,
    *,
    element_timeout_ms: int = DEFAULT_ELEMENT_TIMEOUT_MS,
    short_wait_ms: int = 1500,
    quote_service: dict[str, Any] | int = 500,
    **config: Any,
) -> AsyncGenerator[TicketTab]:
    """Open the ticket in a context of its own.

    Args:
        manager: The browser the tests share.
        element_timeout_ms: The client's setting. Only a test that waits it out shortens
            it, as a loaded machine can take seconds over a click.
        short_wait_ms: What the entry waits for a suggestion or for a choice to show.
        quote_service: What Fidelity's quote service answers, or its HTTP error status.
        **config: What differs from TICKET.
    """
    assert manager.browser is not None
    assert config.keys() <= TICKET.keys()
    html = PAGE.replace("__CONFIG__", json.dumps(TICKET | config))
    asked: list[str] = []

    async def answer(route: Route) -> None:
        if route.request.url == ticket.TRADE_QUOTE_URL:
            asked.append(json.loads(route.request.post_data or "")["symbols"])
            if isinstance(quote_service, int):
                await route.fulfill(status=quote_service)
            else:
                await route.fulfill(json=quote_service)
        elif route.request.url == ticket.TRADE_CONTAINER_URL:
            await route.fulfill(body="CSURF_TOKEN: 'token'")
        else:
            await route.fulfill(content_type="text/html", body=html)

    shared_page, shared_settings = manager.page, manager.settings
    context = await manager.browser.new_context()
    try:
        await context.route("**/*", answer)
        page = await context.new_page()
        await page.goto(ticket.TRADE_URL)
        manager.page = page
        manager.settings = ClientSettings(element_timeout_ms=element_timeout_ms)
        with patch("pyfidelity._core._ticket_entry._SHORT_WAIT_MS", short_wait_ms):
            yield TicketTab(page, AsyncTradingModule(manager), asked)
    finally:
        manager.page, manager.settings = shared_page, shared_settings
        await context.close()


def order(**fields: Any) -> Order:
    """A limit order to sell 1.5 NOK at 10.55, unless `fields` says otherwise."""
    values: dict[str, Any] = {
        "account_number": "Z12345678",
        "symbol": "NOK",
        "quantity": Decimal("1.5"),
        "action": OrderAction.SELL,
        "order_type": OrderType.LIMIT,
        "limit_price": Decimal("10.55"),
    }
    return Order(**(values | fields))


def market_order(**fields: Any) -> Order:
    return order(order_type=OrderType.MARKET, limit_price=None, **fields)


async def enter(tab: TicketTab, asked: Order) -> EnteredOrder:
    """Fill the ticket, with the quote service as place_order() wires it."""
    return await enter_order(tab.trading.browser, asked, tab.trading._quote_error)


@contextmanager
def stops(
    error_class: type[Exception], match: str | None = None
) -> Generator[pytest.ExceptionInfo[Any]]:
    """Expect exactly this class: a caller tells the cases apart by it."""
    with pytest.raises(error_class, match=match) as excinfo:
        yield excinfo
    assert type(excinfo.value) is error_class


@contextmanager
def no_page_load_pause(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    """Leave out the 3 s pause that ends every page load."""
    sleep = asyncio.sleep

    async def shorter_sleep(seconds: float) -> None:
        await sleep(0 if seconds == 3 else seconds)

    with monkeypatch.context() as patched:
        patched.setattr(asyncio, "sleep", shorter_sleep)
        yield


# --- Account ---


@pytest.mark.parametrize(
    "accounts",
    [[LETTERED, UNLETTERED], [UNLETTERED, LETTERED]],
    ids=["lettered-first", "unlettered-first"],
)
@pytest.mark.parametrize(("number", "shown"), [("12345678", UNLETTERED), ("Z12345678", LETTERED)])
async def test_the_account_of_exactly_that_number_is_selected(
    manager: AsyncBrowserManager, accounts: list[str], number: str, shown: str
):
    async with ticket_tab(manager, accounts=accounts) as tab:
        entered = await enter(tab, order(account_number=number))

        assert entered.account_number == number
        assert (await tab.fields())["account"] == shown
        assert await tab.count("loads") == 1


async def test_a_number_in_a_nickname_is_no_account_number(manager: AsyncBrowserManager):
    accounts = ["Old (12345678) plan (X00000001)", "12345678 (X00000002)", UNLETTERED]
    async with ticket_tab(manager, accounts=accounts) as tab:
        await enter(tab, order(account_number="12345678"))

        assert (await tab.fields())["account"] == UNLETTERED


async def test_an_account_that_only_contains_the_number_stops_the_order(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch
):
    async with ticket_tab(manager, accounts=[LETTERED], element_timeout_ms=3000) as tab:
        with (
            no_page_load_pause(monkeypatch),
            stops(TicketMismatchError, r"^Account \*\*\*5678 is not in"),
        ):
            await enter(tab, order(account_number="12345678"))

        assert await tab.count("loads") == 2
        assert (await tab.fields())["account"] == ""
        await tab.stopped_after("account")


async def test_an_account_listed_only_after_a_reload_is_selected(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch
):
    async with ticket_tab(
        manager, accounts=[LETTERED], accountsAfterReload=[LETTERED, UNLETTERED]
    ) as tab:
        with no_page_load_pause(monkeypatch):
            await enter(tab, order(account_number="12345678"))

        assert await tab.count("loads") == 2
        assert (await tab.fields())["account"] == UNLETTERED


async def test_an_account_list_that_never_opens_is_a_timeout(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch
):
    async with ticket_tab(manager, accounts=[], element_timeout_ms=3000) as tab:
        with no_page_load_pause(monkeypatch), stops(BrowserTimeoutError, "never opened"):
            await enter(tab, order())

        await tab.stopped_after("account")


async def test_another_account_shown_after_the_click_stops_the_order(
    manager: AsyncBrowserManager,
):
    async with ticket_tab(manager, accountShown="Nickname (X00000001)") as tab:
        with stops(TicketMismatchError, "account that was set") as excinfo:
            await enter(tab, order())

        assert "Nickname" not in str(excinfo.value.__dict__)
        assert "00000001" not in str(excinfo.value.__dict__)
        await tab.stopped_after("account")


# --- Action and order type ---


@EACH_TICKET
@pytest.mark.parametrize(
    "asked",
    [order(action=OrderAction.SELL), market_order(action=OrderAction.BUY)],
    ids=["sell-limit", "buy-market"],
)
async def test_only_the_plain_action_and_order_type_are_chosen(
    manager: AsyncBrowserManager, kind: str, asked: Order
):
    async with ticket_tab(manager, ticket=kind) as tab:
        entered = await enter(tab, asked)

        assert entered == EnteredOrder(
            account_number="Z12345678",
            symbol="NOK",
            action=asked.action,
            quantity=Decimal("1.5"),
            order_type=asked.order_type,
            limit_price=asked.limit_price,
            time_in_force="Day",
        )
        assert await tab.fields() == {
            "account": LETTERED,
            "symbol": "NOK",
            "action": asked.action.value.title(),
            "quantity": "1.5",
            "order type": asked.order_type.value.title(),
            "price": "10.55" if asked.limit_price else "",
        }
        assert tab.quotes_asked == []
        assert await tab.count("previews") == 0


@pytest.mark.parametrize(
    ("options", "action", "last_set"),
    [
        ({"actions": ["Sell Short", "Buy"]}, OrderAction.SELL, "symbol"),
        ({"actions": ["Buy to Cover", "Sell"]}, OrderAction.BUY, "symbol"),
        ({"orderTypes": ["Stop Limit", "Market"]}, OrderAction.SELL, "quantity"),
    ],
    ids=["sell", "buy", "limit"],
)
async def test_a_list_without_the_plain_option_stops_the_order(
    manager: AsyncBrowserManager, options: dict[str, Any], action: OrderAction, last_set: str
):
    async with ticket_tab(manager, **options) as tab:
        with stops(TicketMismatchError, "doesn't offer"):
            await enter(tab, order(action=action))

        await tab.stopped_after(last_set)


@EACH_TICKET
@pytest.mark.parametrize(
    ("shown", "field"),
    [({"action": "Buy"}, "action"), ({"ordertype": "Market"}, "order type")],
    ids=["action", "order-type"],
)
async def test_another_choice_shown_after_the_click_stops_the_order(
    manager: AsyncBrowserManager, kind: str, shown: dict[str, str], field: str
):
    async with ticket_tab(manager, ticket=kind, shown=shown) as tab:
        with stops(TicketMismatchError, f"{field} that was set"):
            await enter(tab, order())

        await tab.stopped_after(field)


async def test_a_ticket_without_an_action_control_is_a_timeout(manager: AsyncBrowserManager):
    async with ticket_tab(manager, ticket="neither", element_timeout_ms=3000) as tab:
        with stops(BrowserTimeoutError, "action control never appeared"):
            await enter(tab, order())

        await tab.stopped_after("symbol")


# --- Quantity and price ---


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("10.5000", "10.5"),
        ("1E+2", "100"),
        ("100", "100"),
        ("1000", "1000"),
        ("1000.00", "1000"),
        ("0.05", "0.05"),
        (".5", "0.5"),
        ("150.256", "150.256"),
        ("5E-7", "0.0000005"),
        # More digits than the decimal context keeps.
        ("1." + "0" * 34 + "1", "1." + "0" * 34 + "1"),
    ],
)
async def test_a_number_is_typed_in_its_shortest_plain_form(value: str, text: str):
    assert plain_text(Decimal(value)) == text


@EACH_TICKET
@pytest.mark.parametrize(
    ("quantity", "price", "texts"),
    [("10.5000", "0.05", ("10.5", "0.05")), ("1E+2", "1000.00", ("100", "1000"))],
)
async def test_the_ticket_holds_the_text_typed(
    manager: AsyncBrowserManager, kind: str, quantity: str, price: str, texts: tuple[str, str]
):
    async with ticket_tab(manager, ticket=kind) as tab:
        entered = await enter(tab, order(quantity=Decimal(quantity), limit_price=Decimal(price)))

        fields = await tab.fields()
        assert (fields["quantity"], fields["price"]) == texts
        assert (entered.quantity, entered.limit_price) == (Decimal(quantity), Decimal(price))


@EACH_TICKET
@pytest.mark.parametrize(
    ("config", "limit"),
    [({}, ": it takes at most 2 decimal places"), ({"namesDecimals": False}, "")],
    ids=["named", "unnamed"],
)
async def test_a_price_the_ticket_marks_invalid_is_refused(
    manager: AsyncBrowserManager, kind: str, config: dict[str, Any], limit: str
):
    async with ticket_tab(manager, ticket=kind, **config) as tab:
        with stops(ValidationError, f"doesn't take this limit price{limit}$"):
            await enter(tab, order(limit_price=Decimal("10.555")))

        assert await tab.count("previews") == 0


@EACH_TICKET
@pytest.mark.parametrize(
    ("names_decimals", "decimals"), [(True, 2), (False, 8)], ids=["named", "unnamed"]
)
async def test_a_price_both_shortened_and_marked_invalid_is_refused_with_the_tickets_limit(
    manager: AsyncBrowserManager, kind: str, names_decimals: bool, decimals: int
):
    async with ticket_tab(manager, ticket=kind, namesDecimals=names_decimals) as tab:
        with stops(
            ValidationError,
            f"doesn't take this limit price: it takes at most {decimals} decimal places$",
        ) as refusal:
            await enter(tab, order(limit_price=Decimal("10.123456789")))

        assert refusal.value.context["max_decimals"] == decimals
        assert (await tab.fields())["price"] == "10.12345678"
        assert await tab.count("previews") == 0


@pytest.mark.parametrize(
    ("kind", "config", "asked", "decimals"),
    [
        ("dropdown", {}, "1.12004", 3),  # held as 1.120
        ("segmented", {}, "1.1239", 3),  # held as 1.123
        ("dropdown", {"onQuantity": "field.value = '1.13'"}, "1.126", 2),  # rounded up
        ("segmented", {"quantityDecimals": 0}, "1.5", 0),  # held as "1."
    ],
    ids=["cut-to-zeros", "cut", "rounded", "whole-shares"],
)
async def test_a_quantity_the_ticket_shortens_is_refused(
    manager: AsyncBrowserManager, kind: str, config: dict[str, Any], asked: str, decimals: int
):
    async with ticket_tab(manager, ticket=kind, **config) as tab:
        with stops(
            ValidationError, f"doesn't take this quantity: it takes at most {decimals} decimal"
        ):
            await enter(tab, order(quantity=Decimal(asked)))

        await tab.stopped_after("quantity")


@EACH_TICKET
async def test_a_dry_order_of_too_many_decimals_is_refused_before_the_preview(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch, kind: str
):
    asked = market_order(quantity=Decimal("1.1234"))
    preview = [[0, preview_html(preview_rows(asked))]]
    async with ticket_tab(manager, ticket=kind, preview=preview) as tab:
        with (
            no_page_load_pause(monkeypatch),
            stops(ValidationError, "takes at most 3 decimal places"),
        ):
            await tab.trading.place_order(asked)

        assert (await tab.fields())["quantity"] == "1.123"
        await tab.stopped_after("quantity")


@EACH_TICKET
async def test_a_number_replaces_what_the_field_held(manager: AsyncBrowserManager, kind: str):
    async with ticket_tab(manager, ticket=kind) as tab:
        await tab.page.fill(ticket.QUANTITY_INPUT, "20")

        entered = await enter(tab, order())

        assert entered.quantity == Decimal("1.5")
        assert (await tab.fields())["quantity"] == "1.5"


@EACH_TICKET
async def test_a_price_of_four_decimals_is_entered_where_the_ticket_takes_them(
    manager: AsyncBrowserManager, kind: str
):
    async with ticket_tab(manager, ticket=kind, quotes={"NOK": "$0.4600"}, priceDecimals=4) as tab:
        entered = await enter(tab, order(limit_price=Decimal("0.4567")))

        assert entered.limit_price == Decimal("0.4567")
        assert (await tab.fields())["price"] == "0.4567"


@pytest.mark.parametrize(
    "on_quantity",
    [
        "field.removeAttribute('aria-invalid')",
        "field.setAttribute('aria-invalid', 'grammar')",
        "field.value = ''",
        "field.value = 'some'",
        "field.value = 'NaN'",
        "field.value = '7'",  # a number, but no shortened 1.5
    ],
)
async def test_a_quantity_that_cannot_be_confirmed_stops_the_order(
    manager: AsyncBrowserManager, on_quantity: str
):
    async with ticket_tab(manager, onQuantity=on_quantity) as tab:
        with stops(TicketMismatchError, "quantity"):
            await enter(tab, order())

        await tab.stopped_after("quantity")


@EACH_TICKET
@pytest.mark.parametrize("on_price", ["field.removeAttribute('aria-invalid')", "field.value = ''"])
async def test_a_price_that_cannot_be_read_stops_the_order(
    manager: AsyncBrowserManager, kind: str, on_price: str
):
    async with ticket_tab(manager, ticket=kind, onPrice=on_price) as tab:
        with stops(TicketMismatchError, "limit price can't be read"):
            await enter(tab, order())


# --- Time in force ---

SHOWN_TIME_IN_FORCE = "#selected-dropdown-itemtimeinforce"


@EACH_TICKET
@pytest.mark.parametrize("before", ["Day", "Good til Canceled"])
async def test_day_is_always_chosen(manager: AsyncBrowserManager, kind: str, before: str):
    async with ticket_tab(manager, ticket=kind, timeInForce=before) as tab:
        entered = await enter(tab, order())

        assert entered.time_in_force == "Day"
        assert await tab.page.inner_text(SHOWN_TIME_IN_FORCE) == "Day"
        assert await tab.count("timesInForceChosen") == 1


@EACH_TICKET
@pytest.mark.parametrize(
    ("config", "match", "chosen"),
    [
        (
            {"timesInForce": ["Good til Canceled", "What Day means"]},
            "doesn't offer the time in force Day",
            0,
        ),
        ({"shown": {"timeinforce": "Good til Canceled"}}, "time in force that was set", 1),
    ],
    ids=["not-offered", "old-value-stays"],
)
async def test_a_ticket_that_does_not_take_day_stops_the_order(
    manager: AsyncBrowserManager, kind: str, config: dict[str, Any], match: str, chosen: int
):
    async with ticket_tab(manager, ticket=kind, timeInForce="Good til Canceled", **config) as tab:
        with stops(TicketMismatchError, match):
            await enter(tab, order())

        assert await tab.count("timesInForceChosen") == chosen


@EACH_TICKET
async def test_a_ticket_without_a_time_in_force_is_a_timeout(
    manager: AsyncBrowserManager, kind: str
):
    async with ticket_tab(manager, ticket=kind, timesInForce=None, element_timeout_ms=3000) as tab:
        with stops(BrowserTimeoutError):
            await enter(tab, order())

        # The last field before it was set.
        assert (await tab.fields())["price"] == "10.55"


# --- The final read ---

SET_BY_JS = {
    "dropdown": {
        "action": "$('#selected-dropdown-itemaction').textContent = 'Sell Short'",
        "order type": "$('#selected-dropdown-itemordertype').textContent = 'Stop Limit'",
    },
    "segmented": {
        "action": "$('#buy-segment').checked = true",
        "order type": "$('#market-yes-segment').checked = true",
    },
}


@EACH_TICKET
@pytest.mark.parametrize("field", ["account", "symbol", "action", "quantity", "order type"])
async def test_a_field_the_price_changed_stops_the_order(
    manager: AsyncBrowserManager, kind: str, field: str
):
    change = {
        "account": "$('[data-testid=\"selected-account\"]').textContent = 'IRA (X00000001)'",
        "symbol": "$('#symbolSearch').textContent = 'NOKX is selected. Press arrow down'",
        "quantity": "$('#eqt-shared-quantity').value = '7'",
        **SET_BY_JS[kind],
    }[field]
    # The snippet runs outside the page's script, which keeps $ to itself.
    on_price = f"const $ = s => document.querySelector(s); {change}"
    async with ticket_tab(manager, ticket=kind, onPrice=on_price) as tab:
        with stops(TicketMismatchError, field):
            await enter(tab, order())

        assert await tab.count("previews") == 0


@EACH_TICKET
async def test_a_time_in_force_changed_after_it_was_confirmed_stops_the_order(
    manager: AsyncBrowserManager, kind: str, monkeypatch: pytest.MonkeyPatch
):
    change = f"document.querySelector('{SHOWN_TIME_IN_FORCE}').textContent = 'Good til Canceled'"
    confirm = _TicketPage.wait_to_show

    async def confirm_then_change(page: _TicketPage, field: str, read: Any, asked: Any) -> None:
        await confirm(page, field, read, asked)
        if field == "time in force":
            await page.browser.click("#late")

    monkeypatch.setattr(_TicketPage, "wait_to_show", confirm_then_change)
    async with ticket_tab(manager, ticket=kind, onLate=change) as tab:
        with stops(TicketMismatchError, "time in force that was set"):
            await enter(tab, order())


@EACH_TICKET
async def test_a_quantity_marked_invalid_late_is_refused(manager: AsyncBrowserManager, kind: str):
    mark = "document.querySelector('#eqt-shared-quantity').setAttribute('aria-invalid', 'true')"
    async with ticket_tab(manager, ticket=kind, onPrice=mark) as tab:
        with stops(ValidationError, "doesn't take this quantity$"):
            await enter(tab, order())


# --- Symbol and quote ---

# The errors' whole text is matched: TradingError adds the symbol, so the message must not hold it.

# The two ways a ticket doesn't accept a symbol, for the symbol ZZQXJ.
UNACCEPTED = pytest.mark.parametrize(
    ("suggested", "enters"), [([], 1), (["ZZQX", "ZZQXJA"], 0)], ids=["none", "others"]
)


@UNACCEPTED
async def test_an_unknown_symbol_is_reported_without_waiting_out_a_timeout(
    manager: AsyncBrowserManager, suggested: list[str], enters: int
):
    async with ticket_tab(
        manager,
        short_wait_ms=_SHORT_WAIT_MS,
        suggested=suggested,
        quote_service=NO_SYMBOL,
    ) as tab:
        started = time.monotonic()
        with stops(
            SymbolNotFoundError, r"^Fidelity doesn't know the symbol \(Symbol: ZZQXJ\)$"
        ) as excinfo:
            await enter(tab, order(symbol="ZZQXJ"))

        assert time.monotonic() - started < DEFAULT_ELEMENT_TIMEOUT_MS / 1000
        assert excinfo.value.symbol == "ZZQXJ"
        assert excinfo.value.context == {
            "symbol": "ZZQXJ",
            "error_code": "17",
            "error_text": "made-up text",
        }
        assert tab.quotes_asked == ["ZZQXJ"]
        assert await tab.count("enters") == enters
        assert await tab.count("suggestionClicks") == 0
        await tab.stopped_after("symbol")


@UNACCEPTED
@pytest.mark.parametrize(
    ("quote_service", "expected"),
    [
        (
            quote_of("ZZQXJ"),
            (
                TicketMismatchError,
                r"^The trade ticket doesn't accept the symbol, which Fidelity quotes"
                r" \(Symbol: ZZQXJ\)$",
            ),
        ),
        (503, (TradingError, "HTTP 503")),
    ],
    ids=["quoted", "no-answer"],
)
async def test_a_symbol_is_unknown_only_if_the_quote_service_says_so_too(
    manager: AsyncBrowserManager,
    suggested: list[str],
    enters: int,
    quote_service: dict[str, Any] | int,
    expected: tuple[type[Exception], str],
):
    async with ticket_tab(manager, suggested=suggested, quote_service=quote_service) as tab:
        with stops(*expected):
            await enter(tab, order(symbol="ZZQXJ"))

        assert await tab.count("enters") == enters
        await tab.stopped_after("symbol")


async def test_enter_brings_the_quote_when_the_suggestions_are_slow(manager: AsyncBrowserManager):
    async with ticket_tab(manager, suggested=[], quote_service=NO_SYMBOL) as tab:
        entered = await enter(tab, order())

        assert entered.symbol == "NOK"
        assert await tab.count("enters") == 1
        assert tab.quotes_asked == []


@pytest.mark.parametrize(
    ("quotes", "error_class", "match"),
    [
        (
            {"NOK": "--"},
            TradingError,
            r"^The trade ticket shows no price for the symbol \(Symbol: NOK\)$",
        ),
        (
            {},
            TicketMismatchError,
            r"^The trade ticket offered the symbol, then said it was not found \(Symbol: NOK\)$",
        ),
    ],
    ids=["no-price", "not-found"],
)
async def test_a_symbol_the_ticket_offered_is_never_unknown(
    manager: AsyncBrowserManager,
    quotes: dict[str, str],
    error_class: type[Exception],
    match: str,
):
    async with ticket_tab(manager, quotes=quotes, quote_service=NO_SYMBOL) as tab:
        with stops(error_class, match):
            await enter(tab, order())

        assert tab.quotes_asked == []
        await tab.stopped_after("symbol")


async def test_no_quote_at_all_is_a_timeout(manager: AsyncBrowserManager):
    async with ticket_tab(manager, noAnswer=True, element_timeout_ms=3000) as tab:
        with stops(BrowserTimeoutError, "never showed a quote for NOK"):
            await enter(tab, order())

        await tab.stopped_after("symbol")


@pytest.mark.parametrize(
    "config",
    [{"oldPrice": "$5.00", "quoteStays": True}, {"symbolShown": "NOKX"}],
    ids=["old-panel-stays", "another-symbol-named"],
)
async def test_a_quote_not_tied_to_the_symbol_stops_the_order(
    manager: AsyncBrowserManager, config: dict[str, Any]
):
    async with ticket_tab(manager, element_timeout_ms=3000, **config) as tab:
        with stops(
            TicketMismatchError,
            r"^The trade ticket's quote can't be tied to the symbol \(Symbol: NOK\)$",
        ):
            await enter(tab, order())

        await tab.stopped_after("symbol")


async def test_the_price_used_is_the_one_that_replaced_the_old_quote(
    manager: AsyncBrowserManager,
):
    # At the old price this market order would be refused.
    async with ticket_tab(manager, oldPrice="$0.50") as tab:
        entered = await enter(tab, market_order())

        assert entered.order_type is OrderType.MARKET


async def test_a_market_order_under_a_dollar_stops_before_the_action(
    manager: AsyncBrowserManager,
):
    async with ticket_tab(manager, quotes={"NOK": "$0.9999"}) as tab:
        with stops(ValidationError, "under \\$1.00"):
            await enter(tab, market_order())

        await tab.stopped_after("symbol")


@pytest.mark.parametrize(
    ("last_price", "asked"),
    [("$1.00", market_order()), ("$0.50", order(limit_price=Decimal("0.5")))],
    ids=["market-at-a-dollar", "limit-under-a-dollar"],
)
async def test_other_orders_at_a_low_price_go_on(
    manager: AsyncBrowserManager, last_price: str, asked: Order
):
    async with ticket_tab(manager, quotes={"NOK": last_price}) as tab:
        entered = await enter(tab, asked)

        assert entered.order_type is asked.order_type


# --- As place_order() uses it ---


@pytest.mark.parametrize(
    ("quote_service", "error"),
    [
        (NO_SYMBOL, QuoteError("17", "made-up text")),
        (quote_of("NOK"), None),
        (quote_of("NOK", "--"), None),
    ],
    ids=["error", "quote", "quote-without-price"],
)
async def test_the_quote_service_is_asked_from_the_page_the_ticket_is_on(
    manager: AsyncBrowserManager, quote_service: dict[str, Any], error: QuoteError | None
):
    async with ticket_tab(manager, quote_service=quote_service) as tab:
        assert await tab.trading._quote_error("NOK") == error
        assert await tab.count("loads") == 1


@pytest.mark.parametrize(
    ("quote_service", "error_class", "match"),
    [
        (quote_of("OTHER"), TradingError, "a quote for another symbol: 'OTHER'"),
        ({"SYMBOL": "NOK"}, TradingPageChangedError, "no STATUS.ERROR_CODE"),
        (503, TradingError, "HTTP 503"),
    ],
    ids=["other-symbol", "no-code", "http-error"],
)
async def test_an_answer_that_says_nothing_about_the_symbol_raises(
    manager: AsyncBrowserManager,
    quote_service: dict[str, Any] | int,
    error_class: type[Exception],
    match: str,
):
    async with ticket_tab(manager, quote_service=quote_service) as tab:
        with stops(error_class, match):
            await tab.trading._quote_error("NOK")


@EACH_TICKET
async def test_a_whole_dry_order_is_previewed_and_never_placed(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch, kind: str
):
    asked = order(limit_price=Decimal("10.5000"))
    preview = [[0, preview_html(preview_rows(asked))]]
    async with ticket_tab(manager, ticket=kind, preview=preview) as tab:
        with no_page_load_pause(monkeypatch):
            result = await tab.trading.place_order(asked)

        assert result.outcome is OrderOutcome.PREVIEWED
        assert result.entered_order_type is OrderType.LIMIT
        assert str(result.entered_limit_price) == (await tab.fields())["price"] == "10.5"
        assert result.request == asked
        assert await tab.count("previews") == 1
        assert await tab.count("placed") == 0
