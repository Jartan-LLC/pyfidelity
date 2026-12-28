"""
Tests for the enhanced exception handling system.

Verifies that exceptions are properly wrapped, context is preserved,
and traceback chains are maintained.
"""

import asyncio
import copy
import inspect
import json
import logging
import pickle
import traceback
from collections.abc import Awaitable, Callable, Generator
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

import pyfidelity
import pyfidelity.exceptions
from pyfidelity import FidelityAsyncClient
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._pages import session
from pyfidelity._settings import ClientSettings
from pyfidelity._utils.exception_handlers import (
    account_operation,
    auth_operation,
    browser_operation,
    trading_operation,
    wrap_exceptions,
)
from pyfidelity.exceptions import (
    AccountError,
    AccountPageChangedError,
    AppNotificationFailedError,
    AppNotificationRequiredError,
    AuthenticationError,
    BrowserError,
    BrowserTimeoutError,
    FidelityAPIError,
    InvalidCredentialsError,
    LoginPageChangedError,
    OrderMayBePlacedError,
    OrderRejectedError,
    OrderRejection,
    PageChangedError,
    RateLimitedError,
    SessionExpiredError,
    SessionStateError,
    SMSCodeRequiredError,
    SymbolNotFoundError,
    TicketMismatchError,
    TOTPCodeRequiredError,
    TradingError,
    TradingPageChangedError,
    TwoFactorCodeRejectedError,
    TwoFactorRequiredError,
    ValidationError,
)
from pyfidelity.models.order import Order, OrderAction, OrderType
from tests.leak_check import planted
from tests.leak_check.inspector import captured_records, search_raised

# Every exception class's parents, as the error contract (#152) gives them.
PARENTS: dict[type[Exception], set[type[Exception]]] = {
    FidelityAPIError: {Exception},
    AuthenticationError: {FidelityAPIError},
    SessionExpiredError: {AuthenticationError},
    SessionStateError: {AuthenticationError},
    InvalidCredentialsError: {AuthenticationError},
    RateLimitedError: {AuthenticationError},
    TwoFactorRequiredError: {AuthenticationError},
    SMSCodeRequiredError: {TwoFactorRequiredError},
    TOTPCodeRequiredError: {TwoFactorRequiredError},
    AppNotificationRequiredError: {TwoFactorRequiredError},
    AppNotificationFailedError: {TwoFactorRequiredError},
    TwoFactorCodeRejectedError: {TwoFactorRequiredError},
    AccountError: {FidelityAPIError},
    TradingError: {FidelityAPIError},
    OrderRejectedError: {TradingError},
    TicketMismatchError: {TradingError},
    SymbolNotFoundError: {TradingError},
    OrderMayBePlacedError: {FidelityAPIError},
    PageChangedError: {FidelityAPIError},
    LoginPageChangedError: {PageChangedError, AuthenticationError},
    AccountPageChangedError: {PageChangedError, AccountError},
    TradingPageChangedError: {PageChangedError, TradingError},
    ValidationError: {FidelityAPIError},
    BrowserError: {FidelityAPIError},
    BrowserTimeoutError: {BrowserError},
}

ACCOUNT = "Z12345678"


class TestExceptionClasses:
    """Test the exception classes: their parents, attributes and text."""

    def test_every_class_has_the_contracts_parents(self):
        defined = {
            value
            for value in vars(pyfidelity.exceptions).values()
            if inspect.isclass(value) and issubclass(value, FidelityAPIError)
        }

        assert {cls: set(cls.__bases__) for cls in defined} == PARENTS
        assert not issubclass(ValidationError, ValueError)

    def test_base_exception_context(self):
        """Test that base exception properly stores context."""
        context = {"key": "value", "number": 42}
        exc = FidelityAPIError("Test error", operation="test_op", context=context)

        assert exc.message == "Test error"
        assert exc.operation == "test_op"
        assert exc.context == context
        assert exc.timestamp is not None

    @pytest.mark.parametrize("error_class", PARENTS, ids=lambda cls: cls.__name__)
    def test_a_message_alone_builds_the_exception(self, error_class: type[FidelityAPIError]):
        """The typed attributes have their defaults, and every other class adds none."""
        typed: dict[type[Exception], dict[str, object]] = {
            OrderRejectedError: {"reason": OrderRejection.OTHER, "fidelity_message": None},
            SymbolNotFoundError: {"symbol": None},
            OrderMayBePlacedError: {"order_details": {}, "confirmation_number": None},
        }

        attributes = vars(error_class("It failed"))

        assert str(error_class("It failed")) == "It failed"
        assert attributes.pop("timestamp") is not None
        assert attributes == {
            "message": "It failed",
            "operation": None,
            "context": {},
            **typed.get(error_class, {}),
        }

    @pytest.mark.parametrize(
        "error",
        [
            OrderRejectedError(
                "It failed",
                reason=OrderRejection.CONFLICTING_ORDER,
                fidelity_message="(011999) A conflicting order exists",
            ),
            SymbolNotFoundError("It failed", symbol="ZZZZZ"),
            OrderMayBePlacedError(
                "It failed", order_details={"symbol": "NOK"}, confirmation_number="C1"
            ),
        ],
        ids=lambda error: type(error).__name__,
    )
    def test_typed_attributes_survive_copying_and_pickling(self, error: FidelityAPIError):
        for copied in (copy.copy(error), pickle.loads(pickle.dumps(error))):  # noqa: S301 - own data
            assert type(copied) is type(error)
            assert vars(copied) == vars(error)

    def test_order_errors_clean_their_attributes(self):
        rejected = OrderRejectedError("Refused", fidelity_message=f"(011999) {ACCOUNT} has $5.00")
        ambiguous = OrderMayBePlacedError(
            "Unconfirmed", order_details={"account_number": ACCOUNT, "symbol": "NOK"}
        )

        assert rejected.fidelity_message == "(011999) # has #"
        assert ambiguous.order_details == {"account_number": "***5678", "symbol": "NOK"}

    def test_ambiguous_order_errors_share_no_dictionary(self):
        details: dict[str, object] = {"symbol": "NOK"}
        first = OrderMayBePlacedError("Unconfirmed")
        first.order_details["symbol"] = "AAPL"
        given = OrderMayBePlacedError("Unconfirmed", order_details=details)
        given.order_details["symbol"] = "AAPL"

        assert OrderMayBePlacedError("Unconfirmed").order_details == {}
        assert details == {"symbol": "NOK"}

    @pytest.mark.parametrize("name", ["NetworkError", "ConfigurationError"])
    def test_classes_nothing_raised_are_gone(self, name: str):
        assert not hasattr(pyfidelity, name)
        assert not hasattr(pyfidelity.exceptions, name)

    @pytest.mark.parametrize(
        "name",
        [
            "requires_2fa",
            "twofa_type",
            "original_exception",
            "get_exception_chain",
            "add_context",
            "decorator_wrapped",
        ],
    )
    def test_internal_and_redundant_attributes_are_gone(self, name: str):
        assert not hasattr(SMSCodeRequiredError(), name)

    def test_browser_error_formatting(self):
        """Test BrowserError __str__ formatting."""
        exc = BrowserTimeoutError(
            "Click failed",
            operation="click",
            context={
                "url": "https://example.com",
                "target_url": "https://example.com/next",
                "selector": "#submit",
                "playwright_error": "TimeoutError",
            },
        )

        assert str(exc) == (
            "Click failed (URL: https://example.com) (Target URL: https://example.com/next)"
            " (Selector: #submit) (Playwright: TimeoutError)"
        )

    @pytest.mark.parametrize(
        ("error_class", "context", "text"),
        [
            (AccountError, {"account_number": ACCOUNT}, "It failed (Account: ***5678)"),
            (AccountPageChangedError, {"account_number": ACCOUNT}, "It failed (Account: ***5678)"),
            (TradingError, {"symbol": "AAPL"}, "It failed (Symbol: AAPL)"),
            (TradingPageChangedError, {"symbol": "AAPL"}, "It failed (Symbol: AAPL)"),
        ],
    )
    def test_account_and_trading_errors_name_their_subject(
        self, error_class: type[FidelityAPIError], context: dict[str, str], text: str
    ):
        assert str(error_class("It failed", context=context)) == text


class TestOrderSanitization:
    """Test the Order model's to_safe_dict method."""

    def test_order_to_safe_dict(self):
        """Test that Order.to_safe_dict properly sanitizes data."""
        order = Order(
            account_number="123456789012",
            symbol="AAPL",
            quantity=Decimal("10.5"),
            action=OrderAction.BUY,
            order_type=OrderType.LIMIT,
            limit_price=Decimal("150.25"),
            dry=False,
        )

        assert order.to_safe_dict() == {
            "symbol": "AAPL",
            "quantity": "10.5",
            "action": "buy",
            "order_type": "limit",
            "account_suffix": "***9012",
            "dry": False,
            "limit_price": "150.25",
        }

    @pytest.mark.parametrize("action", OrderAction)
    @pytest.mark.parametrize("order_type", OrderType)
    @pytest.mark.parametrize(
        ("limit_price", "shown_price"),
        [
            (None, None),
            (Decimal("0.0500"), "0.0500"),
            (Decimal(0), "0"),
            (Decimal("NaN"), "NaN"),
            (Decimal("sNaN"), "sNaN"),
        ],
        ids=str,
    )
    @pytest.mark.parametrize("quantity", ["1", "0", "NaN", "Infinity"])
    def test_every_order_that_can_be_built_has_a_safe_dict(
        self,
        action: OrderAction,
        order_type: OrderType,
        limit_price: Decimal | None,
        shown_price: str | None,
        quantity: str,
    ):
        order = Order(
            account_number="Z12345678",
            symbol="AAPL",
            quantity=Decimal(quantity),
            action=action,
            order_type=order_type,
            limit_price=limit_price,
        )

        assert order.to_safe_dict() == {
            "symbol": "AAPL",
            "quantity": quantity,
            "action": {OrderAction.BUY: "buy", OrderAction.SELL: "sell"}[action],
            "order_type": {OrderType.MARKET: "market", OrderType.LIMIT: "limit"}[order_type],
            "account_suffix": "***5678",
            "dry": True,
            "limit_price": shown_price,
        }

    @pytest.mark.parametrize("account_number", [12345678, ["Z12345678"], None], ids=repr)
    def test_an_account_number_that_is_no_string_is_left_out(self, account_number: Any):
        """The type check covers four fields, and the account number isn't one of them."""
        order = Order(
            account_number=account_number,
            symbol="AAPL",
            quantity=Decimal(1),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
        )

        assert order.to_safe_dict() == {
            "symbol": "AAPL",
            "quantity": "1",
            "action": "buy",
            "order_type": "market",
            "account_suffix": None,
            "dry": True,
            "limit_price": None,
        }

    def test_order_to_safe_dict_short_account(self):
        """Test to_safe_dict with short account number."""
        order = Order(
            account_number="123",
            symbol="AAPL",
            quantity=Decimal(1),
            action=OrderAction.SELL,
            order_type=OrderType.MARKET,
        )

        safe_dict = order.to_safe_dict()

        # Should show full account if 4 chars or less
        assert safe_dict["account_suffix"] == "123"


class AuthQuoter:
    @auth_operation("quote")
    async def quote(self, symbol: str) -> None:
        raise RuntimeError("page crashed")


class TradeQuoter:
    @trading_operation("quote")
    async def quote(self, symbol: str) -> None:
        raise RuntimeError("page crashed")


class AccountQuoter:
    @account_operation("quote")
    async def quote(self, symbol: str) -> None:
        raise RuntimeError("page crashed")


class WrappedQuoter:
    @wrap_exceptions(TradingError, "quote")
    async def quote(self, symbol: str) -> None:
        raise RuntimeError("page crashed")


# A context key that is also a LogRecord attribute (module, name, msg, ...) must not stop the
# failure from being logged and raised as a pyfidelity error.
class AuthModuleReader:
    @auth_operation("read")
    async def read(self, module: str) -> None:
        raise RuntimeError("page crashed")


class TradeModuleReader:
    @trading_operation("read")
    async def read(self, module: str) -> None:
        raise RuntimeError("page crashed")


class AccountModuleReader:
    @account_operation("read")
    async def read(self, module: str) -> None:
        raise RuntimeError("page crashed")


class TestExceptionWrapping:
    """Test that external exceptions are properly wrapped."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("owner", "error_class"),
        [
            (AuthQuoter, AuthenticationError),
            (TradeQuoter, TradingError),
            (AccountQuoter, AccountError),
        ],
    )
    async def test_wrapped_failure_context_holds_the_first_argument(
        self,
        owner: type[AuthQuoter | TradeQuoter | AccountQuoter],
        error_class: type[FidelityAPIError],
    ):
        with pytest.raises(error_class) as exc_info:
            await owner().quote("AAPL")

        assert exc_info.value.context == {"symbol": "AAPL", "operation": "quote"}

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("owner", "error_class"),
        [
            (AuthModuleReader, AuthenticationError),
            (TradeModuleReader, TradingError),
            (AccountModuleReader, AccountError),
        ],
    )
    async def test_parameter_named_like_a_record_attribute_is_logged_and_wrapped(
        self,
        owner: type[AuthModuleReader | TradeModuleReader | AccountModuleReader],
        error_class: type[FidelityAPIError],
        caplog: pytest.LogCaptureFixture,
    ):
        with caplog.at_level(logging.ERROR), pytest.raises(error_class) as exc_info:
            await owner().read("positions")

        assert exc_info.value.context == {"module": "positions", "operation": "read"}
        (record,) = caplog.records
        assert record.__dict__["context"] == {"module": "positions", "operation": "read"}

    @pytest.mark.asyncio
    async def test_wrap_exceptions_failure_context_holds_the_first_argument(self):
        with pytest.raises(TradingError) as exc_info:
            await WrappedQuoter().quote("AAPL")

        assert exc_info.value.context == {"symbol": "AAPL"}

    @pytest.mark.trading
    @pytest.mark.asyncio
    async def test_failed_order_context_holds_the_orders_safe_dict(self):
        browser = Mock(
            url=session.SUMMARY_URL, goto=AsyncMock(side_effect=RuntimeError("page crashed"))
        )
        order = Order(
            account_number="Z12345678",
            symbol="AAPL",
            quantity=Decimal(1),
            action=OrderAction.BUY,
            order_type=OrderType.MARKET,
        )

        with pytest.raises(TradingError) as exc_info:
            await AsyncTradingModule(browser).place_order(order)

        assert exc_info.value.context == {
            "order": order.to_safe_dict(),
            "operation": "place_order",
        }

    @pytest.mark.asyncio
    async def test_playwright_timeout_wrapped(self):
        """A Playwright timeout is a BrowserTimeoutError."""
        browser = AsyncBrowserManager(ClientSettings())

        # Mock the page to raise Playwright TimeoutError
        with patch.object(browser, "page") as mock_page:
            mock_page.goto = AsyncMock(side_effect=PlaywrightTimeoutError("Timeout"))
            mock_page.url = "https://example.com"

            with pytest.raises(BrowserTimeoutError) as exc_info:
                await browser.goto("https://example.com")

            # Check that the exception was properly wrapped
            assert exc_info.value.operation == "goto"
            assert exc_info.value.context["url"] == "https://example.com"
            assert isinstance(exc_info.value.__cause__, PlaywrightTimeoutError)

    @pytest.mark.asyncio
    async def test_playwright_error_wrapped(self):
        """Any other Playwright error is a plain BrowserError."""
        browser = AsyncBrowserManager(ClientSettings())

        # Mock the page to raise Playwright Error
        with patch.object(browser, "page") as mock_page:
            mock_page.click = AsyncMock(side_effect=PlaywrightError("Element not found"))
            mock_page.url = "https://example.com"

            with pytest.raises(BrowserError) as exc_info:
                await browser.click("#button")

            # Check that the exception was properly wrapped
            assert type(exc_info.value) is BrowserError
            assert exc_info.value.operation == "click"
            assert exc_info.value.context["selector"] == "#button"
            assert exc_info.value.context["url"] == "https://example.com"
            assert isinstance(exc_info.value.__cause__, PlaywrightError)

    @pytest.mark.asyncio
    async def test_selector_passed_by_keyword_is_in_context(self):
        browser = AsyncBrowserManager(ClientSettings())

        with patch.object(browser, "page") as mock_page:
            mock_page.click = AsyncMock(side_effect=PlaywrightError("Element not found"))
            mock_page.url = "https://example.com"

            with pytest.raises(BrowserError) as exc_info:
                await browser.click(selector="#button")

            assert exc_info.value.context["selector"] == "#button"

    @pytest.mark.asyncio
    async def test_browser_not_initialized_error(self):
        """Test that browser operations fail properly when not initialized."""
        browser = AsyncBrowserManager(ClientSettings())
        # Don't call start(), so browser is not initialized

        with pytest.raises(BrowserError) as exc_info:
            await browser.goto("https://example.com")

        assert exc_info.value.context["not_initialized"] is True
        assert exc_info.value.operation == "goto"

    @pytest.mark.asyncio
    async def test_already_wrapped_exception_not_rewrapped(self):
        """Test that already wrapped exceptions are not wrapped again."""
        browser = AsyncBrowserManager(ClientSettings())

        # Create a BrowserError
        browser_error = BrowserError("Already wrapped", operation="test", context={"test": True})

        # Mock the page to raise our BrowserError
        with patch.object(browser, "page") as mock_page:
            mock_page.click = AsyncMock(side_effect=browser_error)
            mock_page.url = "https://example.com"

            with pytest.raises(BrowserError) as exc_info:
                await browser.click("#button")

            # Should be the same exception, not wrapped again
            assert exc_info.value == browser_error
            assert exc_info.value.operation == "test"  # Original operation preserved
            assert exc_info.value.context["test"] is True


# --- Cleaning foreign exceptions ---

type Step = Callable[[], Awaitable[object]]

BOUNDARIES: dict[str, tuple[Callable[..., Any], type[FidelityAPIError]]] = {
    "any": (wrap_exceptions(TradingError, "run"), TradingError),
    "browser": (browser_operation("run"), BrowserError),
    "auth": (auth_operation("run"), AuthenticationError),
    "trading": (trading_operation("run"), TradingError),
    "account": (account_operation("run"), AccountError),
}
each_boundary = pytest.mark.parametrize("boundary", BOUNDARIES)

CALL_LOG = f'\nCall log:\n  - waiting for <input value="{planted.PASSWORD}"> {planted.ACCOUNT}'


def raising(error: BaseException) -> Step:
    async def step() -> None:
        raise error

    return step


async def run(step: Step, boundary: str = "account") -> object:
    """Run `step` as the body of a method with that decorator."""
    decorate, _ = BOUNDARIES[boundary]

    @decorate
    async def method(_self: object, step: Step) -> object:
        return await step()

    return await method(object(), step)


async def failure(step: Step, boundary: str = "account") -> FidelityAPIError:
    with pytest.raises(BOUNDARIES[boundary][1]) as excinfo:
        await run(step, boundary)
    return excinfo.value


def raised[E: Exception](fail: Callable[[], object], error_class: type[E]) -> E:
    """The exception Python itself raises."""
    with pytest.raises(error_class) as excinfo:
        fail()
    return excinfo.value


def state(error: BaseException) -> tuple[object, ...]:
    return (type(error), error.args, dict(vars(error)), error.__cause__, error.__context__)


class SlottedError(Exception):
    __slots__ = ("held",)

    def __init__(self, *, held: object):
        super().__init__(held)
        self.held = held


class RefusingError(Exception):
    """Lets nothing be read from its dictionary, nor any attribute be set."""

    @property
    def __dict__(self) -> dict[str, Any]:  # pyright: ignore[reportIncompatibleVariableOverride]
        raise RuntimeError("no")

    def __setattr__(self, name: str, value: object) -> None:
        raise RuntimeError("no")


class TestCleaningForeignExceptions:
    """What the decorators leave of an exception from outside pyfidelity."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("operation", ["", "Page.click: ", "BrowserContext.new_page: "])
    @pytest.mark.parametrize(
        "sentence",
        [
            "Timeout 400ms exceeded.",
            "Timeout 1500.5ms exceeded",
            "NS_ERROR_UNKNOWN_HOST",
            "Target page, context or browser has been closed",
        ],
    )
    async def test_playwrights_safe_sentences_are_kept(self, operation: str, sentence: str):
        error = PlaywrightTimeoutError(f"{operation}{sentence}{CALL_LOG}")
        error._stack = error._name = CALL_LOG
        error._log = [CALL_LOG]

        await failure(raising(error), "browser")

        assert str(error) == error.message == operation + sentence
        assert (error.stack, error.name, error._log) == (None, None, None)
        assert search_raised(error) == frozenset()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "text",
        [
            planted.SCRIPT_ERROR,
            f"Page.click: Element is outside of the viewport{CALL_LOG}",
            f"Page.click: {CALL_LOG}",
            f"Page.goto: NS_ERROR_{planted.ACCOUNT}",
            "Page.goto: NS_ERROR_9",
            f"Locator {planted.CODE}: Timeout 400ms exceeded.",
            "Timeout 400ms exceeded" + planted.CODE,
        ],
    )
    async def test_any_other_text_of_playwrights_goes(self, text: str):
        error = PlaywrightError(text)

        await failure(raising(error), "browser")

        assert (str(error), error.message) == ("", "")

    @pytest.mark.asyncio
    async def test_a_decode_error_keeps_its_reason_and_position(self):
        text = f"{planted.ACCOUNT}é"
        no_json = raised(lambda: json.loads(f'{{"a": {planted.ACCOUNT}'), json.JSONDecodeError)
        no_utf8 = raised(lambda: text.encode("latin-1").decode(), UnicodeDecodeError)
        no_ascii = raised(lambda: text.encode("ascii"), UnicodeEncodeError)

        for error in (no_json, no_utf8, no_ascii):
            await failure(raising(error))
            assert search_raised(error) == frozenset()

        assert str(no_json) == "Expecting value: line 1 column 7 (char 6)"
        assert (no_json.msg, no_json.doc, no_json.pos) == ("Expecting value", "", 6)
        assert no_utf8.args == ("utf-8", b"", 9, 10, "unexpected end of data")
        assert (no_utf8.object, no_utf8.start, no_utf8.reason) == (b"", 9, "unexpected end of data")
        assert no_ascii.args == ("ascii", "", 9, 10, "ordinal not in range(128)")
        assert no_ascii.object == ""
        for error in (no_utf8, no_ascii):
            assert copy.copy(error).args == pickle.loads(pickle.dumps(error)).args == error.args  # noqa: S301 - own data

    @pytest.mark.asyncio
    async def test_an_os_error_keeps_its_reason_and_path(self):
        missing = str(Path("/no/such/file"))  # Windows writes it with backslashes
        error = raised(lambda: Path(missing).read_text(), FileNotFoundError)
        text = str(error)
        plain = ConnectionResetError(104, "Connection reset by peer")

        await failure(raising(error))
        await failure(raising(plain))

        assert str(error) == text == f"[Errno 2] No such file or directory: {missing!r}"
        assert error.filename == missing
        assert str(plain) == "[Errno 104] Connection reset by peer"

    @pytest.mark.asyncio
    async def test_any_other_exception_keeps_no_text_and_no_object(self):
        noted = ValueError("It failed")
        noted.add_note(planted.CODE)
        held = RuntimeError("It failed")
        held.response = {"body": planted.CODE}  # pyright: ignore[reportAttributeAccessIssue]
        without_attribute = raised(
            lambda: getattr(Path(planted.CODE), planted.PASSWORD), AttributeError
        )
        errors = [
            KeyError(planted.CODE),
            without_attribute,
            noted,
            held,
            SlottedError(held=planted.CODE),
            StopAsyncIteration(planted.CODE),
            ImportError(planted.CODE, name=planted.CODE, path=planted.CODE),
        ]

        for error in errors:
            assert search_raised(error)
            wrapped = await failure(raising(error))
            assert wrapped.__cause__ is error
            assert error.args == ()
            assert search_raised(error) == frozenset()

        assert without_attribute.obj is None
        assert not hasattr(noted, "__notes__")

    @each_boundary
    @pytest.mark.asyncio
    async def test_the_cause_is_the_object_that_was_raised(self, boundary: str):
        before, reason = KeyError(planted.CODE), ValueError(planted.CODE)
        error = PlaywrightTimeoutError(f"Page.click: Timeout 5ms exceeded.{CALL_LOG}")

        async def raising_with_links() -> None:
            try:
                raise before
            except KeyError:
                raise error from reason

        wrapped = await failure(raising_with_links, boundary)

        assert wrapped.__cause__ is error
        assert type(error) is PlaywrightTimeoutError
        frames = [frame.f_code.co_name for frame, _ in traceback.walk_tb(error.__traceback__)]
        assert frames[-1] == "raising_with_links"
        assert (error.__cause__, error.__context__) == (reason, before)
        assert str(error) == "Page.click: Timeout 5ms exceeded."

        cleaned = [state(linked) for linked in (error, before, reason)]
        assert await failure(raising(wrapped), boundary) is wrapped
        assert [state(linked) for linked in (error, before, reason)] == cleaned

    @pytest.mark.asyncio
    @pytest.mark.parametrize("outermost", ["foreign", "new", "logged"])
    @pytest.mark.parametrize(
        "link", ["cause", "context", "suppressed context", "member", "loop", "cancellation"]
    )
    async def test_every_linked_exception_is_cleaned(self, outermost: str, link: str):
        error: Exception = ValueError("It failed")
        inner = PlaywrightError(planted.CODE)
        cancelled = asyncio.CancelledError("the caller's own")
        if outermost != "foreign":
            error = AccountError("It failed")
        if outermost == "logged":
            await failure(raising(error))
        if link == "cause":
            error.__cause__ = inner
        elif link == "member":
            error.__cause__ = ExceptionGroup("Two", [KeyError(), inner])
        elif link == "cancellation":
            error.__context__ = cancelled
            cancelled.__context__ = inner
        else:
            error.__context__ = inner
            error.__suppress_context__ = link == "suppressed context"
            if link == "loop":
                inner.__context__ = error

        wrapped = await failure(raising(error))

        assert str(inner) == ""
        assert cancelled.args == ("the caller's own",)
        assert search_raised(wrapped) == frozenset()

    @each_boundary
    @pytest.mark.asyncio
    async def test_the_record_is_logged_after_the_cleaning(self, boundary: str):
        chaining = AccountError("It failed")
        chaining.__cause__ = KeyError(planted.CODE)

        with captured_records() as records:
            await failure(raising(PlaywrightError(planted.CODE)), boundary)
            with pytest.raises(AccountError):
                await run(raising(chaining), boundary)

        assert [(record.level, record.findings) for record in records] == [
            (logging.ERROR, frozenset()),
            (logging.ERROR, frozenset()),
        ]

    @each_boundary
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("error_class", "level"),
        [
            (AppNotificationRequiredError, logging.DEBUG),
            (TwoFactorCodeRejectedError, logging.DEBUG),
            (TwoFactorRequiredError, logging.DEBUG),
            (ValidationError, logging.DEBUG),
            (AccountError, logging.ERROR),
            (InvalidCredentialsError, logging.ERROR),
        ],
        ids=lambda value: getattr(
            value, "__name__", "DEBUG" if value == logging.DEBUG else "ERROR"
        ),
    )
    async def test_an_outcome_the_caller_handles_is_logged_at_debug_without_a_traceback(
        self,
        boundary: str,
        error_class: type[FidelityAPIError],
        level: int,
        caplog: pytest.LogCaptureFixture,
    ):
        error = error_class("It happened")

        with caplog.at_level(logging.DEBUG), pytest.raises(error_class):
            await run(raising(error), boundary)

        (record,) = caplog.records
        assert record.levelno == level
        assert (record.exc_info is None) == (level == logging.DEBUG)
        assert record.getMessage() == f"Exception in run: {error_class.__name__}"

    @each_boundary
    @pytest.mark.asyncio
    async def test_a_cancellation_passes_unchanged(self, boundary: str):
        cancelled = asyncio.CancelledError(planted.CODE)

        with captured_records() as records, pytest.raises(asyncio.CancelledError) as excinfo:
            await run(raising(cancelled), boundary)

        assert excinfo.value is cancelled
        assert cancelled.args == (planted.CODE,)
        assert records == []

    @pytest.mark.asyncio
    async def test_an_exception_that_refuses_the_cleaning_replaces_no_error(self):
        refusing, inner = RefusingError("It failed"), PlaywrightError(planted.CODE)
        BaseException.__setattr__(refusing, "__cause__", inner)

        wrapped = await failure(raising(refusing))

        assert wrapped.__cause__ is refusing
        assert str(inner) == ""

    @each_boundary
    @pytest.mark.asyncio
    async def test_the_error_the_caller_is_handling_is_unchanged(self, boundary: str):
        reason = KeyError("the caller's reason")
        callers = ValueError("the caller's own")
        callers.order = 7  # pyright: ignore[reportAttributeAccessIssue]
        foreign = PlaywrightError(planted.CODE)

        try:
            raise callers from reason
        except ValueError:
            wrapped = await failure(raising(foreign), boundary)

        assert foreign.__context__ is callers  # so the cleaning did reach it
        assert (callers.args, vars(callers)) == (("the caller's own",), {"order": 7})
        assert reason.args == ("the caller's reason",)
        assert wrapped.__cause__ is foreign
        assert str(foreign) == ""

    @pytest.mark.asyncio
    async def test_a_close_that_fails_after_the_callers_error_leaves_that_unchanged(self):
        callers, foreign = ValueError("the caller's own"), PlaywrightError(planted.CODE)
        manager = AsyncBrowserManager(ClientSettings())

        async def use_it() -> None:
            with patch.object(manager, "start"):
                async with manager:
                    manager.page = Mock(close=AsyncMock(side_effect=foreign))
                    raise callers

        with pytest.raises(BrowserError) as excinfo:
            await use_it()

        assert excinfo.value.__cause__ is foreign
        assert foreign.__context__ is callers
        assert callers.args == ("the caller's own",)
        assert str(foreign) == ""

    @pytest.mark.asyncio
    async def test_an_error_the_library_is_handling_is_cleaned_before_the_first_record(self):
        first, second = PlaywrightError(planted.CODE), PlaywrightError(planted.PASSWORD)

        async def failing_twice() -> None:
            try:
                raise first
            except PlaywrightError:
                await run(raising(second), "browser")

        with captured_records() as records, pytest.raises(BrowserError):
            await run(failing_twice)

        assert second.__context__ is first
        assert (str(first), str(second)) == ("", "")
        assert [record.findings for record in records] == [frozenset()]

    @pytest.mark.asyncio
    async def test_calls_in_two_tasks_follow_their_own_rule(self):
        """A call whose caller handles an error runs while one whose caller doesn't waits."""
        callers, foreign = ValueError("the caller's own"), PlaywrightError(planted.CODE)
        waiting_calls = PlaywrightError(planted.PASSWORD)
        is_waiting, may_fail = asyncio.Event(), asyncio.Event()

        async def waiting() -> None:
            is_waiting.set()
            await may_fail.wait()
            raise waiting_calls

        async def in_a_handler() -> None:
            await is_waiting.wait()
            try:
                raise callers
            except ValueError:
                await failure(raising(foreign))
            may_fail.set()

        await asyncio.gather(failure(waiting), in_a_handler())

        assert foreign.__context__ is callers
        assert callers.args == ("the caller's own",)
        assert (str(foreign), str(waiting_calls)) == ("", "")


class TestAFailedStartKeepsItsText:
    """The user needs the text to fix an installation, and no page is loaded."""

    TEXT = f"BrowserType.launch: no such display {planted.CODE}\nCall log:\n  - <launching>"

    @pytest.fixture
    def stop(self) -> AsyncMock:
        """Playwright's stop(), which start() calls after a failed launch."""
        return AsyncMock()

    @pytest.fixture
    def failed_launch(self, stop: AsyncMock) -> Generator[PlaywrightError]:
        error = PlaywrightError(self.TEXT)
        with (
            patch("pyfidelity._core.browser.require_fetched_browser"),
            patch("pyfidelity._core.browser.generate_fingerprint", return_value={}),
            patch("pyfidelity._core.browser.async_playwright") as playwright,
            patch("pyfidelity._core.browser.AsyncNewBrowser", AsyncMock(side_effect=error)),
        ):
            playwright.return_value.start = AsyncMock(return_value=Mock(stop=stop))
            yield error

    @pytest.mark.asyncio
    @pytest.mark.parametrize("close_fails", [False, True])
    async def test_seen_from_start_and_from_login(
        self, failed_launch: PlaywrightError, stop: AsyncMock, close_fails: bool
    ):
        if close_fails:
            stop.side_effect = PlaywrightError("Playwright.stop: it is gone")

        with pytest.raises(BrowserError) as from_start:
            await AsyncBrowserManager(ClientSettings()).start()
        assert from_start.value.__cause__ is failed_launch
        assert str(failed_launch) == failed_launch.message == self.TEXT

        with pytest.raises(BrowserError) as from_login:
            await FidelityAsyncClient().login("user", "password", save_session=False)
        assert from_login.value.__cause__ is failed_launch
        assert str(failed_launch) == failed_launch.message == self.TEXT
        assert stop.await_count == 2

    @pytest.mark.asyncio
    async def test_the_same_text_from_another_operation_goes(self, failed_launch: PlaywrightError):
        await failure(raising(failed_launch), "browser")

        assert str(failed_launch) == ""

    @pytest.mark.asyncio
    async def test_what_fails_after_a_start_is_cleaned(self):
        foreign = PlaywrightError(self.TEXT)

        async def starting_then_failing() -> None:
            await browser_operation("start", keeps_text=True)(_nothing)(object())
            raise foreign

        await failure(starting_then_failing, "auth")

        assert str(foreign) == ""


async def _nothing(_self: object) -> None:
    """A start that succeeds."""
