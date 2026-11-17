"""
Tests for the enhanced exception handling system.

Verifies that exceptions are properly wrapped, context is preserved,
and traceback chains are maintained.
"""

import logging
from decimal import Decimal
from unittest.mock import AsyncMock, Mock, patch

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from pyfidelity.core.browser import AsyncBrowserManager
from pyfidelity.core.trading import AsyncTradingModule
from pyfidelity.exceptions import (
    AccountError,
    AppNotificationRequiredError,
    AuthenticationError,
    BrowserError,
    FidelityAPIError,
    SMSCodeRequiredError,
    TOTPCodeRequiredError,
    TradingError,
    TwoFactorRequiredError,
)
from pyfidelity.models.order import Order, OrderAction, OrderType
from pyfidelity.utils.exception_handlers import (
    account_operation,
    auth_operation,
    trading_operation,
    wrap_exceptions,
)


class TestExceptionHierarchy:
    """Test the exception class hierarchy and properties."""

    def test_base_exception_context(self):
        """Test that base exception properly stores context."""
        context = {"key": "value", "number": 42}
        exc = FidelityAPIError("Test error", operation="test_op", context=context)

        assert exc.message == "Test error"
        assert exc.operation == "test_op"
        assert exc.context == context
        assert exc.timestamp is not None

    def test_exception_chaining(self):
        """Test that exception chaining works properly."""
        original = ValueError("Original error")

        def wrap_original():
            try:
                raise original
            except ValueError as e:
                raise BrowserError(
                    "Browser failed", operation="click", context={"selector": "#button"}
                ) from e

        with pytest.raises(BrowserError) as excinfo:
            wrap_original()

        browser_err = excinfo.value
        assert browser_err.original_exception == original
        assert browser_err.__cause__ == original
        chain = browser_err.get_exception_chain()
        assert len(chain) == 2
        assert chain[0] == browser_err
        assert chain[1] == original

    def test_add_context(self):
        """Test adding context after exception creation."""
        exc = FidelityAPIError("Test error")
        exc.add_context("key1", "value1")
        exc.add_context("key2", 42)

        assert exc.context["key1"] == "value1"
        assert exc.context["key2"] == 42

    def test_browser_error_formatting(self):
        """Test BrowserError __str__ formatting."""
        exc = BrowserError(
            "Click failed",
            operation="click",
            context={
                "url": "https://example.com",
                "selector": "#submit",
                "playwright_error": "TimeoutError",
            },
        )

        result = str(exc)
        assert "Click failed" in result
        assert "https://example.com" in result
        assert "#submit" in result
        assert "TimeoutError" in result

    def test_authentication_error_formatting(self):
        """Test AuthenticationError __str__ formatting."""
        exc = AuthenticationError(
            "Login failed",
            operation="login",
            context={"rate_limited": True, "invalid_credentials": True},
        )

        result = str(exc)
        assert "Login failed" in result
        assert "Rate limited" in result
        assert "Invalid username or password" in result

    def test_trading_error_formatting(self):
        """Test TradingError __str__ formatting."""
        exc = TradingError(
            "Order failed",
            operation="place_order",
            context={
                "symbol": "AAPL",
                "insufficient_funds": True,
                "position_not_owned": True,
            },
        )

        result = str(exc)
        assert "Order failed" in result
        assert "AAPL" in result
        assert "Insufficient funds" in result
        assert "Position not owned" in result

    def test_account_error_formatting(self):
        """Test AccountError __str__ formatting."""
        exc = AccountError(
            "Account operation failed",
            operation="get_account",
            context={"account_number": "123456789", "not_found": True},
        )

        result = str(exc)
        assert "Account operation failed" in result
        assert "***6789" in result  # Should mask account number
        assert "Account not found" in result


class TestTwoFactorExceptions:
    """Test the 2FA exception hierarchy."""

    def test_two_factor_base_class(self):
        """Test TwoFactorRequiredError base class."""
        exc = TwoFactorRequiredError("2FA required", operation="login")

        assert exc.requires_2fa is True
        assert exc.context["2fa_required"] is True
        assert isinstance(exc, AuthenticationError)

    def test_sms_code_required(self):
        """Test SMSCodeRequiredError exception."""
        exc = SMSCodeRequiredError(operation="login")

        assert exc.requires_2fa is True
        assert exc.context["2fa_type"] == "sms"
        assert isinstance(exc, TwoFactorRequiredError)
        assert isinstance(exc, AuthenticationError)

    def test_totp_code_required(self):
        """Test TOTPCodeRequiredError exception."""
        exc = TOTPCodeRequiredError(operation="login")

        assert exc.requires_2fa is True
        assert exc.context["2fa_type"] == "totp"
        assert isinstance(exc, TwoFactorRequiredError)
        assert isinstance(exc, AuthenticationError)

    def test_app_notification_required(self):
        """Test AppNotificationRequiredError exception."""
        exc = AppNotificationRequiredError(operation="login")

        assert exc.requires_2fa is True
        assert exc.context["2fa_type"] == "app_notification"
        assert isinstance(exc, TwoFactorRequiredError)
        assert isinstance(exc, AuthenticationError)

    def test_2fa_exception_catching(self):
        """Test that 2FA exceptions can be caught at different levels."""
        exc = SMSCodeRequiredError(operation="login")

        # Should be catchable as SMSCodeRequiredError
        with pytest.raises(SMSCodeRequiredError):
            raise exc

        # Should be catchable as TwoFactorRequiredError
        with pytest.raises(TwoFactorRequiredError):
            raise exc

        # Should be catchable as AuthenticationError
        with pytest.raises(AuthenticationError):
            raise exc

        # Should be catchable as FidelityAPIError
        with pytest.raises(FidelityAPIError):
            raise exc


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
            extended_hours=True,
            push_penny=True,
            executed=True,
        )

        safe_dict = order.to_safe_dict()

        # Check that sensitive data is masked
        assert safe_dict["account_suffix"] == "9012"  # Only last 4 digits

        # Check that other data is preserved
        assert safe_dict["symbol"] == "AAPL"
        assert safe_dict["quantity"] == "10.5"
        assert safe_dict["action"] == "buy"
        assert safe_dict["order_type"] == "limit"
        assert safe_dict["limit_price"] == "150.25"
        assert safe_dict["dry"] is False
        assert safe_dict["extended_hours"] is True
        assert safe_dict["push_penny"] is True
        assert safe_dict["executed"] is True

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
        browser = Mock(goto=AsyncMock(side_effect=RuntimeError("page crashed")))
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
        """Test that Playwright TimeoutError is wrapped in BrowserError."""
        browser = AsyncBrowserManager()

        # Mock the page to raise Playwright TimeoutError
        with patch.object(browser, "page") as mock_page:
            mock_page.goto = AsyncMock(side_effect=PlaywrightTimeoutError("Timeout"))
            mock_page.url = "https://example.com"

            with pytest.raises(BrowserError) as exc_info:
                await browser.goto("https://example.com")

            # Check that the exception was properly wrapped
            assert exc_info.value.operation == "goto"
            assert exc_info.value.context["url"] == "https://example.com"
            assert isinstance(exc_info.value.__cause__, PlaywrightTimeoutError)

    @pytest.mark.asyncio
    async def test_playwright_error_wrapped(self):
        """Test that generic Playwright Error is wrapped in BrowserError."""
        browser = AsyncBrowserManager()

        # Mock the page to raise Playwright Error
        with patch.object(browser, "page") as mock_page:
            mock_page.click = AsyncMock(side_effect=PlaywrightError("Element not found"))
            mock_page.url = "https://example.com"

            with pytest.raises(BrowserError) as exc_info:
                await browser.click("#button")

            # Check that the exception was properly wrapped
            assert exc_info.value.operation == "click"
            assert exc_info.value.context["selector"] == "#button"
            assert exc_info.value.context["url"] == "https://example.com"
            assert isinstance(exc_info.value.__cause__, PlaywrightError)

    @pytest.mark.asyncio
    async def test_selector_passed_by_keyword_is_in_context(self):
        browser = AsyncBrowserManager()

        with patch.object(browser, "page") as mock_page:
            mock_page.click = AsyncMock(side_effect=PlaywrightError("Element not found"))
            mock_page.url = "https://example.com"

            with pytest.raises(BrowserError) as exc_info:
                await browser.click(selector="#button")

            assert exc_info.value.context["selector"] == "#button"

    @pytest.mark.asyncio
    async def test_browser_not_initialized_error(self):
        """Test that browser operations fail properly when not initialized."""
        browser = AsyncBrowserManager()
        # Don't call start(), so browser is not initialized

        with pytest.raises(BrowserError) as exc_info:
            await browser.goto("https://example.com")

        assert exc_info.value.context["not_initialized"] is True
        assert exc_info.value.operation == "goto"

    @pytest.mark.asyncio
    async def test_already_wrapped_exception_not_rewrapped(self):
        """Test that already wrapped exceptions are not wrapped again."""
        browser = AsyncBrowserManager()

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
