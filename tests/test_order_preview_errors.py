"""Unit tests for recognising Fidelity's order-preview error modal.

Fidelity shows a preview error in a modal. _validate_order_preview() maps the messages
it knows to TradingError context flags; for any other message it waits for the
"Place order" button, then _check_for_order_errors() raises with the modal's text.

The tests launch the locally fetched Camoufox browser against synthetic markup - no
network - and skip when it was never fetched (`python -m camoufox fetch`).
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from decimal import Decimal

import pytest

from pyfidelity import Order, OrderAction, OrderType, TradingError
from pyfidelity.config import config
from pyfidelity.core.browser import AsyncBrowserManager
from pyfidelity.core.trading import AsyncTradingModule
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
    """Yield a trading module whose browser shows `html` as the order preview."""
    browser = AsyncBrowserManager(headless=True)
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


@pytest.fixture(autouse=True)
def short_element_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Wait 2 s for the "Place order" button instead of the default 10 s."""
    monkeypatch.setattr(config.timeouts, "element_wait", 2000)


@pytest.mark.unit
@pytest.mark.trading
@pytest.mark.asyncio
async def test_unowned_sell_raises_position_not_owned():
    async with preview_page(HIDDEN_NAV_OVERLAYS + error_modal(NOT_OWNED_MESSAGE)) as trading:
        with pytest.raises(TradingError, match="does not own position") as excinfo:
            await trading._validate_order_preview(sell_order())

    assert excinfo.value.context["position_not_owned"] is True


@pytest.mark.unit
@pytest.mark.trading
@pytest.mark.asyncio
async def test_earlier_not_owned_wording_raises_position_not_owned():
    """Fidelity's earlier wording, of which only this fragment is known, still matches."""
    message = "NOK was not found in cash in account X00000000."
    async with preview_page(HIDDEN_NAV_OVERLAYS + error_modal(message)) as trading:
        with pytest.raises(TradingError, match="does not own position") as excinfo:
            await trading._validate_order_preview(sell_order())

    assert excinfo.value.context["position_not_owned"] is True


@pytest.mark.unit
@pytest.mark.trading
@pytest.mark.asyncio
async def test_unknown_preview_error_raises_fidelitys_message():
    message = "(099999) This order cannot be entered at this time."
    async with preview_page(HIDDEN_NAV_OVERLAYS + error_modal(message)) as trading:
        with pytest.raises(
            TradingError, match=r"Order error: \(099999\) This order cannot"
        ) as excinfo:
            await trading._validate_order_preview(sell_order())

    assert excinfo.value.context["invalid_order"] is True


@pytest.mark.unit
@pytest.mark.trading
@pytest.mark.asyncio
async def test_clean_preview_raises_nothing():
    # The preview must echo the order's account, symbol and action to pass validation.
    clean_preview = "<p>X00000000 NOK Sell 1 share</p><button>Place order</button>"
    async with preview_page(HIDDEN_NAV_OVERLAYS + clean_preview) as trading:
        await trading._validate_order_preview(sell_order())
