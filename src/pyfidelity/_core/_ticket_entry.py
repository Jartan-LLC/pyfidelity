"""Filling the trade ticket with one order and confirming what the ticket holds.

Every value is chosen or typed whole, read back from the ticket before the next one is
set, and read again after the last. Whatever can't be confirmed raises. Nothing here
clicks Preview, so an error from this module means that nothing was placed.

An account option's text can hold the account's nickname, and a failed browser operation
reports its selector: neither an option's text nor the account number goes into a
selector, an error or a log record.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
from fractions import Fraction
from typing import ClassVar, NamedTuple, Protocol

from pyfidelity._core import _page_fetch
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._pages import ticket
from pyfidelity._redaction import mask_account
from pyfidelity._utils.exception_handlers import browser_operation
from pyfidelity._utils.validators import read_number
from pyfidelity.exceptions import (
    BrowserTimeoutError,
    SymbolNotFoundError,
    TicketMismatchError,
    TradingError,
    ValidationError,
)
from pyfidelity.models.order import Order, OrderAction, OrderType

# How long the ticket gets to show what was just clicked, or to suggest a symbol. An
# unknown symbol is told by no suggestion coming, so this bounds how soon it is reported.
_SHORT_WAIT_MS = 3000
_POLL_SECONDS = 0.05

_PLACE_ORDER = "place_order"


class QuoteError(NamedTuple):
    """The error Fidelity's quote service answers with instead of a quote."""

    code: object
    text: object


type AskQuoteService = Callable[[str], Awaitable[QuoteError | None]]
"""Returns the quote service's error for a symbol, or None if it quotes the symbol.

Any answer that says nothing about the symbol raises.
"""


@dataclass(frozen=True, kw_only=True)
class EnteredOrder:
    """What the ticket holds after the last field is set, read from the ticket."""

    account_number: str
    symbol: str
    action: OrderAction
    quantity: Decimal
    order_type: OrderType
    limit_price: Decimal | None
    time_in_force: str
    """As the ticket shows it."""


async def enter_order(
    browser: AsyncBrowserManager, order: Order, ask_quote_service: AskQuoteService
) -> EnteredOrder:
    """Fill the open, empty trade ticket with `order`, up to but not including Preview.

    Every order is a Day order.

    Args:
        browser: Browser whose page is the trade ticket.
        order: The order, its values already checked and normalized.
        ask_quote_service: Asked about a symbol the ticket doesn't accept.

    Returns:
        What the ticket holds, which equals the order.

    Raises:
        ValidationError: If the ticket doesn't take the quantity or the limit price, or a
            market order is for a stock under $1.00.
        SymbolNotFoundError: If neither the ticket nor the quote service knows the symbol.
        TicketMismatchError: If the ticket doesn't offer or show a value of the order, or
            what it shows can't be read.
        TradingError: If the ticket shows no price for the symbol, or the quote service
            gives no usable answer about it.
        SessionExpiredError: If the reload that looks for the account lands on
            Fidelity's login page.
        BrowserError: If a browser operation fails; BrowserTimeoutError when something
            never appears.
    """
    quantity_text = plain_text(order.quantity)
    price_text = None if order.limit_price is None else plain_text(order.limit_price)
    page = _TicketPage(browser)

    await _select_account(page, order.account_number)
    last_price = await _enter_symbol(page, order.symbol, ask_quote_service)
    if order.order_type is OrderType.MARKET and last_price < 1:
        raise ValidationError(
            "A stock under $1.00 can't be traded with a market order; use a limit order",
            operation=_PLACE_ORDER,
            context={"symbol": order.symbol, "last_price": str(last_price)},
        )

    controls = await _served_controls(page)
    await controls.choose_action(order.action)
    await page.wait_to_show("action", controls.read_action, order.action)
    await _type_number(page, controls.quantity, order.quantity, quantity_text)
    await controls.choose_order_type(order.order_type)
    await page.wait_to_show("order type", controls.read_order_type, order.order_type)
    if order.limit_price is not None and price_text is not None:
        await _type_number(page, controls.limit_price, order.limit_price, price_text)
    await _choose_day(page)

    # Again, as setting a later field may have changed an earlier one.
    return EnteredOrder(
        account_number=_confirmed(
            "account", await _read_account_number(page), order.account_number
        ),
        symbol=_confirmed("symbol", await _read_symbol(page), order.symbol),
        action=_confirmed("action", await controls.read_action(), order.action),
        quantity=await _read_number_field(page, controls.quantity, order.quantity),
        order_type=_confirmed("order type", await controls.read_order_type(), order.order_type),
        limit_price=None
        if order.limit_price is None
        else await _read_number_field(page, controls.limit_price, order.limit_price),
        time_in_force=_confirmed("time in force", await _read_time_in_force(page), ticket.DAY),
    )


def plain_text(value: Decimal) -> str:
    """Write a number in its shortest plain form, with every digit it needs.

    >>> plain_text(Decimal("10.5000")), plain_text(Decimal("1E+2"))
    ('10.5', '100')
    """
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _mismatch(message: str, field: str, **context: object) -> TicketMismatchError:
    return TicketMismatchError(message, operation=_PLACE_ORDER, context={"field": field, **context})


def _confirmed[T](field: str, held: T | None, asked: T) -> T:
    """Return what the ticket holds, or raise if it isn't what was asked."""
    if held is None or held != asked:
        raise _mismatch(f"The trade ticket doesn't show the {field} that was set", field)
    return held


class _TicketPage:
    """The reads and waits every step of the entry uses."""

    def __init__(self, browser: AsyncBrowserManager):
        self.browser = browser
        self.element_wait_ms = browser.settings.element_timeout_ms
        self.short_wait_ms = min(_SHORT_WAIT_MS, self.element_wait_ms)

    async def until[T](self, read: Callable[[], Awaitable[T | None]], wait_ms: float) -> T | None:
        """Call `read` until it returns an answer, at least once; None if it never does.

        Most steps have more than one possible outcome, and Playwright's waits take one.
        """
        deadline = time.monotonic() + wait_ms / 1000
        while True:
            answer = await read()
            if answer is not None or time.monotonic() >= deadline:
                return answer
            await asyncio.sleep(_POLL_SECONDS)

    async def wait_to_show[T](
        self, field: str, read: Callable[[], Awaitable[T | None]], asked: T
    ) -> None:
        """Wait for the ticket to show the choice just made.

        Raises:
            TicketMismatchError: If it shows none or another one.
        """

        async def shown() -> bool | None:
            return await read() == asked or None

        await self.until(shown, self.short_wait_ms)
        _confirmed(field, await read(), asked)

    @browser_operation("read_texts")
    async def texts(self, selector: str) -> list[str]:
        """Return the text of each match, its white space collapsed, without waiting."""
        found = await (await self.browser.locator(selector)).all_inner_texts()
        return [" ".join(text.split()) for text in found]

    async def text(self, selector: str) -> str:
        """Return the text of the only match; "" if there is none or more than one."""
        found = await self.texts(selector)
        return found[0] if len(found) == 1 else ""

    @browser_operation("leave_field")
    async def leave(self, selector: str) -> None:
        await (await self.browser.locator(selector)).blur(timeout=self.element_wait_ms)

    @browser_operation("read_field")
    async def value_and_mark(self, selector: str) -> tuple[str, str | None]:
        """Return an input's text and its aria-invalid attribute."""
        field = await self.browser.locator(selector)
        value = await field.input_value(timeout=self.element_wait_ms)
        return value, await field.get_attribute("aria-invalid", timeout=self.element_wait_ms)

    @browser_operation("read_checked")
    async def is_checked(self, selector: str) -> bool:
        return await (await self.browser.locator(selector)).is_checked(timeout=self.element_wait_ms)


# --- Account ---


async def _select_account(page: _TicketPage, account_number: str) -> None:
    """Choose the account of exactly this number, reloading the ticket once to find it.

    Raises:
        SessionExpiredError: If the reload lands on Fidelity's login page.
        TicketMismatchError: If the ticket doesn't list the account, or shows another
            one after the click.
        BrowserTimeoutError: If the account list never opens.
    """

    async def position() -> int | None:
        for index, option in enumerate(await page.texts(ticket.ACCOUNT_OPTIONS)):
            if ticket.account_number_in(option) == account_number:
                return index
        return None

    async def open_list(*, wait_ms: float) -> int | None:
        await page.browser.click(ticket.ACCOUNT_DROPDOWN)
        return await page.until(position, wait_ms)

    index = await open_list(wait_ms=0)
    if index is None:
        await page.browser.reload_page()
        _page_fetch.check_signed_in(page.browser.url, operation=_PLACE_ORDER)
        index = await open_list(wait_ms=page.element_wait_ms)
    if index is None:
        if not await page.texts(ticket.ACCOUNT_OPTIONS):
            raise BrowserTimeoutError(
                "The trade ticket's account list never opened", operation=_PLACE_ORDER
            )
        raise TicketMismatchError(
            f"Account {mask_account(account_number)} is not in the trade ticket's account list",
            operation=_PLACE_ORDER,
            context={"account_number": account_number, "account_not_found": True},
        )

    await page.browser.click(ticket.nth_match(ticket.ACCOUNT_OPTIONS, index))
    await page.wait_to_show("account", lambda: _read_account_number(page), account_number)


async def _read_account_number(page: _TicketPage) -> str | None:
    return ticket.account_number_in(await page.text(ticket.SELECTED_ACCOUNT))


# --- Symbol and quote ---


class _QuotePanel:
    """Tells a new quote from one that was already showing.

    The panel names no symbol, so only its absence, before or after the symbol is typed,
    proves that what shows later is new.
    """

    def __init__(self, page: _TicketPage):
        self._page = page
        self.was_gone = False

    async def is_showing(self) -> bool:
        showing = await self._page.browser.is_visible(ticket.QUOTE_PANEL)
        self.was_gone = self.was_gone or not showing
        return showing


async def _enter_symbol(
    page: _TicketPage, symbol: str, ask_quote_service: AskQuoteService
) -> Decimal:
    """Enter the symbol and return the last price of its own quote.

    Raises:
        SymbolNotFoundError: If neither the ticket nor the quote service knows the symbol.
        TicketMismatchError: If the quote can't be tied to the symbol, or the ticket
            rejects a symbol that it offered or that the quote service quotes.
        TradingError: If the quote has no price, or the quote service gives no usable
            answer.
        BrowserTimeoutError: If neither a quote nor "Symbol Not Found" appears.
    """
    panel = _QuotePanel(page)
    await panel.is_showing()
    await page.browser.click(ticket.SYMBOL_INPUT)
    await page.browser.fill(ticket.SYMBOL_INPUT, symbol)

    async def is_offered() -> bool | None:
        await panel.is_showing()
        return symbol in await page.texts(ticket.SUGGESTED_SYMBOLS) or None

    await page.until(is_offered, page.short_wait_ms)
    suggested = await page.texts(ticket.SUGGESTED_SYMBOLS)
    offered = symbol in suggested
    if offered:
        await page.browser.click(ticket.symbol_suggestion(symbol))
    elif suggested:
        # The search works and doesn't have the symbol. Enter could pick another one.
        raise await _unaccepted_symbol(symbol, ask_quote_service)
    else:
        await page.browser.press_key("Enter")

    async def is_quoted() -> bool | None:
        """Whether the symbol's own quote shows (True) or "Symbol Not Found" (False)."""
        if await page.browser.is_visible(ticket.SYMBOL_NOT_FOUND):
            return False
        if await panel.is_showing() and panel.was_gone and await _read_symbol(page) == symbol:
            return True
        return None

    quoted = await page.until(is_quoted, page.element_wait_ms)
    if quoted is None:
        if await panel.is_showing():
            raise _mismatch(
                f"The trade ticket's quote can't be tied to {symbol}", "symbol", symbol=symbol
            )
        raise BrowserTimeoutError(
            f"The trade ticket never showed a quote for {symbol}",
            operation=_PLACE_ORDER,
            context={"symbol": symbol},
        )
    if not quoted:
        if offered:
            raise _mismatch(
                f"The trade ticket offered {symbol}, then said it was not found",
                "symbol",
                symbol=symbol,
            )
        raise await _unaccepted_symbol(symbol, ask_quote_service)

    price_text = await page.browser.get_text(ticket.LAST_PRICE)
    price = _finite_number(price_text)
    if price is None:
        raise TradingError(
            f"The trade ticket shows no price for {symbol}",
            operation=_PLACE_ORDER,
            context={"symbol": symbol, "last_price": price_text},
        )
    return price


async def _read_symbol(page: _TicketPage) -> str | None:
    return ticket.selected_symbol_in(await page.text(ticket.SYMBOL_STATUS))


async def _unaccepted_symbol(
    symbol: str, ask_quote_service: AskQuoteService
) -> SymbolNotFoundError | TicketMismatchError:
    """Return the error for a symbol the ticket doesn't accept.

    The ticket sometimes fails to find a real symbol, so it takes the quote service's
    error too to call one unknown.
    """
    error = await ask_quote_service(symbol)
    if error is None:
        return _mismatch(
            f"The trade ticket doesn't accept {symbol}, which Fidelity quotes",
            "symbol",
            symbol=symbol,
        )
    return SymbolNotFoundError(
        f"Fidelity doesn't know the symbol {symbol}",
        symbol=symbol,
        operation=_PLACE_ORDER,
        context={"symbol": symbol, "error_code": error.code, "error_text": error.text},
    )


# --- Quantity and price ---


class _NumberField(NamedTuple):
    name: str
    box: str
    """What is clicked before typing."""
    input: str
    decimals_message: str | None = None
    """Where the ticket says how many decimals the field takes, if it does."""


async def _type_number(page: _TicketPage, field: _NumberField, value: Decimal, text: str) -> None:
    """Type `text`, leave the field and check that it holds `value`."""
    await page.browser.click(field.box)
    await page.browser.fill(field.input, text)
    await page.leave(field.input)
    await _read_number_field(page, field, value)


async def _read_number_field(page: _TicketPage, field: _NumberField, asked: Decimal) -> Decimal:
    """Return the number the field holds, if it is `asked` and the ticket takes it.

    Raises:
        ValidationError: If the ticket shortened the number or marks it invalid.
        TicketMismatchError: If the field holds an unrelated number or can't be read.
    """
    text, mark = await page.value_and_mark(field.input)
    held = _finite_number(text)
    if held is None or mark not in ("true", "false"):
        raise _mismatch(f"The trade ticket's {field.name} can't be read", field.name)
    invalid = mark == "true"
    if held == asked and not invalid:
        return held

    kept_decimals = len(text.strip().partition(".")[2])
    # Fraction, as subtracting Decimals rounds to the context's precision.
    shortened = held != asked and abs(Fraction(held) - Fraction(asked)) < Fraction(
        1, 10**kept_decimals
    )
    if not shortened and not invalid:
        raise _mismatch(f"The trade ticket holds another {field.name}", field.name)

    decimals = kept_decimals if shortened else await _named_decimals(page, field)
    limit = "" if decimals is None else f": it takes at most {decimals} decimal places"
    raise ValidationError(
        f"Fidelity's trade ticket doesn't take this {field.name}{limit}",
        operation=_PLACE_ORDER,
        context={"field": field.name, "max_decimals": decimals},
    )


async def _named_decimals(page: _TicketPage, field: _NumberField) -> int | None:
    """Return how many decimals the ticket's own message says the field takes, if it does."""
    selector = field.decimals_message
    if selector is None:
        return None

    async def named() -> int | None:
        return ticket.decimals_in(" ".join(await page.texts(selector)))

    return await page.until(named, page.short_wait_ms)


def _finite_number(text: str) -> Decimal | None:
    try:
        number = read_number(text, dollar_sign=True)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


# --- Dropdowns ---


async def _choose_option(
    page: _TicketPage, field: str, dropdown: str, options: str, label: str
) -> None:
    """Open a dropdown and click the option whose whole text is `label`.

    Raises:
        TicketMismatchError: If the open list doesn't offer it.
        BrowserTimeoutError: If the list never opens.
    """
    await page.browser.click(dropdown)
    await page.browser.wait_for_selector(options)

    async def position() -> int | None:
        offered = await page.texts(options)
        return offered.index(label) if label in offered else None

    index = await page.until(position, page.short_wait_ms)
    if index is None:
        raise _mismatch(f"The trade ticket doesn't offer the {field} {label}", field)
    await page.browser.click(ticket.nth_match(options, index))


async def _choose_day(page: _TicketPage) -> None:
    """Choose Day even where it already shows, so that no order relies on a default."""
    await _choose_option(
        page,
        "time in force",
        ticket.TIME_IN_FORCE_DROPDOWN,
        ticket.TIME_IN_FORCE_OPTIONS,
        ticket.DAY,
    )
    await page.wait_to_show("time in force", lambda: _read_time_in_force(page), ticket.DAY)


async def _read_time_in_force(page: _TicketPage) -> str:
    return await page.text(ticket.SELECTED_TIME_IN_FORCE)


# --- The two tickets ---


class _Controls(Protocol):
    """What differs between the two tickets Fidelity serves."""

    quantity: _NumberField
    limit_price: _NumberField

    async def choose_action(self, action: OrderAction) -> None: ...
    async def read_action(self) -> OrderAction | None: ...
    async def choose_order_type(self, order_type: OrderType) -> None: ...
    async def read_order_type(self) -> OrderType | None: ...


async def _served_controls(page: _TicketPage) -> _Controls:
    """Return the controls of the ticket Fidelity serves, once its action control shows."""

    async def served() -> _Controls | None:
        if await page.browser.is_visible(ticket.ACTION_BUY):
            return _SegmentedControls(page)
        if await page.browser.is_visible(ticket.OLD_ACTION_DROPDOWN):
            return _DropdownControls(page)
        return None

    controls = await page.until(served, page.element_wait_ms)
    if controls is None:
        raise BrowserTimeoutError(
            "The trade ticket's action control never appeared", operation=_PLACE_ORDER
        )
    return controls


class _SegmentedControls:
    quantity = _NumberField("quantity", ticket.QUANTITY_CONTAINER, ticket.QUANTITY_INPUT)
    limit_price = _NumberField(
        "limit price",
        ticket.LIMIT_PRICE_CONTAINER,
        ticket.LIMIT_PRICE_INPUT,
        ticket.DECIMALS_MESSAGE,
    )
    _ACTIONS: ClassVar = {OrderAction.BUY: ticket.ACTION_BUY, OrderAction.SELL: ticket.ACTION_SELL}
    _ORDER_TYPES: ClassVar = {
        OrderType.MARKET: ticket.ORDER_TYPE_MARKET,
        OrderType.LIMIT: ticket.ORDER_TYPE_LIMIT,
    }

    def __init__(self, page: _TicketPage):
        self._page = page

    async def choose_action(self, action: OrderAction) -> None:
        await self._page.browser.click(self._ACTIONS[action])

    async def read_action(self) -> OrderAction | None:
        return await self._checked(self._ACTIONS)

    async def choose_order_type(self, order_type: OrderType) -> None:
        await self._page.browser.click(self._ORDER_TYPES[order_type])

    async def read_order_type(self) -> OrderType | None:
        return await self._checked(self._ORDER_TYPES)

    async def _checked[T](self, segments: dict[T, str]) -> T | None:
        """Return the choice whose segment is checked; None if none or several are."""
        checked = [
            choice for choice, segment in segments.items() if await self._page.is_checked(segment)
        ]
        return checked[0] if len(checked) == 1 else None


class _DropdownControls:
    quantity = _NumberField("quantity", ticket.OLD_QUANTITY_CONTAINER, ticket.QUANTITY_INPUT)
    limit_price = _NumberField(
        "limit price",
        ticket.OLD_LIMIT_PRICE_LABEL,
        ticket.OLD_LIMIT_PRICE_INPUT,
        ticket.DECIMALS_MESSAGE,
    )

    def __init__(self, page: _TicketPage):
        self._page = page

    async def choose_action(self, action: OrderAction) -> None:
        await _choose_option(
            self._page,
            "action",
            ticket.OLD_ACTION_DROPDOWN,
            ticket.OLD_ACTION_OPTIONS,
            _label(action),
        )

    async def read_action(self) -> OrderAction | None:
        shown = await self._page.text(ticket.OLD_SELECTED_ACTION)
        return next((action for action in OrderAction if _label(action) == shown), None)

    async def choose_order_type(self, order_type: OrderType) -> None:
        await _choose_option(
            self._page,
            "order type",
            ticket.OLD_ORDER_TYPE_DROPDOWN,
            ticket.OLD_ORDER_TYPE_OPTIONS,
            _label(order_type),
        )

    async def read_order_type(self) -> OrderType | None:
        shown = await self._page.text(ticket.OLD_SELECTED_ORDER_TYPE)
        return next((kind for kind in OrderType if _label(kind) == shown), None)


def _label(choice: Enum) -> str:
    """Return the text of a choice's option: "Buy" for OrderAction.BUY."""
    return str(choice.value).title()
