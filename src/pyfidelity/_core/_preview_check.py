"""The check of Fidelity's order preview against what the trade ticket holds."""

import re
from collections.abc import Callable, Iterator
from decimal import Decimal, InvalidOperation
from typing import NamedTuple, cast

from pyfidelity._core._ticket_entry import EnteredOrder
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._pages import preview, ticket
from pyfidelity._redaction import dialog_text_without_numbers, mask_account
from pyfidelity._utils.exception_handlers import browser_operation
from pyfidelity._utils.validators import read_number
from pyfidelity.exceptions import (
    BrowserTimeoutError,
    OrderRejectedError,
    OrderRejection,
    TicketMismatchError,
)
from pyfidelity.models.order import OrderAction, OrderType

_PLACE_ORDER = "place_order"

type PageNode = str | list[PageNode]
"""A text, or an element as the list of the texts and elements in it."""

# Returns each element as a PageNode, with only the texts a user can see. Everything is read in
# one call, so that all fields are of the same moment.
READ_VISIBLE_TEXTS = """elements => {
    const read = element => {
        const visible = element.checkVisibility({ visibilityProperty: true });
        const nodes = [];
        for (const node of element.childNodes) {
            if (node.nodeType === Node.TEXT_NODE) {
                if (visible && node.data.trim()) nodes.push(node.data);
            } else if (node instanceof HTMLElement) {
                nodes.push(read(node));
            }
        }
        return nodes;
    };
    return elements.map(read);
}"""

_LABELS = (
    preview.ACCOUNT_LABEL,
    preview.SYMBOL_LABEL,
    preview.ACTION_LABEL,
    preview.QUANTITY_LABEL,
    preview.ORDER_TYPE_LABEL,
    preview.LIMIT_PRICE_LABEL,
    preview.TIME_IN_FORCE_LABEL,
)
_ACTIONS = {OrderAction.BUY: preview.BUY, OrderAction.SELL: preview.SELL}
_ORDER_TYPES = {OrderType.MARKET: preview.MARKET, OrderType.LIMIT: preview.LIMIT}

_SHARES = re.compile(r"\s+shares?$", re.IGNORECASE)


async def check_preview(browser: AsyncBrowserManager, entered: EnteredOrder) -> None:
    """Open the filled ticket's preview; return only if it matches the order and isn't refused.

    It fails closed: a field that the preview doesn't show, or that can't be told from
    another one, stops the order as a different value does. It never clicks Place Order, so an
    error from it means that nothing was placed. The preview can hold an account's nickname and
    number, so a mismatch names the fields that failed, never what they show.

    Args:
        browser: Browser whose page is the filled trade ticket.
        entered: What the ticket holds.

    Raises:
        OrderRejectedError: If the preview refuses the order or shows a foreign settlement
            fee.
        TicketMismatchError: If the preview never appears, the page shows more than one, or a
            field of it differs from `entered` or can't be read.
        BrowserTimeoutError: If a browser operation times out.
        BrowserError: If a browser operation fails in another way.
    """
    await browser.click(preview.PREVIEW_BUTTON)
    await browser.wait_for_loading()

    never_settled: BrowserTimeoutError | None = None
    try:
        await browser.wait_for_selector(preview.PLACE_ORDER_OR_ERROR)
    except BrowserTimeoutError as e:
        never_settled = e
    else:
        if not await browser.is_visible(preview.ERROR_DIALOG):
            # A notice can render after the button: its time to do so is this wait's pause.
            await browser.wait_for_loading()

    await _stop_if_refused(browser, entered)
    if never_settled:
        raise TicketMismatchError(
            "The order preview never showed a Place Order button or an error",
            operation=_PLACE_ORDER,
        ) from never_settled

    previews = await _read_previews(browser)
    # Again, as the last thing asked of the page: a refusal may have come meanwhile.
    await _stop_if_refused(browser, entered)

    if len(previews) != 1:
        raise TicketMismatchError(
            f"The page shows {len(previews)} order previews instead of one",
            operation=_PLACE_ORDER,
        )
    failures = preview_mismatches(previews[0], entered)
    if failures:
        raise TicketMismatchError(
            "The order preview doesn't match the order: "
            + "; ".join(f"{field} {failure}" for field, failure in failures.items()),
            operation=_PLACE_ORDER,
            context={"fields": list(failures)},
        )


# --- Refusals and warnings ---


class _Refusal(NamedTuple):
    reason: OrderRejection
    shown_by: str
    message: str
    names_symbol: bool = False


# In the order they are looked for.
_REFUSALS = (
    _Refusal(
        OrderRejection.FOREIGN_SETTLEMENT_FEE,
        preview.FOREIGN_SETTLEMENT_FEE,
        "Order stopped: the preview shows a foreign settlement fee",
        names_symbol=True,
    ),
    _Refusal(
        OrderRejection.ACCOUNT_RESTRICTED,
        preview.ACCOUNT_RESTRICTED_ERROR,
        "Fidelity's preview refused the order: account {account} is restricted",
    ),
    _Refusal(
        OrderRejection.INSUFFICIENT_FUNDS,
        preview.INSUFFICIENT_FUNDS_ERROR,
        "Fidelity's preview refused the order: account {account} has insufficient funds",
    ),
    _Refusal(
        OrderRejection.POSITION_NOT_OWNED,
        preview.POSITION_NOT_OWNED_ERROR,
        "Fidelity's preview refused the order: account {account} doesn't own the position",
        names_symbol=True,
    ),
    _Refusal(
        OrderRejection.CONFLICTING_ORDER,
        preview.CONFLICTING_ORDER_ERROR,
        "Fidelity's preview refused the order: account {account} has a conflicting order",
    ),
)


async def _stop_if_refused(browser: AsyncBrowserManager, entered: EnteredOrder) -> None:
    """Raise OrderRejectedError if the page refuses the order or shows the fee notice.

    The error dialog, if it shows, gives the reason whatever the page around it says.
    """
    dialog_shows = await browser.is_visible(preview.ERROR_DIALOG)
    for refusal in _REFUSALS:
        shown_by = preview.in_error_dialog(refusal.shown_by) if dialog_shows else refusal.shown_by
        if await browser.is_visible(shown_by):
            symbol = {"symbol": entered.symbol} if refusal.names_symbol else {}
            raise OrderRejectedError(
                refusal.message.format(account=mask_account(entered.account_number)),
                reason=refusal.reason,
                operation=_PLACE_ORDER,
                context={"account_number": entered.account_number, **symbol},
            )
    if dialog_shows:
        has_message = await browser.is_visible(preview.ERROR_MESSAGE)
        dialog = preview.ERROR_MESSAGE if has_message else preview.ERROR_DIALOG
        message = dialog_text_without_numbers(" ".join((await browser.get_text(dialog)).split()))
        raise OrderRejectedError(
            f"Order error: {message}",
            reason=OrderRejection.OTHER,
            fidelity_message=message,
            operation=_PLACE_ORDER,
        )


# --- The fields ---


@browser_operation("read_preview")
async def _read_previews(browser: AsyncBrowserManager) -> list[PageNode]:
    """Return the visible texts of each order preview the page shows, without waiting."""
    found = await browser.locator(preview.PREVIEW)
    return cast("list[PageNode]", await found.evaluate_all(READ_VISIBLE_TEXTS))


def preview_mismatches(region: PageNode, entered: EnteredOrder) -> dict[str, str]:
    """Return what is wrong with each field of a preview that doesn't confirm `entered`.

    Args:
        region: The preview's visible texts.
        entered: What the ticket holds.

    Returns:
        By label, "differs" or "can't be read"; empty if every field matches.
    """
    matches: dict[str, Callable[[str], bool]] = {
        preview.ACCOUNT_LABEL: lambda shown: _is_account(shown, entered.account_number),
        preview.SYMBOL_LABEL: lambda shown: shown == entered.symbol,
        preview.ACTION_LABEL: lambda shown: shown == _ACTIONS[entered.action],
        preview.QUANTITY_LABEL: lambda shown: _is_number(
            _SHARES.sub("", shown), entered.quantity, dollar_sign=False
        ),
        preview.ORDER_TYPE_LABEL: lambda shown: shown == _ORDER_TYPES[entered.order_type],
        preview.LIMIT_PRICE_LABEL: lambda shown: _is_price(shown, entered.limit_price),
        preview.TIME_IN_FORCE_LABEL: lambda shown: shown == entered.time_in_force,
    }
    failures: dict[str, str] = {}
    for label in _LABELS:
        values = list(values_beside(_is_label(label), region, any_label=_is_label(*_LABELS)))
        may_be_missing = label == preview.LIMIT_PRICE_LABEL and entered.limit_price is None
        readable = None not in values if may_be_missing else bool(values) and all(values)
        if not readable:
            failures[label] = "can't be read"
        elif not all(value is not None and matches[label](value) for value in values):
            failures[label] = "differs"
    return failures


def _is_account(shown: str, account_number: str) -> bool:
    in_parentheses = ticket.account_number_in(shown)
    if in_parentheses is not None:
        return in_parentheses == account_number
    return ticket.account_number_in(f"({shown})") == account_number


def _is_number(shown: str, asked: Decimal, *, dollar_sign: bool) -> bool:
    try:
        return read_number(shown, dollar_sign=dollar_sign) == asked
    except InvalidOperation:
        return False


def _is_price(shown: str, asked: Decimal | None) -> bool:
    if asked is None:
        return shown in ("", preview.NO_VALUE)
    return _is_number(shown, asked, dollar_sign=True)


def text_of(node: PageNode) -> str:
    """Return a node's whole text, its white space collapsed."""
    if isinstance(node, str):
        return " ".join(node.split())
    return " ".join(text for text in map(text_of, node) if text)


def _is_label(*labels: str) -> Callable[[PageNode], bool]:
    return lambda node: text_of(node) in labels


def values_beside(
    label: Callable[[PageNode], bool],
    element: PageNode,
    *,
    any_label: Callable[[PageNode], bool],
) -> Iterator[str | None]:
    """Yield the value beside each label in an element that holds more text than it.

    The value is the rest of the text in the smallest element that holds the label and any
    other text. It is "" where the label stands alone beside an empty element, and None where
    the rest of the text holds a label too, so that whose value it is can't be told.

    Args:
        label: Whether a node is the label looked for.
        element: The visible texts to look in.
        any_label: Whether a node is the label of any field.
    """
    if isinstance(element, str):
        return
    for index, node in enumerate(element):
        if not label(node):
            yield from values_beside(label, node, any_label=any_label)
            continue
        rest: list[PageNode] = [*element[:index], *element[index + 1 :]]
        if not any(_holds(any_label, other) for other in rest):
            yield text_of(rest)
        elif _has_an_empty_element(node):
            yield ""
        else:
            yield None


def _holds(label: Callable[[PageNode], bool], node: PageNode) -> bool:
    if label(node):
        return True
    return not isinstance(node, str) and any(_holds(label, child) for child in node)


def _has_an_empty_element(node: PageNode) -> bool:
    return not isinstance(node, str) and any(
        not isinstance(child, str) and (not text_of(child) or _has_an_empty_element(child))
        for child in node
    )
