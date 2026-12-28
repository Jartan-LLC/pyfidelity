"""Unit tests for recognising a preview that Fidelity refuses, warns about or never shows.

Fidelity shows a preview error in a modal. check_preview() maps the messages it knows to an
OrderRejectedError's reason, and gives any other one as fidelity_message.

The tests run Camoufox against synthetic markup - no network - and skip when it was never
fetched (`python -m camoufox fetch`).
"""

from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio

from pyfidelity import (
    BrowserTimeoutError,
    OrderRejectedError,
    OrderRejection,
    TicketMismatchError,
)
from pyfidelity._core._preview_check import check_preview
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._redaction import dialog_text_without_numbers
from tests.mocked_ticket import PLACE_ORDER_BUTTON, preview_html
from tests.test_preview_check import FEE_NOTICE, LIMIT, ROWS, filled_ticket
from tests.test_ticket_entry import started_browser, stops

pytestmark = [pytest.mark.unit, pytest.mark.trading]

on_a_page = pytest.mark.asyncio(loop_scope="module")

# Shaped like the live order ticket: hidden navigation overlays that also carry
# role="dialog" come before the error modal in the DOM.
HIDDEN_NAV_OVERLAYS = """
<div class="overlay-able dropdown-overlay" hidden role="dialog" aria-modal="true"></div>
<div class="l1-layer mobile-nav-main overlay-able" hidden role="dialog" aria-modal="true"></div>
"""

# Fidelity's message for selling a stock the account doesn't hold, as captured.
NOT_OWNED_MESSAGE = (
    "(011999) You do not have sufficient NOK (NOKIA ADR REPRESENTING ONE SERIES A) shares to"
    " sell. Please verify that you are attempting this order in the correct account."
)


def error_modal(message: str, *, style: str = "") -> str:
    """Return the preview error modal, shaped like the live one, showing `message`."""
    return f"""
<pvd-ett-modal data-testid="preview-error-modal" pvd-open="true">
  <div class="pvd-modal__dialog" role="dialog" aria-modal="true" style="{style}">
    <h2 class="pvd-modal__heading">Error</h2>
    <div class="pvd-inline-alert__content"><div>{message}</div></div>
  </div>
</pvd-ett-modal>
"""


# Each message Fidelity is known to show. Of all but the third, only a fragment is known.
KNOWN_REFUSALS = pytest.mark.parametrize(
    ("message", "reason"),
    [
        ("A foreign settlement fee applies.", OrderRejection.FOREIGN_SETTLEMENT_FEE),
        (
            "The account specified in this order is restricted.",
            OrderRejection.ACCOUNT_RESTRICTED,
        ),
        (NOT_OWNED_MESSAGE, OrderRejection.POSITION_NOT_OWNED),
        # Fidelity's earlier wording.
        (
            "NOK was not found in cash in account X00000000.",
            OrderRejection.POSITION_NOT_OWNED,
        ),
        (
            "The Estimated Order Value for this order exceeds your balance.",
            OrderRejection.INSUFFICIENT_FUNDS,
        ),
        ("Due to an existing, conflicting order", OrderRejection.CONFLICTING_ORDER),
    ],
    ids=["fee", "restricted", "not-owned", "not-owned-earlier", "funds", "conflict"],
)


@pytest_asyncio.fixture(loop_scope="module", scope="module")
async def manager() -> AsyncGenerator[AsyncBrowserManager]:
    async with started_browser() as browser:
        yield browser


# --- In the modal ---


@on_a_page
@KNOWN_REFUSALS
async def test_a_known_message_in_the_modal_has_its_reason(
    manager: AsyncBrowserManager, message: str, reason: OrderRejection
):
    async with filled_ticket(manager, HIDDEN_NAV_OVERLAYS + error_modal(message)):
        with stops(OrderRejectedError) as excinfo:
            await check_preview(manager, LIMIT)

    assert excinfo.value.reason is reason
    assert excinfo.value.fidelity_message is None


@on_a_page
@pytest.mark.parametrize("outside", ["", FEE_NOTICE], ids=["alone", "with-a-fee-notice"])
async def test_an_unknown_message_in_the_modal_is_given_without_its_numbers(
    manager: AsyncBrowserManager, outside: str
):
    message = "(099999) This order for account X00000000 needs $1,234.56; you have 987.65."
    # An inline alert outside the modal, earlier in the DOM, must not supply the message.
    unrelated_alert = '<div class="pvd-inline-alert__content">Markets close early today.</div>'
    html = HIDDEN_NAV_OVERLAYS + unrelated_alert + outside + error_modal(message)
    async with filled_ticket(manager, html):
        with stops(OrderRejectedError) as excinfo:
            await check_preview(manager, LIMIT)

    cleaned = "(099999) This order for account # needs # you have #"
    assert str(excinfo.value) == f"Order error: {cleaned}"
    assert excinfo.value.reason is OrderRejection.OTHER
    assert excinfo.value.fidelity_message == cleaned


@on_a_page
async def test_a_modal_without_its_alert_gives_the_text_of_the_whole_dialog(
    manager: AsyncBrowserManager,
):
    modal = error_modal("Try 5 shares.").replace("pvd-inline-alert__content", "renamed")
    async with filled_ticket(manager, modal):
        with stops(OrderRejectedError) as excinfo:
            await check_preview(manager, LIMIT)

    assert excinfo.value.reason is OrderRejection.OTHER
    assert excinfo.value.fidelity_message == "Error Try # shares."


@on_a_page
async def test_the_modal_that_shows_gives_the_message_not_a_hidden_one(
    manager: AsyncBrowserManager,
):
    html = error_modal("An earlier error.", style="display: none") + error_modal("This error.")
    async with filled_ticket(manager, html):
        with stops(OrderRejectedError) as excinfo:
            await check_preview(manager, LIMIT)

    assert excinfo.value.fidelity_message == "This error."


@on_a_page
async def test_a_hidden_modal_does_not_stop_a_good_preview(manager: AsyncBrowserManager):
    hidden = error_modal("Some error.", style="display: none")
    async with filled_ticket(manager, HIDDEN_NAV_OVERLAYS + hidden + preview_html(ROWS)):
        await check_preview(manager, LIMIT)


# --- Without a modal ---


@on_a_page
@KNOWN_REFUSALS
async def test_a_known_message_stops_the_order_beside_the_button(
    manager: AsyncBrowserManager, message: str, reason: OrderRejection
):
    async with filled_ticket(manager, preview_html(ROWS) + f"<p>{message}</p>"):
        with stops(OrderRejectedError) as excinfo:
            await check_preview(manager, LIMIT)

    assert excinfo.value.reason is reason


@on_a_page
async def test_a_page_with_neither_button_nor_modal_stops_the_order(
    manager: AsyncBrowserManager,
):
    preview = preview_html(ROWS).replace(PLACE_ORDER_BUTTON, "")
    async with filled_ticket(manager, HIDDEN_NAV_OVERLAYS + preview, element_timeout_ms=1500):
        with stops(
            TicketMismatchError, "^The order preview never showed a Place Order button or an error$"
        ) as excinfo:
            await check_preview(manager, LIMIT)

    assert isinstance(excinfo.value.__cause__, BrowserTimeoutError)


@on_a_page
@KNOWN_REFUSALS
async def test_a_known_message_is_the_reason_when_no_button_comes(
    manager: AsyncBrowserManager, message: str, reason: OrderRejection
):
    async with filled_ticket(manager, f"<p>{message}</p>", element_timeout_ms=1500):
        with stops(OrderRejectedError) as excinfo:
            await check_preview(manager, LIMIT)

    assert excinfo.value.reason is reason


# --- What a message may hold ---


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        (NOT_OWNED_MESSAGE, NOT_OWNED_MESSAGE),
        ("This order cannot be entered.", "This order cannot be entered."),
        ("\n  (011999) Sell 5 shares", "\n  (011999) Sell # shares"),
        # A nine-digit number is an account's, not a message code.
        ("(123456789) is restricted", "# is restricted"),
        # Only the start of the text holds a code.
        ("See (011999) for details", "See # for details"),
    ],
    ids=["code", "no-digits", "leading-space", "account-in-code-place", "code-elsewhere"],
)
def test_dialog_text_loses_its_numbers_but_the_leading_code(text: str, cleaned: str):
    assert dialog_text_without_numbers(text) == cleaned
    assert dialog_text_without_numbers(cleaned) == cleaned
