"""Unit tests for the check of the order preview: an order goes on only if the settled
preview shows exactly what was entered, whether it is dry or live (#139, #221).

They run Camoufox on synthetic pages with made-up accounts, without the network, and skip
when it isn't fetched (`python -m camoufox fetch`). On every page the ticket's own values
stay beside the preview, out of sight, and the page counts the clicks on Place order. The
messages a refusal can hold are in tests/test_order_preview_errors.py.
"""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from playwright.async_api import Page

from pyfidelity import (
    Order,
    OrderAction,
    OrderOutcome,
    OrderRejectedError,
    OrderRejection,
    OrderType,
    TicketMismatchError,
)
from pyfidelity._core import _preview_check
from pyfidelity._core._preview_check import check_preview, preview_mismatches
from pyfidelity._core._ticket_entry import EnteredOrder
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._settings import DEFAULT_ELEMENT_TIMEOUT_MS, ClientSettings
from tests.mocked_ticket import PLACE_ORDER_BUTTON, preview_html, preview_rows, row_html
from tests.test_ticket_entry import (
    EACH_TICKET,
    market_order,
    no_page_load_pause,
    order,
    started_browser,
    stops,
    ticket_tab,
)

pytestmark = [pytest.mark.unit, pytest.mark.trading, pytest.mark.asyncio(loop_scope="module")]

LIMIT = EnteredOrder(
    account_number="Z12345678",
    symbol="NOK",
    action=OrderAction.SELL,
    quantity=Decimal(1000),
    order_type=OrderType.LIMIT,
    limit_price=Decimal("1.5"),
    time_in_force="Day",
)
MARKET = replace(LIMIT, order_type=OrderType.MARKET, limit_price=None)

ROWS = {
    "Account": "Individual (Z12345678)",
    "Symbol": "NOK",
    "Action": "Sell",
    "Quantity": "1,000 shares",
    "Order type": "Limit",
    "Limit price": "$1.50",
    "Time in force": "Day",
}
MARKET_ROWS = ROWS | {"Order type": "Market", "Limit price": "--"}

# Another value for each field, none of which matches order(), market_order() or LIMIT.
OTHER_VALUES = {
    "Account": "Joint (12345678)",
    "Symbol": "NOKX",
    "Action": "Buy",
    "Quantity": "7 shares",
    "Order type": "Stop Limit",
    "Limit price": "$1.51",
    "Time in force": "Good til Canceled",
}
EACH_FIELD = pytest.mark.parametrize("field", list(ROWS))

FEE_NOTICE = "<p>A foreign settlement fee applies to this order.</p>"


def modal_html(message: str) -> str:
    return (
        '<div data-testid="preview-error-modal"><div role="dialog">'
        f'<div class="pvd-inline-alert__content">{message}</div></div></div>'
    )


def without(field: str, rows: dict[str, str] = ROWS) -> dict[str, str]:
    return {label: value for label, value in rows.items() if label != field}


def mismatch(*failures: str) -> str:
    """The whole message of a mismatch, as a pattern: it names these fields and no other."""
    return f"^The order preview doesn't match the order: {'; '.join(failures)}$"


# --- The check on a page ---


@pytest_asyncio.fixture(loop_scope="module", scope="module")
async def manager() -> AsyncGenerator[AsyncBrowserManager]:
    async with started_browser() as browser:
        yield browser


@asynccontextmanager
async def filled_ticket(
    manager: AsyncBrowserManager,
    previewed: str,
    *,
    late: str = "",
    element_timeout_ms: int = DEFAULT_ELEMENT_TIMEOUT_MS,
) -> AsyncGenerator[Page]:
    """Open a filled ticket in a context of its own, without the pause after a page load.

    When it closes, no click on Place order may have been counted.

    Args:
        manager: The browser the tests share.
        previewed: The HTML that a click on Preview order brings.
        late: The HTML that a click on #late brings.
        element_timeout_ms: The client's setting. Only a test that waits it out shortens it.
    """
    assert manager.browser is not None
    ticket_values = "".join(row_html(*row) for row in ROWS.items())
    html = f"""
<div style="display: none">{ticket_values}</div>
<button id="preview">Preview order</button><button id="late">Late</button>
<div id="shown"></div>
<template id="previewed">{previewed}</template><template id="lately">{late}</template>
<script>
  const show = id => document.querySelector('#shown').append(document.querySelector(id).content);
  document.querySelector('#preview').onclick = () => show('#previewed');
  document.querySelector('#late').onclick = () => show('#lately');
  document.querySelector('#shown').onclick = event => {{
    if (event.target.textContent === 'Place order') document.body.dataset.placed = 'yes';
  }};
</script>"""
    shared_page, shared_settings = manager.page, manager.settings
    context = await manager.browser.new_context()
    try:
        page = await context.new_page()
        await page.set_content(html)
        manager.page = page
        manager.settings = ClientSettings(element_timeout_ms=element_timeout_ms)
        with pytest.MonkeyPatch.context() as patched, no_page_load_pause(patched):
            yield page
        assert await page.evaluate("document.body.dataset.placed ?? 'no'") == "no"
    finally:
        manager.page, manager.settings = shared_page, shared_settings
        await context.close()


@EACH_FIELD
async def test_a_field_shown_only_outside_the_preview_stops_the_order(
    manager: AsyncBrowserManager, field: str
):
    html = row_html(field, ROWS[field]) + preview_html(without(field))
    async with filled_ticket(manager, html):
        with stops(TicketMismatchError, mismatch(f"{field} can't be read")):
            await check_preview(manager, LIMIT)


@pytest.mark.parametrize("style", ["display: none", "visibility: hidden"])
async def test_a_field_hidden_in_the_preview_stops_the_order(
    manager: AsyncBrowserManager, style: str
):
    hidden = f'<div style="{style}">{row_html("Quantity", ROWS["Quantity"])}</div>'
    async with filled_ticket(manager, preview_html(without("Quantity"), extra=hidden)):
        with stops(TicketMismatchError, mismatch("Quantity can't be read")):
            await check_preview(manager, LIMIT)


@EACH_FIELD
async def test_a_field_shown_with_two_values_stops_the_order(
    manager: AsyncBrowserManager, field: str
):
    second = row_html(field, OTHER_VALUES[field])
    async with filled_ticket(manager, preview_html(ROWS, extra=second)):
        with stops(TicketMismatchError, mismatch(f"{field} differs")):
            await check_preview(manager, LIMIT)


async def test_a_field_shown_twice_with_one_value_passes(manager: AsyncBrowserManager):
    async with filled_ticket(manager, preview_html(ROWS, extra=row_html("Quantity", "1000"))):
        await check_preview(manager, LIMIT)


async def test_fields_that_are_not_compared_change_nothing(manager: AsyncBrowserManager):
    others = {"Quantity unit": "Dollars", "Conditions": "All or None", "Session": "Extended"}
    rows = "".join(row_html(label, value) for label, value in others.items())
    async with filled_ticket(manager, preview_html(ROWS, extra=rows)):
        await check_preview(manager, LIMIT)


@pytest.mark.parametrize(
    "rows",
    [MARKET_ROWS, MARKET_ROWS | {"Limit price": ""}, without("Limit price", MARKET_ROWS)],
    ids=["dashes", "empty", "no-row"],
)
async def test_only_a_market_order_may_show_no_limit_price(
    manager: AsyncBrowserManager, rows: dict[str, str]
):
    async with filled_ticket(manager, preview_html(rows)):
        await check_preview(manager, MARKET)

    async with filled_ticket(manager, preview_html(rows | {"Order type": "Limit"})):
        with stops(TicketMismatchError, "order: Limit price (differs|can't be read)$"):
            await check_preview(manager, LIMIT)


async def test_a_market_order_with_a_limit_price_stops(manager: AsyncBrowserManager):
    async with filled_ticket(manager, preview_html(MARKET_ROWS | {"Limit price": "$1.50"})):
        with stops(TicketMismatchError, mismatch("Limit price differs")):
            await check_preview(manager, MARKET)


@pytest.mark.parametrize("previews", [0, 2])
async def test_a_page_without_exactly_one_preview_stops_the_order(
    manager: AsyncBrowserManager, previews: int
):
    # Without a preview, the page around it still shows every right value.
    rows = "".join(row_html(*row) for row in ROWS.items())
    html = preview_html(ROWS) * previews or rows + PLACE_ORDER_BUTTON
    async with filled_ticket(manager, html):
        with stops(TicketMismatchError, f"shows {previews} order previews"):
            await check_preview(manager, LIMIT)


async def test_a_second_preview_that_is_hidden_does_not_count(manager: AsyncBrowserManager):
    hidden = f'<div style="display: none">{preview_html(ROWS | OTHER_VALUES)}</div>'
    async with filled_ticket(manager, preview_html(ROWS) + hidden):
        await check_preview(manager, LIMIT)


@pytest.mark.parametrize(
    ("late", "reason"),
    [
        (FEE_NOTICE, OrderRejection.FOREIGN_SETTLEMENT_FEE),
        (modal_html("Something else"), OrderRejection.OTHER),
    ],
    ids=["notice", "modal"],
)
@pytest.mark.parametrize("rows", [ROWS, ROWS | OTHER_VALUES], ids=["matching", "differing"])
async def test_a_refusal_that_comes_while_the_fields_are_read_stops_the_order(
    manager: AsyncBrowserManager,
    monkeypatch: pytest.MonkeyPatch,
    late: str,
    reason: OrderRejection,
    rows: dict[str, str],
):
    read: Callable[[AsyncBrowserManager], Awaitable[Any]] = _preview_check._read_previews

    async def read_then_refuse(browser: AsyncBrowserManager) -> Any:
        found = await read(browser)
        await browser.click("#late")
        return found

    monkeypatch.setattr(_preview_check, "_read_previews", read_then_refuse)
    async with filled_ticket(manager, preview_html(rows), late=late):
        with stops(OrderRejectedError) as excinfo:
            await check_preview(manager, LIMIT)

        assert excinfo.value.reason is reason


# --- The comparison, without a page ---


def region(rows: dict[str, str]) -> list[Any]:
    """The preview as the page gives it: each element a list of its texts and elements."""
    return [[[label], [value] if value else []] for label, value in rows.items()]


@pytest.mark.parametrize(
    ("field", "shown"),
    [
        ("Account", "Individual (12345678)"),
        ("Account", "12345678"),
        ("Account", "Z12345678 (Z00000001)"),
        ("Account", "XZ12345678"),
        ("Symbol", "NOKX"),
        ("Symbol", "NOK NOKIA ADR"),
        ("Action", "Sell Short"),
        ("Order type", "Stop Limit"),
        ("Order type", "Limit on Close"),
        ("Quantity", "$1,000"),
        ("Quantity", "1,000.5 shares"),
        ("Quantity", "1000 of 2000"),
        ("Quantity", "NaN"),
        ("Quantity", "sNaN"),
        ("Limit price", "1,5"),
        ("Limit price", "1.500001"),
        ("Limit price", "$1.50 or better"),
        ("Time in force", "Day + Extended"),
    ],
)
async def test_a_value_that_only_resembles_the_order_differs(field: str, shown: str):
    assert preview_mismatches(region(ROWS | {field: shown}), LIMIT) == {field: "differs"}


@pytest.mark.parametrize(
    ("field", "shown"),
    [
        ("Account", "Z12345678"),
        ("Account", "Z12-345678"),
        ("Account", "Old 11112222 (joint) plan (Z12345678)"),
        ("Quantity", "1000"),
        ("Quantity", "1,000.000"),
        ("Quantity", "1,000 Shares"),
        ("Limit price", "1.5"),
        ("Limit price", "$1.5000"),
        ("Symbol", "\n  NOK\u00a0"),
    ],
)
async def test_another_form_of_the_same_value_matches(field: str, shown: str):
    assert preview_mismatches(region(ROWS | {field: shown}), LIMIT) == {}


async def test_one_share_matches():
    rows = ROWS | {"Quantity": "1 share"}

    assert preview_mismatches(region(rows), replace(LIMIT, quantity=Decimal(1))) == {}


def two_elements(label: str, value: str) -> list[Any]:
    return [[label], [value]]


def bare_label(label: str, value: str) -> list[Any]:
    return [label, [value]]


def wrapped(label: str, value: str) -> list[Any]:
    return [[["\n ", [label]]], [[], [[value]]]]


def label_of_two_texts(label: str, value: str) -> list[Any]:
    return [[[word] for word in label.split()], [value]]


@pytest.mark.parametrize("row", [two_elements, bare_label, wrapped, label_of_two_texts])
async def test_a_field_is_read_in_any_layout_that_keeps_it_apart(
    row: Callable[[str, str], list[Any]],
):
    preview: list[Any] = [["Order preview"], [row(*field) for field in ROWS.items()]]

    assert preview_mismatches(preview, LIMIT) == {}


@pytest.mark.parametrize("entered", [LIMIT, MARKET], ids=["limit", "market"])
async def test_no_field_of_a_flat_list_can_be_read(entered: EnteredOrder):
    rows = ROWS if entered is LIMIT else MARKET_ROWS
    flat: list[Any] = [[text] for row in rows.items() for text in row]

    assert preview_mismatches(flat, entered) == dict.fromkeys(ROWS, "can't be read")


@pytest.mark.parametrize("entered", [LIMIT, MARKET], ids=["limit", "market"])
async def test_a_limit_price_label_without_a_place_for_its_value_cannot_be_read(
    entered: EnteredOrder,
):
    rows = without("Limit price", ROWS if entered is LIMIT else MARKET_ROWS)

    assert preview_mismatches([*region(rows), ["Limit price"]], entered) == {
        "Limit price": "can't be read"
    }


# --- Whole orders, as place_order() makes them ---


@EACH_TICKET
@EACH_FIELD
async def test_a_live_order_whose_preview_differs_is_not_placed(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch, kind: str, field: str
):
    asked = order(dry=False)
    rows = preview_rows(asked) | {field: OTHER_VALUES[field]}
    preview = [[0, preview_html(rows)]]
    async with ticket_tab(manager, ticket=kind, preview=preview) as tab:
        with (
            no_page_load_pause(monkeypatch),
            stops(TicketMismatchError, mismatch(f"{field} differs")),
        ):
            await tab.trading.place_order(asked)

        assert await tab.count("previews") == 1
        assert await tab.count("placed") == 0


@EACH_TICKET
async def test_a_dry_order_raises_too_and_names_every_field_that_differs(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch, kind: str
):
    asked = order()
    rows = preview_rows(asked) | {"Quantity": "7", "Time in force": "Good til Canceled"}
    async with ticket_tab(manager, ticket=kind, preview=[[0, preview_html(rows)]]) as tab:
        with (
            no_page_load_pause(monkeypatch),
            stops(
                TicketMismatchError, mismatch("Quantity differs", "Time in force differs")
            ) as excinfo,
        ):
            await tab.trading.place_order(asked)

        assert excinfo.value.context["fields"] == ["Quantity", "Time in force"]
        assert await tab.count("placed") == 0


@EACH_TICKET
@pytest.mark.parametrize("make_order", [market_order, order], ids=["market", "limit"])
@pytest.mark.parametrize("dry", [True, False], ids=["dry", "live"])
async def test_only_a_live_order_whose_preview_matches_is_placed(
    manager: AsyncBrowserManager,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    make_order: Callable[..., Order],
    dry: bool,
):
    asked = make_order(dry=dry)
    preview = [[0, preview_html(preview_rows(asked))]]
    async with ticket_tab(manager, ticket=kind, preview=preview) as tab:
        with no_page_load_pause(monkeypatch):
            result = await tab.trading.place_order(asked)

        assert result.outcome is (OrderOutcome.PREVIEWED if dry else OrderOutcome.PLACED)
        assert await tab.count("placed") == (0 if dry else 1)


@EACH_TICKET
async def test_a_live_order_without_a_preview_is_not_placed(
    manager: AsyncBrowserManager, monkeypatch: pytest.MonkeyPatch, kind: str
):
    async with ticket_tab(manager, ticket=kind, element_timeout_ms=3000) as tab:
        with (
            no_page_load_pause(monkeypatch),
            stops(TicketMismatchError, "never showed a Place Order button"),
        ):
            await tab.trading.place_order(order(dry=False))

        assert await tab.count("previews") == 1
        assert await tab.count("placed") == 0


@EACH_TICKET
async def test_a_fee_notice_a_second_after_the_button_stops_a_live_order(
    manager: AsyncBrowserManager, kind: str
):
    asked = order(dry=False)
    # The pause after the click on Preview takes 3 s, so the button comes after it.
    preview = [[3600, preview_html(preview_rows(asked))], [4600, FEE_NOTICE]]
    async with ticket_tab(manager, ticket=kind, preview=preview) as tab:
        with stops(OrderRejectedError) as excinfo:
            await tab.trading.place_order(asked)

        assert excinfo.value.reason is OrderRejection.FOREIGN_SETTLEMENT_FEE
        assert await tab.count("placed") == 0
