"""
Tests for the enhanced exception handling system.

Verifies that exceptions are properly wrapped, context is preserved,
and traceback chains are maintained.
"""

import copy
import inspect
import logging
import pickle
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

import pyfidelity
import pyfidelity.exceptions
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._pages import session
from pyfidelity._settings import ClientSettings
from pyfidelity._utils.exception_handlers import (
    account_operation,
    auth_operation,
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
