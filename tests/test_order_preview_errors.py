"""Unit tests for recognising Fidelity's order-preview error modal.

Fidelity shows a preview error in a modal. _validate_order_preview() maps the messages
it knows to an OrderRejectedError's reason; for any other message it waits for the
"Place order" button, then _check_for_order_errors() raises with the modal's text.

The tests launch the locally fetched Camoufox browser against synthetic markup - no
network - and skip when it was never fetched (`python -m camoufox fetch`).
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity import (
    Order,
    OrderAction,
    OrderRejectedError,
    OrderRejection,
    OrderType,
    TicketMismatchError,
)
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._pages import preview
from pyfidelity._redaction import dialog_text_without_numbers
from pyfidelity._settings import ClientSettings
from pyfidelity.exceptions import BrowserError
from tests import skip_if_camoufox_not_fetched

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


def error_modal(message: str) -> str:
    """Return the preview error modal, shaped like the live one, showing `message`."""
    return f"""
<pvd-ett-modal data-testid="preview-error-modal" pvd-open="true">
  <div class="pvd-modal__dialog" role="dialog" aria-modal="true">
    <h2 class="pvd-modal__heading">Error</h2>
    <div class="pvd-inline-alert__content"><div>{message}</div></div>
  </div>
</pvd-ett-modal>
"""


def sell_order() -> Order:
    return Order(
        account_number="X00000000",
        symbol="NOK",
        quantity=Decimal(1),
        action=OrderAction.SELL,
        order_type=OrderType.MARKET,
        dry=True,
    )


@asynccontextmanager
async def preview_page(html: str) -> AsyncGenerator[AsyncTradingModule]:
    """Yield a trading module whose browser shows `html` as the order preview, and
    waits 2 s for the "Place order" button instead of the default 10 s."""
    browser = AsyncBrowserManager(ClientSettings(element_timeout_ms=2000))
    try:
        await browser.start()
    except BrowserError as e:
        skip_if_camoufox_not_fetched(e)
        raise
    try:
        assert browser.page is not None
        await browser.page.set_content(html)
        yield AsyncTradingModule(browser)
    finally:
        await browser.close()


@pytest.mark.unit
@pytest.mark.trading
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message",
    [
        NOT_OWNED_MESSAGE,
        # Fidelity's earlier wording, of which only this fragment is known.
        "NOK was not found in cash in account X00000000.",
    ],
    ids=["current", "earlier"],
)
async def test_unowned_sell_raises_position_not_owned(message: str):
    async with preview_page(HIDDEN_NAV_OVERLAYS + error_modal(message)) as trading:
        with pytest.raises(OrderRejectedError, match="does not own position") as excinfo:
            await trading._validate_order_preview(sell_order())

    assert excinfo.value.reason is OrderRejection.POSITION_NOT_OWNED


@pytest.mark.unit
@pytest.mark.trading
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("selector", "reason"),
    [
        (preview.FOREIGN_SETTLEMENT_FEE, OrderRejection.FOREIGN_SETTLEMENT_FEE),
        (preview.ACCOUNT_RESTRICTED_ERROR, OrderRejection.ACCOUNT_RESTRICTED),
        (preview.INSUFFICIENT_FUNDS_ERROR, OrderRejection.INSUFFICIENT_FUNDS),
        (preview.POSITION_NOT_OWNED_ERROR, OrderRejection.POSITION_NOT_OWNED),
        (preview.CONFLICTING_ORDER_ERROR, OrderRejection.CONFLICTING_ORDER),
    ],
    ids=lambda value: value.value if isinstance(value, OrderRejection) else "",
)
async def test_each_known_refusal_has_its_reason(selector: str, reason: OrderRejection):
    async def shows(asked: str) -> bool:
        return asked == selector

    browser = Mock(is_visible=AsyncMock(side_effect=shows))

    with pytest.raises(OrderRejectedError) as excinfo:
        await AsyncTradingModule(browser)._validate_order_preview(sell_order())

    assert excinfo.value.reason is reason
    assert excinfo.value.fidelity_message is None


@pytest.mark.unit
@pytest.mark.trading
@pytest.mark.asyncio
async def test_unknown_preview_error_raises_fidelitys_message_without_its_numbers():
    message = "(099999) This order for account X00000000 needs $1,234.56; you have 987.65."
    # An inline alert outside the modal, earlier in the DOM, must not supply the message.
    unrelated_alert = '<div class="pvd-inline-alert__content">Markets close early today.</div>'
    page = HIDDEN_NAV_OVERLAYS + unrelated_alert + error_modal(message)
    async with preview_page(page) as trading:
        with pytest.raises(OrderRejectedError) as excinfo:
            await trading._validate_order_preview(sell_order())

    cleaned = "(099999) This order for account # needs # you have #"
    assert str(excinfo.value) == f"Order error: {cleaned}"
    assert excinfo.value.reason is OrderRejection.OTHER
    assert excinfo.value.fidelity_message == cleaned


@pytest.mark.unit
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


@pytest.mark.unit
@pytest.mark.trading
@pytest.mark.asyncio
async def test_preview_without_modal_or_place_order_raises_ticket_mismatch():
    async with preview_page(HIDDEN_NAV_OVERLAYS) as trading:
        with pytest.raises(
            TicketMismatchError, match="Order preview failed - no place order button found"
        ):
            await trading._validate_order_preview(sell_order())


@pytest.mark.unit
@pytest.mark.trading
@pytest.mark.asyncio
async def test_preview_of_another_order_raises_ticket_mismatch():
    other_symbol = "<p>X00000000 AAPL Sell 1 share</p><button>Place order</button>"
    async with preview_page(HIDDEN_NAV_OVERLAYS + other_symbol) as trading:
        with pytest.raises(TicketMismatchError, match="does not match request"):
            await trading._validate_order_preview(sell_order())


@pytest.mark.unit
@pytest.mark.trading
@pytest.mark.asyncio
async def test_clean_preview_raises_nothing():
    # The preview must echo the order's account, symbol and action to pass validation.
    clean_preview = "<p>X00000000 NOK Sell 1 share</p><button>Place order</button>"
    async with preview_page(HIDDEN_NAV_OVERLAYS + clean_preview) as trading:
        await trading._validate_order_preview(sell_order())
