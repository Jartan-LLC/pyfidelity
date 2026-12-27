"""Trading module for Fidelity API.

Handles order placement, order management, and trading operations.
"""

import asyncio
import dataclasses
import json
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import cast

from pyfidelity._core import _page_fetch
from pyfidelity._core._confirmation import read_confirmation_number
from pyfidelity._core._preview_check import check_preview
from pyfidelity._core._ticket_entry import EnteredOrder, QuoteError, enter_order
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._pages import preview, session, ticket
from pyfidelity._settings import DEFAULT_ELEMENT_TIMEOUT_MS, DEFAULT_PAGE_LOAD_TIMEOUT_MS
from pyfidelity._utils._json_values import at_least_two_places, object_or_empty
from pyfidelity._utils.exception_handlers import trading_operation
from pyfidelity._utils.logging import get_logger
from pyfidelity._utils.validators import (
    validate_account_number,
    validate_price,
    validate_quantity,
    validate_symbol,
)
from pyfidelity.exceptions import (
    OrderMayBePlacedError,
    TradingError,
    TradingPageChangedError,
    ValidationError,
)
from pyfidelity.models.order import Order, OrderOutcome, OrderResult, OrderType

logger = get_logger(__name__)

_CONFIRMATION_TIMEOUT_MS = 45000

_GET_CURRENT_PRICE = "get_current_price"

# The token as the trade ticket's container fragment sets it: CSURF_TOKEN: '<token>'
_CSURF_TOKEN = re.compile(r"CSURF_TOKEN\s*:\s*['\"]([^'\"]+)['\"]")


def _parse_price(text: str) -> Decimal:
    """Parse a price as Fidelity writes it, with or without "$" and ",".

    >>> _parse_price("$1,234.5678")
    Decimal('1234.5678')

    Raises:
        InvalidOperation: If what remains is not a number.
    """
    return Decimal(text.replace("$", "").replace(",", "").strip())


def _error_in(quote: dict[str, object], symbol: str) -> QuoteError | None:
    """Return the error Fidelity's quote response holds, or None if it holds a quote.

    Raises:
        TradingPageChangedError: If the response has no STATUS.ERROR_CODE.
    """
    status = object_or_empty(quote.get("STATUS"))
    error_code = status.get("ERROR_CODE")
    if error_code is None:
        raise TradingPageChangedError(
            "Fidelity's quote response has no STATUS.ERROR_CODE",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol},
        )
    return None if error_code == "0" else QuoteError(error_code, status.get("ERROR_TEXT"))


def _quote_data(quote: dict[str, object], symbol: str) -> dict[str, object]:
    """Return the QUOTE_DATA of a quote response without an error, if it is for `symbol`.

    Args:
        quote: The parsed response.
        symbol: The symbol requested.

    Returns:
        QUOTE_DATA.

    Raises:
        TradingPageChangedError: If the response has no SYMBOL or QUOTE_DATA.
        TradingError: If the quote is for another symbol.
    """
    quoted_symbol = quote.get("SYMBOL")
    if quoted_symbol is None:
        raise TradingPageChangedError(
            "Fidelity's quote response has no SYMBOL",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol},
        )
    if quoted_symbol != symbol:
        raise TradingError(
            f"Fidelity returned a quote for {quoted_symbol!r}",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol, "quoted_symbol": quoted_symbol},
        )
    quote_data = quote.get("QUOTE_DATA")
    if not isinstance(quote_data, dict):
        raise TradingPageChangedError(
            "Fidelity's quote response has no QUOTE_DATA",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol},
        )
    return cast("dict[str, object]", quote_data)


def _last_price(quote_data: dict[str, object], symbol: str) -> Decimal:
    """Read the last price from the QUOTE_DATA _quote_data() returns.

    Args:
        quote_data: The quote's QUOTE_DATA.
        symbol: The symbol requested, for the error.

    Returns:
        The last price as a finite Decimal with at least two decimal places.

    Raises:
        TradingPageChangedError: If the quote has no LAST_PRICE.
        TradingError: If LAST_PRICE is not a finite price. Fidelity may have none
            for the symbol.
    """
    if "LAST_PRICE" not in quote_data:
        raise TradingPageChangedError(
            "Fidelity's quote has no LAST_PRICE",
            operation=_GET_CURRENT_PRICE,
            context={"symbol": symbol},
        )
    last_price = quote_data["LAST_PRICE"]
    if isinstance(last_price, str):
        try:
            price = _parse_price(last_price)
        except InvalidOperation:
            pass
        else:
            if price.is_finite():
                return at_least_two_places(price)
    raise TradingError(
        f"Fidelity's quote has no last price: {last_price!r}",
        operation=_GET_CURRENT_PRICE,
        context={"symbol": symbol, "last_price": last_price},
    )


class AsyncTradingModule:
    """Async trading module for Fidelity trading operations.

    Handles order placement, order validation, price quotes, and trading
    execution, for market and limit orders.

    Args:
        browser_manager: AsyncBrowserManager instance for browser operations.

    Attributes:
        browser: Browser manager for trading page interactions

    Example:
        ::

            trading = AsyncTradingModule(browser_manager)
            order = Order(
                account_number="Z12345678",
                symbol="AAPL",
                quantity=Decimal(10),
                action=OrderAction.BUY,
                order_type=OrderType.MARKET,
            )
            result = await trading.place_order(order)
    """

    def __init__(self, browser_manager: AsyncBrowserManager):
        """Initialize the trading module.

        Args:
            browser_manager: AsyncBrowserManager instance for browser operations.
        """
        self.browser = browser_manager

    @trading_operation("place_order")
    async def place_order(self, order: Order) -> OrderResult:
        """Place a trading order with comprehensive validation and execution.

        Handles complete order placement flow including validation, account selection,
        symbol lookup, order type configuration, preview validation, and execution.
        A dry order stops after the preview. All are Day orders. `order` is never changed.

        Args:
            order: Order object containing all order parameters including account,
                  symbol, quantity, action, type, and optional configurations.

        Returns:
            What was done, with `order` as its `request` and apart from it what went on
            the trade ticket. Its `confirmation_number` is None for a dry order, and for
            a placed one if the page showed no number that can be told for certain.

        Raises:
            ValidationError: If an order parameter is invalid, a limit order has no
                limit price, a market order has a `limit_price`, a market order is for
                a stock under $1.00, or Fidelity's trade ticket doesn't take the
                quantity or the limit price, for example for its decimals.
            SessionExpiredError: If Fidelity ended the session before the order was
                submitted; nothing was placed.
            OrderRejectedError: If Fidelity's preview refuses the order or shows a
                foreign settlement fee.
            SymbolNotFoundError: If Fidelity doesn't know the symbol.
            TicketMismatchError: If the trade ticket doesn't list the account, or
                the ticket or its preview, for a dry order too, differs from the
                order, doesn't show one of its fields or never appears. Nothing was
                placed.
            TradingError: If Fidelity shows no price for the symbol, or placing the
                order fails in another way. Nothing was placed.
            BrowserError: If browser operations fail; BrowserTimeoutError when one
                times out or something never appears on the page. Nothing was placed.
            OrderMayBePlacedError: If anything fails from the click on Place Order on,
                with `dry=False`. The order may have been placed: check the account's
                orders before placing it again, and don't retry automatically.
            asyncio.CancelledError: If the call is cancelled, as by a timeout of the
                caller's own. From the click on Place Order on, that may leave a placed
                order, and a WARNING is logged: check the account's orders before
                placing it again.
        """
        checked = self._validate_order_request(order)

        # Ends before the Place Order click: see reports_expired_session()
        with _page_fetch.reports_expired_session(self.browser, operation="place_order"):
            # Navigate to summary page
            await self.browser.goto(session.SUMMARY_URL)
            _page_fetch.check_signed_in(self.browser.url, operation="place_order")

            # Navigate to trading page
            await self.browser.goto(ticket.TRADE_URL)
            _page_fetch.check_signed_in(self.browser.url, operation="place_order")

            entered = await enter_order(self.browser, checked, self._quote_error)

            await check_preview(self.browser, entered)

        if not checked.dry:
            return await self._execute_order(order, entered)

        return OrderResult(
            request=order,
            outcome=OrderOutcome.PREVIEWED,
            entered_order_type=entered.order_type,
            entered_limit_price=entered.limit_price,
            placed_at=None,
            confirmation_number=None,
        )

    def _validate_order_request(self, order: Order) -> Order:
        """Check an order's values and put them in the form the trade ticket takes.

        Args:
            order: The order as asked. It isn't changed.

        Returns:
            A copy with the account number, symbol, quantity and, for a limit order, limit
            price normalized.

        Raises:
            ValidationError: If a value is invalid, a limit order has no price, or a
                market order has one.
        """
        account_number = validate_account_number(order.account_number)
        symbol = validate_symbol(order.symbol)
        quantity = validate_quantity(order.quantity)

        # Validate dry at runtime too: a truthy non-bool (e.g. "false") must not
        # reach a live order.
        if not isinstance(order.dry, bool):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(f"Invalid dry: {order.dry}")

        limit_price = order.limit_price
        if order.order_type == OrderType.LIMIT:
            # is_zero(), as comparing a signaling NaN with 0 raises InvalidOperation.
            if limit_price is None or limit_price.is_zero():
                raise ValidationError(
                    "Invalid order: limit_price must be set for limit orders",
                    operation="validate_order_request",
                )
            limit_price = validate_price(limit_price)
        elif limit_price is not None:
            raise ValidationError(
                "Invalid order: a market order takes no limit_price; "
                "use a limit order or leave the price out",
                operation="validate_order_request",
            )

        return dataclasses.replace(
            order,
            account_number=account_number,
            symbol=symbol,
            quantity=quantity,
            limit_price=limit_price,
        )

    async def _execute_order(self, order: Order, entered: EnteredOrder) -> OrderResult:
        """Click Place Order, once, and wait for Fidelity's confirmation.

        Nothing else clicks it. From the click on, the order may exist whatever fails.

        Args:
            order: The live order as asked.
            entered: What the ticket holds, just confirmed by its preview.

        Raises:
            ValidationError: If `order` isn't live. Nothing was clicked.
            OrderMayBePlacedError: If anything fails from the click on.
            asyncio.CancelledError: If the call is cancelled; from the click on, a WARNING
                is logged first.
        """
        if order.dry is not False:
            raise ValidationError(
                "Only an order with dry=False can be placed", operation="place_order"
            )
        order_details = order.to_safe_dict()

        # A wait cut short from here on would report an order Fidelity received as
        # unconfirmed, so the caller's timeouts can lengthen these waits but not shorten them.
        settings = self.browser.settings
        page_load_timeout_ms = max(settings.page_load_timeout_ms, DEFAULT_PAGE_LOAD_TIMEOUT_MS)
        element_timeout_ms = max(settings.element_timeout_ms, DEFAULT_ELEMENT_TIMEOUT_MS)

        try:
            try:
                await self.browser.click(
                    preview.VISIBLE_PLACE_ORDER_BUTTON, timeout_ms=element_timeout_ms
                )
                await self.browser.wait_for_loading(
                    timeout_ms=page_load_timeout_ms, spinner_timeout_ms=element_timeout_ms
                )
                await self.browser.wait_for_selector(
                    preview.SUCCESS_MESSAGE, timeout_ms=_CONFIRMATION_TIMEOUT_MS
                )
            except Exception as failure:
                raise OrderMayBePlacedError(
                    "The order may have been placed: check the account's orders before placing "
                    "it again, and don't retry automatically",
                    order_details=order_details,
                    confirmation_number=await read_confirmation_number(
                        self.browser, entered.account_number, timeout_ms=element_timeout_ms
                    ),
                    operation="place_order",
                    context={"order": order_details},
                ) from failure

            placed_at = datetime.now(UTC)
            confirmation_number = await read_confirmation_number(
                self.browser, entered.account_number, timeout_ms=element_timeout_ms
            )
        except asyncio.CancelledError:
            logger.warning(
                "place_order() was cancelled after the Place Order click: the order may have "
                "been placed",
                extra={"context": {"order": order_details}},
            )
            raise

        return OrderResult(
            request=order,
            outcome=OrderOutcome.PLACED,
            entered_order_type=entered.order_type,
            entered_limit_price=entered.limit_price,
            placed_at=placed_at,
            confirmation_number=confirmation_number,
        )

    async def _quote_token(self, symbol: str) -> str:
        """Fetch the CSRF token the trade ticket's quote request needs.

        Args:
            symbol: Symbol being quoted, for the error.

        Returns:
            The token from the trade ticket's container fragment.

        Raises:
            SessionExpiredError: If Fidelity sends the request to its login page.
            TradingPageChangedError: If the fragment holds no token.
            TradingError: If Fidelity answers with an HTTP error.
            BrowserError: If the request fails in the browser;
                BrowserTimeoutError when it times out.
        """
        response = await _page_fetch.fetch(
            self.browser, ticket.TRADE_CONTAINER_URL, headers={"accept": "*/*"}
        )
        _page_fetch.check_ok(response, error_class=TradingError, operation=_GET_CURRENT_PRICE)
        match = _CSURF_TOKEN.search(response.text)
        if not match:
            raise TradingPageChangedError(
                "The trade ticket's container has no CSURF_TOKEN",
                operation=_GET_CURRENT_PRICE,
                context={"symbol": symbol, "url": response.url, "csrf_token_missing": True},
            )
        return match.group(1)

    async def _ask_for_quote(self, symbol: str) -> dict[str, object]:
        """Ask Fidelity's quote service for a symbol, from the page the browser is on.

        Args:
            symbol: Symbol to quote, normalized.

        Returns:
            The parsed response, which may hold an error instead of a quote.

        Raises:
            SessionExpiredError: If Fidelity sends a request to its login page.
            TradingPageChangedError: If the trade ticket's container holds no CSRF token.
            TradingError: If Fidelity answers with an HTTP error or a body that isn't JSON.
            BrowserError: If a request fails in the browser; BrowserTimeoutError when it
                times out.
        """
        token = await self._quote_token(symbol)
        response = await _page_fetch.fetch(
            self.browser,
            ticket.TRADE_QUOTE_URL,
            headers={
                "accept": "application/json",
                "content-type": "application/json",
                "x-csrf-token": token,
            },
            body=json.dumps({"symbols": symbol}),
        )
        return object_or_empty(
            _page_fetch.read_json(response, error_class=TradingError, operation=_GET_CURRENT_PRICE)
        )

    async def _quote_error(self, symbol: str) -> QuoteError | None:
        """Return the quote service's error for a symbol, or None if it quotes the symbol.

        A quote counts whatever its price is.

        Raises:
            FidelityAPIError: As get_current_price() does, if the answer is neither an
                error code nor a quote for the symbol.
        """
        quote = await self._ask_for_quote(symbol)
        error = _error_in(quote, symbol)
        if error is None:
            _quote_data(quote, symbol)
        return error

    @trading_operation(_GET_CURRENT_PRICE)
    async def get_current_price(self, symbol: str) -> Decimal:
        """Get current stock price for given symbol.

        Asks Fidelity's quote service, as the trade ticket does, without
        opening the ticket or selecting an account.

        Args:
            symbol: Stock ticker symbol to quote.

        Returns:
            Current stock price as Decimal, with at least two decimal places.

        Raises:
            ValidationError: If the symbol is invalid.
            SessionExpiredError: If Fidelity sends the summary page it opens,
                or a request for the quote, to its login page.
            TradingPageChangedError: If the trade ticket holds no CSRF token, or
                the quote lacks a field pyfidelity reads.
            TradingError: If Fidelity returns an error, a quote for another
                symbol or no last price, or answers with an HTTP error or a body
                that is not JSON.
            BrowserError: If browser operations fail; BrowserTimeoutError when
                one times out.
        """
        symbol = validate_symbol(symbol)

        if not _page_fetch.same_origin(self.browser.url, ticket.TRADE_QUOTE_URL):
            await self.browser.goto(session.SUMMARY_URL)
            _page_fetch.check_signed_in(self.browser.url, operation=_GET_CURRENT_PRICE)

        quote = await self._ask_for_quote(symbol)
        error = _error_in(quote, symbol)
        if error is not None:
            raise TradingError(
                f"Fidelity returned no quote: {error.text}",
                operation=_GET_CURRENT_PRICE,
                context={"symbol": symbol, "error_code": error.code, "error_text": error.text},
            )
        return _last_price(_quote_data(quote, symbol), symbol)
