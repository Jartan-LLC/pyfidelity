"""A trade ticket without a page, for tests that mock the browser, and made-up previews.

It holds what is clicked and typed on it, so the read-backs of a whole order succeed. What
a selector matches on a real page is for tests/test_ticket_entry.py and
tests/test_preview_check.py to prove.
"""

from unittest.mock import AsyncMock, Mock

from pyfidelity import Order
from pyfidelity._pages import preview, ticket
from pyfidelity._settings import ClientSettings

_SEGMENTS = {
    ticket.ACTION_BUY: ("action", "Buy"),
    ticket.ACTION_SELL: ("action", "Sell"),
    ticket.ORDER_TYPE_MARKET: ("order type", "Market"),
    ticket.ORDER_TYPE_LIMIT: ("order type", "Limit"),
}
_DROPDOWN_OPTIONS = {
    ticket.OLD_ACTION_OPTIONS: ("action", ["Buy", "Sell"]),
    ticket.OLD_ORDER_TYPE_OPTIONS: ("order type", ["Market", "Limit"]),
    ticket.TIME_IN_FORCE_OPTIONS: ("time in force", ["Good til Canceled", "Day"]),
}

PLACE_ORDER_BUTTON = "<button>Place order</button>"


def preview_rows(order: Order) -> dict[str, str]:
    """What a preview of `order` shows, by label."""
    price = order.limit_price
    return {
        "Account": f"Individual ({order.account_number})",
        "Symbol": order.symbol,
        "Action": order.action.value.title(),
        "Quantity": f"{order.quantity:,} shares",
        "Order type": order.order_type.value.title(),
        "Limit price": "--" if price is None else f"${price:,}",
        "Time in force": "Day",
    }


def row_html(label: str, value: str) -> str:
    return f"<div><span>{label}</span><span>{value}</span></div>"


def preview_html(rows: dict[str, str], *, extra: str = "") -> str:
    """The preview element with `rows` and then `extra`, and the Place order button."""
    shown = "".join(row_html(label, value) for label, value in rows.items())
    return f"<preview><h2>Order preview</h2>{shown}{extra}</preview>{PLACE_ORDER_BUTTON}"


class MockedTicket:
    """What a trade ticket holds, and how it answers a selector.

    Args:
        account_number: The one account it lists.
        last_price: What its quote shows for any symbol.
        old: Whether it is the ticket with dropdowns.
        listed: Whether it lists the account before it is reloaded.
    """

    def __init__(
        self,
        account_number: str,
        *,
        last_price: str = "$150.00",
        old: bool = False,
        listed: bool = True,
    ) -> None:
        self._account = f"Individual ({account_number})"
        self.last_price = last_price
        self._old = old
        self.listed = listed
        # The typed text of an input, and the shown text of any other control.
        self.held: dict[str, str] = {}
        # What the preview shows instead of what the ticket holds, by label.
        self.previewed: dict[str, str] = {}
        # The page's texts once the order was placed, as the look for the number reads them.
        self.confirmed: list[object] = [["Order received"]]

    def click(self, selector: str) -> None:
        if selector == ticket.nth_match(ticket.ACCOUNT_OPTIONS, 0):
            self.held["account"] = self._account
        elif selector in _SEGMENTS:
            field, choice = _SEGMENTS[selector]
            self.held[field] = choice
        elif selector == ticket.symbol_suggestion(self.held.get(ticket.SYMBOL_INPUT, "")):
            self.held["symbol"] = f"{self.held[ticket.SYMBOL_INPUT]} is selected."
        else:
            for options, (field, choices) in _DROPDOWN_OPTIONS.items():
                for index, choice in enumerate(choices):
                    if selector == ticket.nth_match(options, index):
                        self.held[field] = choice

    def fill(self, selector: str, value: str) -> None:
        self.held[selector] = value

    def is_visible(self, selector: str) -> bool:
        if selector == ticket.QUOTE_PANEL:
            return "symbol" in self.held
        return selector == (ticket.OLD_ACTION_DROPDOWN if self._old else ticket.ACTION_BUY)

    def texts(self, selector: str) -> list[str]:
        if selector in _DROPDOWN_OPTIONS:
            return _DROPDOWN_OPTIONS[selector][1]
        shown = {
            ticket.ACCOUNT_OPTIONS: self._account if self.listed else None,
            ticket.SELECTED_ACCOUNT: self.held.get("account"),
            ticket.SUGGESTED_SYMBOLS: self.held.get(ticket.SYMBOL_INPUT),
            ticket.SYMBOL_STATUS: self.held.get("symbol"),
            ticket.OLD_SELECTED_ACTION: self.held.get("action"),
            ticket.OLD_SELECTED_ORDER_TYPE: self.held.get("order type"),
            ticket.SELECTED_TIME_IN_FORCE: self.held.get("time in force"),
        }[selector]
        return [] if shown is None else [shown]

    def is_checked(self, selector: str) -> bool:
        field, choice = _SEGMENTS[selector]
        return self.held.get(field) == choice

    def preview_texts(self) -> list[list[str]]:
        """The rows of the preview, as the check reads them from the page."""
        price = self.held.get(ticket.LIMIT_PRICE_INPUT) or self.held.get(
            ticket.OLD_LIMIT_PRICE_INPUT
        )
        rows = {
            "Account": self.held["account"],
            "Symbol": self.held[ticket.SYMBOL_INPUT],
            "Action": self.held["action"],
            "Quantity": self.held[ticket.QUANTITY_INPUT],
            "Order type": self.held["order type"],
            "Limit price": price or "--",
            "Time in force": self.held["time in force"],
        }
        return [[label, value] for label, value in (rows | self.previewed).items()]

    def locator(self, selector: str) -> Mock:
        is_segment = selector in _SEGMENTS

        def evaluate_all(_script: str) -> list[object]:
            if selector == preview.CONFIRMATION_PAGE:
                return [self.confirmed]
            assert selector == preview.PREVIEW
            return [self.preview_texts()]

        return Mock(
            all_inner_texts=AsyncMock(side_effect=lambda: self.texts(selector)),
            is_checked=AsyncMock(return_value=is_segment and self.is_checked(selector)),
            blur=AsyncMock(),
            input_value=AsyncMock(return_value=self.held.get(selector, "")),
            get_attribute=AsyncMock(return_value="false"),
            evaluate_all=AsyncMock(side_effect=evaluate_all),
        )

    def reload(self) -> None:
        self.held.clear()
        self.listed = True


def browser_on(mocked: MockedTicket) -> Mock:
    """A mocked browser whose page is `mocked`."""

    async def click(selector: str, **_: object) -> None:
        mocked.click(selector)

    async def type_text(selector: str, text: str, *, click_selector: str) -> None:
        mocked.click(click_selector)
        mocked.fill(selector, text)

    async def get_text(selector: str) -> str:
        assert selector == ticket.LAST_PRICE
        return mocked.last_price

    return Mock(
        url=ticket.TRADE_URL,
        page=Mock(locator=Mock(side_effect=mocked.locator)),
        settings=ClientSettings(),
        goto=AsyncMock(),
        reload_page=AsyncMock(side_effect=mocked.reload),
        click=AsyncMock(side_effect=click),
        fill=AsyncMock(side_effect=mocked.fill),
        type_text=AsyncMock(side_effect=type_text),
        press_key=AsyncMock(),
        locator=AsyncMock(side_effect=mocked.locator),
        is_visible=AsyncMock(side_effect=mocked.is_visible),
        wait_for_selector=AsyncMock(),
        wait_for_loading=AsyncMock(),
        get_text=AsyncMock(side_effect=get_text),
    )
