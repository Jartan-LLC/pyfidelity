"""Unit tests for keeping sensitive values out of exceptions and log records.

Apps keep pyfidelity's WARNING and ERROR records and the exceptions it raises, and a
record carries an exception's text in its message and traceback and its context in
`extra`. So both name an account by its last four characters, a URL without its query
and a session file by its base name.
"""

import asyncio
import copy
import importlib
import inspect
import logging
import pickle
import pkgutil
from collections.abc import Callable, Iterable, Iterator, Mapping
from decimal import Decimal
from pathlib import Path
from types import CodeType, FunctionType, UnionType
from typing import Any, NamedTuple, Union, cast, get_args, get_origin
from unittest.mock import AsyncMock, Mock, patch

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

import pyfidelity
import pyfidelity.exceptions
from pyfidelity._core._preview_check import check_preview
from pyfidelity._core._ticket_entry import EnteredOrder, enter_order
from pyfidelity._core.auth import AsyncAuthModule
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._core.session import SessionData
from pyfidelity._core.trading import AsyncTradingModule
from pyfidelity._pages import login, preview
from pyfidelity._redaction import url_without_query
from pyfidelity._settings import ClientSettings
from pyfidelity._utils.exception_handlers import (
    _PLAIN_CONTEXT_TYPES,
    _build_safe_context,
    account_operation,
    auth_operation,
    browser_operation,
    trading_operation,
    wrap_exceptions,
)
from pyfidelity._utils.validators import validate_account_number
from pyfidelity.async_client import FidelityAsyncClient
from pyfidelity.exceptions import (
    AuthenticationError,
    BrowserError,
    BrowserTimeoutError,
    FidelityAPIError,
    LoginPageChangedError,
    OrderMayBePlacedError,
    TicketMismatchError,
    TradingError,
    TwoFactorCodeRejectedError,
    ValidationError,
)
from pyfidelity.models.order import Order, OrderAction, OrderType
from tests.mocked_ticket import MockedTicket, browser_on

pytestmark = pytest.mark.unit

ACCOUNT = "Z12345678"
URL = "https://digital.fidelity.com/ftgw/digital/portfolio"
URL_WITH_QUERY = f"{URL}?account={ACCOUNT}&token=abc"


def test_error_text_shows_the_url_without_its_query():
    error = BrowserError("Page failed", context={"url": URL_WITH_QUERY})

    assert f"(URL: {URL})" in str(error)
    assert "?" not in str(error)


ERROR_CLASSES = [
    value
    for value in vars(pyfidelity.exceptions).values()
    if inspect.isclass(value) and issubclass(value, FidelityAPIError)
]


def planted_context() -> dict[str, Any]:
    return {
        "account_number": ACCOUNT,
        "url": URL_WITH_QUERY,
        "target_url": URL_WITH_QUERY,
        "order": {"source_account_number": ACCOUNT, "redirect_url": URL_WITH_QUERY},
    }


def error_state(error: FidelityAPIError) -> str:
    """Everything the error holds, as text: its message, arguments and attributes."""
    return f"{error} {error.args} {vars(error)}"


@pytest.mark.parametrize("error_class", ERROR_CLASSES)
def test_every_exception_cleans_its_context_when_built(error_class: type[FidelityAPIError]):
    context = planted_context()

    error = error_class("It failed", context=context)

    assert ACCOUNT not in error_state(error)
    assert "token=abc" not in error_state(error)
    assert error.context["account_number"] == "***5678"
    assert error.context["url"] == error.context["target_url"] == URL
    assert error.context["order"] == {"source_account_number": "***5678", "redirect_url": URL}
    assert context == planted_context()


@pytest.mark.parametrize("error_class", ERROR_CLASSES)
def test_a_copied_exception_keeps_what_it_holds(error_class: type[FidelityAPIError]):
    error = error_class("It failed", operation="place_order", context=planted_context())

    assert error_class("It failed", context=error.context).context == error.context
    for copied in (copy.copy(error), pickle.loads(pickle.dumps(error))):  # noqa: S301 - own data
        assert type(copied) is error_class
        assert copied.message == "It failed"
        assert vars(copied) == vars(error)


def test_unparsable_url_still_loses_its_query():
    # urlsplit() raises on this netloc; the error text must not raise in its place.
    unparsable = "http://[abc/p?account=Z12345678#top"

    assert url_without_query(unparsable) == "http://[abc/p"
    assert "?" not in str(BrowserError("Page failed", context={"url": unparsable}))


@pytest.mark.trading
@pytest.mark.asyncio
async def test_preview_error_text_masks_the_account():
    restricted = preview.ACCOUNT_RESTRICTED_ERROR

    def shows(selector: str) -> bool:
        return selector == restricted

    browser = Mock(
        click=AsyncMock(),
        wait_for_loading=AsyncMock(),
        wait_for_selector=AsyncMock(),
        is_visible=AsyncMock(side_effect=shows),
    )
    entered = EnteredOrder(
        account_number=ACCOUNT,
        symbol="NOK",
        quantity=Decimal(1),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
        limit_price=None,
        time_in_force="Day",
    )

    with pytest.raises(TradingError) as excinfo:
        await check_preview(browser, entered)

    assert ACCOUNT not in str(excinfo.value)
    assert "***5678" in str(excinfo.value)
    assert excinfo.value.context["account_number"] == "***5678"


@pytest.mark.trading
@pytest.mark.asyncio
async def test_a_preview_mismatch_quotes_nothing_from_the_preview(
    caplog: pytest.LogCaptureFixture,
):
    mocked = MockedTicket(ACCOUNT)
    mocked.previewed = {"Account": "Nest egg (X87654321)", "Limit price": "$4,321.98"}
    order = Order(
        account_number=ACCOUNT,
        symbol="NOK",
        quantity=Decimal(1),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
    )

    with caplog.at_level(logging.DEBUG), pytest.raises(TicketMismatchError) as excinfo:
        await AsyncTradingModule(browser_on(mocked)).place_order(order)

    assert "Account differs; Limit price differs" in str(excinfo.value)
    records = pyfidelity_records(caplog)
    assert records
    for written in [error_state(excinfo.value), *map(record_text, records)]:
        for planted in (ACCOUNT, "X87654321", "4321", "4,321.98", "Nest egg"):
            assert planted not in written


@pytest.mark.trading
@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [BrowserTimeoutError("timed out"), asyncio.CancelledError()])
async def test_an_order_that_may_be_placed_quotes_nothing_from_the_page(
    caplog: pytest.LogCaptureFixture, failure: BaseException
):
    mocked = MockedTicket(ACCOUNT)
    mocked.confirmed = [["Nest egg"], [["Confirmation"], [ACCOUNT]]]
    browser = browser_on(mocked)

    async def wait_for_selector(selector: str, **_: object) -> None:
        if selector == preview.SUCCESS_MESSAGE:
            raise failure

    browser.wait_for_selector = AsyncMock(side_effect=wait_for_selector)
    order = Order(
        account_number="z12-345678",
        symbol="NOK",
        quantity=Decimal(1),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
        dry=False,
    )

    expected = (OrderMayBePlacedError, asyncio.CancelledError)
    with caplog.at_level(logging.DEBUG), pytest.raises(expected) as excinfo:
        await AsyncTradingModule(browser).place_order(order)

    written = [record_text(record) for record in pyfidelity_records(caplog)]
    assert any("***5678" in text for text in written)
    if isinstance(excinfo.value, OrderMayBePlacedError):
        assert excinfo.value.confirmation_number is None
        written.append(error_state(excinfo.value))
    for text in written:
        for planted in (ACCOUNT, "z12-345678", "Nest egg"):
            assert planted not in text


@pytest.mark.trading
@pytest.mark.asyncio
@pytest.mark.parametrize("showing", [True, False], ids=["showing", "after-reload"])
async def test_failed_account_option_click_leaves_the_account_out(
    caplog: pytest.LogCaptureFixture, showing: bool
):
    browser = AsyncBrowserManager(ClientSettings())
    # Playwright's own text can quote the page; it reaches only the record's traceback.
    timeout = PlaywrightTimeoutError(f"Page.click: Timeout, <button>{ACCOUNT}</button>")
    order = Order(
        account_number=ACCOUNT,
        symbol="NOK",
        quantity=Decimal(1),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
    )

    with (
        patch.object(browser, "page") as page,
        patch.object(browser, "reload_page", AsyncMock()) as reload_page,
    ):
        # The list opens, once or again after the reload; the click on the option fails.
        page.click = AsyncMock(side_effect=[None] * (1 if showing else 2) + [timeout])
        listed = [f"Individual ({ACCOUNT})"]
        page.locator.return_value.all_inner_texts = AsyncMock(
            side_effect=[listed] if showing else [[], listed]
        )
        page.url = URL
        with caplog.at_level(logging.ERROR), pytest.raises(BrowserError) as excinfo:
            await enter_order(browser, order, AsyncMock())

    assert reload_page.await_count == (0 if showing else 1)

    assert ACCOUNT not in str(excinfo.value)
    (record,) = pyfidelity_records(caplog)
    fields = {k: v for k, v in record.__dict__.items() if k not in ("exc_info", "exc_text")}
    assert ACCOUNT not in str(fields)


@pytest.mark.auth
@pytest.mark.asyncio
async def test_unrecognised_login_page_text_shows_the_url_without_its_query():
    browser = AsyncMock(url=URL_WITH_QUERY, settings=ClientSettings(page_load_timeout_ms=1))
    browser.is_visible.return_value = False

    with pytest.raises(LoginPageChangedError) as excinfo:
        await AsyncAuthModule(browser).login("user", "password")

    assert URL in str(excinfo.value)
    assert "?" not in str(excinfo.value)
    assert excinfo.value.context["url"] == URL


def test_rejected_account_number_is_masked():
    with pytest.raises(ValidationError) as excinfo:
        validate_account_number(f"{ACCOUNT}!")

    assert ACCOUNT not in str(excinfo.value)
    assert "***678!" in str(excinfo.value)


class Trader:
    @trading_operation("place_order")
    async def fails_with(self, error: Exception, account_number: str) -> None:
        raise error


class Authenticator:
    @auth_operation("place_order")
    async def fails_with(self, error: Exception, account_number: str) -> None:
        raise error


class AccountReader:
    @account_operation("place_order")
    async def fails_with(self, error: Exception, account_number: str) -> None:
        raise error


class BrowserDriver:
    # browser_operation puts the page's URL in the error's context.
    page = Mock(url=URL_WITH_QUERY)

    @browser_operation("place_order")
    async def fails_with(self, error: Exception, account_number: str) -> None:
        raise error


class WrappedTrader:
    @wrap_exceptions(TradingError, "place_order")
    async def fails_with(self, error: Exception, account_number: str) -> None:
        raise error


def pyfidelity_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name.startswith("pyfidelity")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "owner", [Trader, Authenticator, AccountReader, BrowserDriver, WrappedTrader]
)
async def test_logged_pyfidelity_error_names_its_class_not_its_text(
    owner: type[Trader | Authenticator | AccountReader | BrowserDriver | WrappedTrader],
    caplog: pytest.LogCaptureFixture,
):
    error = TradingError(
        f"Order preview validation failed: account {ACCOUNT} is restricted",
        context={"account_number": ACCOUNT, "url": URL_WITH_QUERY},
    )

    with caplog.at_level(logging.ERROR), pytest.raises(TradingError):
        await owner().fails_with(error, ACCOUNT)

    # wrap_exceptions logs under the wrapped function's module, here this one, which
    # pyfidelity_records() would drop.
    (record,) = caplog.records
    assert record.getMessage() == "Exception in place_order: TradingError"
    assert record.__dict__["context"] == {"account_number": "***5678", "url": URL}
    assert error.context == record.__dict__["context"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("owner", "expected"),
    [
        (Trader, {"account_number": "***5678", "operation": "place_order"}),
        (Authenticator, {"account_number": "***5678", "operation": "place_order"}),
        (AccountReader, {"account_number": "***5678", "operation": "place_order"}),
        (BrowserDriver, {"url": URL, "operation": "place_order"}),
        (WrappedTrader, {"account_number": "***5678"}),
    ],
)
async def test_wrapped_external_error_and_its_record_hold_the_same_cleaned_context(
    owner: type[Trader | Authenticator | AccountReader | BrowserDriver | WrappedTrader],
    expected: dict[str, str],
    caplog: pytest.LogCaptureFixture,
):
    with caplog.at_level(logging.ERROR), pytest.raises(FidelityAPIError) as excinfo:
        await owner().fails_with(ValueError("boom"), ACCOUNT)

    # wrap_exceptions logs under the wrapped function's module, here this one.
    (record,) = caplog.records
    assert record.__dict__["context"] == expected
    assert excinfo.value.context == expected


def record_text(record: logging.LogRecord) -> str:
    # What a handler can write: the formatted message and traceback, and the extras.
    return logging.Formatter().format(record) + str(record.__dict__)


@pytest.mark.trading
@pytest.mark.asyncio
async def test_failed_order_records_and_text_name_the_account_by_its_suffix(
    caplog: pytest.LogCaptureFixture,
):
    browser = Mock(url=URL, goto=AsyncMock(side_effect=RuntimeError("page crashed")))
    order = Order(
        account_number=ACCOUNT,
        symbol="NOK",
        quantity=Decimal(1),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
    )

    with caplog.at_level(logging.DEBUG), pytest.raises(TradingError) as excinfo:
        await AsyncTradingModule(browser).place_order(order)

    records = pyfidelity_records(caplog)
    (error_record,) = [r for r in records if r.levelno == logging.ERROR]
    assert error_record.__dict__["context"]["order"] == order.to_safe_dict()
    assert [r for r in records if ACCOUNT in record_text(r)] == []
    assert ACCOUNT not in error_state(excinfo.value)


@pytest.mark.trading
@pytest.mark.asyncio
async def test_failed_quote_puts_the_symbol_in_its_context_record_and_text(
    caplog: pytest.LogCaptureFixture,
):
    browser = Mock(goto=AsyncMock(side_effect=RuntimeError("page crashed")))

    with caplog.at_level(logging.DEBUG), pytest.raises(TradingError) as excinfo:
        await AsyncTradingModule(browser).get_current_price("NOK")

    records = pyfidelity_records(caplog)
    (error_record,) = [r for r in records if r.levelno == logging.ERROR]
    assert error_record.__dict__["context"]["symbol"] == "NOK"
    assert excinfo.value.context["symbol"] == "NOK"
    assert "NOK" in str(excinfo.value)


USERNAME = "login-name-sentinel"
PASSWORD = "password-sentinel"  # noqa: S105 - a marker to search records for
CODE = "2fa-code-sentinel"


@pytest.mark.auth
@pytest.mark.asyncio
async def test_failed_login_keeps_the_credentials_out_of_context_and_records(
    caplog: pytest.LogCaptureFixture,
):
    browser = Mock(start=AsyncMock(side_effect=RuntimeError("launch failed")), close=AsyncMock())

    with caplog.at_level(logging.DEBUG), pytest.raises(AuthenticationError) as excinfo:
        await AsyncAuthModule(browser).login(USERNAME, PASSWORD, False)

    assert excinfo.value.context == {"save_device": False, "operation": "login"}
    records = pyfidelity_records(caplog)
    assert records
    assert [r for r in records if USERNAME in record_text(r) or PASSWORD in record_text(r)] == []


@pytest.mark.auth
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("typing_fails", "shown", "error", "context"),
    [
        (
            RuntimeError("code input gone"),
            [login.SMS_CODE_PROMPT],
            AuthenticationError,
            {"save_device": False, "operation": "submit_2fa"},
        ),
        (
            None,
            [login.SMS_CODE_PROMPT, login.CODE_REJECTED],
            TwoFactorCodeRejectedError,
            {},
        ),
        (
            None,
            [login.SMS_CODE_PROMPT],
            BrowserTimeoutError,
            {"url": url_without_query(URL_WITH_QUERY)},
        ),
    ],
    ids=["unexpected-error", "rejected", "no-answer"],
)
async def test_failed_2fa_submission_keeps_the_code_out_of_error_and_records(
    typing_fails: Exception | None,
    shown: list[str],
    error: type[Exception],
    context: dict[str, object],
    caplog: pytest.LogCaptureFixture,
):
    browser = AsyncMock(url=URL_WITH_QUERY, settings=ClientSettings(page_load_timeout_ms=1))

    def is_visible(selector: str) -> bool:
        return selector in {login.CODE_INPUT, *shown}

    browser.is_visible.side_effect = is_visible
    browser.type_text.side_effect = typing_fails

    with caplog.at_level(logging.DEBUG), pytest.raises(FidelityAPIError) as excinfo:
        await AsyncAuthModule(browser).submit_2fa(CODE, False)

    assert type(excinfo.value) is error
    browser.type_text.assert_awaited_once_with(login.CODE_INPUT, CODE)
    assert excinfo.value.context == context
    assert CODE not in str(excinfo.value)
    records = pyfidelity_records(caplog)
    assert records
    assert [r for r in records if CODE in record_text(r)] == []


async def probe(self: object) -> None:
    pass


def code_of(func: Callable[..., object]) -> CodeType:
    assert isinstance(func, FunctionType)
    return func.__code__


# Every function one of these decorators wraps runs that decorator's single wrapper code.
# context_building_functions finds decorated methods by that code, so each decorator must keep
# returning one wrapper code object: a method given a second wrapper would go unchecked.
CONTEXT_BUILDING_WRAPPERS = {
    *(
        code_of(make("probe")(probe))
        for make in (auth_operation, trading_operation, account_operation)
    ),
    code_of(wrap_exceptions(TradingError, "probe")(probe)),
}

# Each name was checked to hold no credential. A new plain-valued parameter of a decorated
# method fails the test below until its name is added here or to _build_safe_context's
# sensitive names. A name here is trusted on every decorated method, not only the one it was
# reviewed on.
CONTEXT_SAFE_PARAMETERS = {"save_device", "symbol", "allow_unreadable_balances", "timeout_ms"}


class MemberFunction(NamedTuple):
    function: FunctionType
    is_classmethod: bool


def members_of(namespace: Mapping[str, object]) -> Iterator[object]:
    """Yield each object in a namespace, giving a class's members in place of the class."""
    for value in namespace.values():
        if inspect.isclass(value):
            yield from vars(value).values()
        else:
            yield value


def functions_in(namespace: Mapping[str, object]) -> Iterator[MemberFunction]:
    """Yield each function members_of finds, unwrapping classmethods and staticmethods."""
    for member in members_of(namespace):
        function = member
        if isinstance(member, (classmethod, staticmethod)):
            function = cast("classmethod[Any, ..., Any] | staticmethod[..., Any]", member).__func__
        if isinstance(function, FunctionType):
            yield MemberFunction(function, isinstance(member, classmethod))


def pyfidelity_namespaces() -> list[dict[str, Any]]:
    return [
        vars(importlib.import_module(info.name))
        for info in pkgutil.walk_packages(pyfidelity.__path__, "pyfidelity.")
    ]


def context_building_functions(
    namespaces: Iterable[Mapping[str, object]],
) -> dict[str, MemberFunction]:
    """Return, by qualified name, each function whose failure context _build_safe_context builds."""
    return {
        f"{member.function.__module__}.{member.function.__qualname__}": member
        for namespace in namespaces
        for member in functions_in(namespace)
        if member.function.__code__ in CONTEXT_BUILDING_WRAPPERS
    }


def may_hold_a_plain_value(annotation: object) -> bool:
    """Say whether a parameter so annotated may get a value of a _PLAIN_CONTEXT_TYPES type.

    Only those go into context as they are. An annotation this cannot read, such as a
    Literal or none at all, counts as one that may.
    """
    if annotation is Any or annotation is object or annotation is inspect.Parameter.empty:
        return True
    origin = get_origin(annotation)
    if origin is Union or origin is UnionType:
        return any(may_hold_a_plain_value(arm) for arm in get_args(annotation))
    cls = origin or annotation
    if inspect.isclass(cls):
        return issubclass(cls, _PLAIN_CONTEXT_TYPES)
    return True


def plain_parameters_in_context(member: MemberFunction) -> set[str]:
    """Return the parameters that may hold a plain value and that _build_safe_context keeps.

    The probe call passes each parameter but `*args` and `**kwargs` a string naming it. A
    classmethod's first parameter gets a class instead, as in a real call: a string there
    would put `cls` into context.
    """
    original = inspect.unwrap(member.function)
    parameters = inspect.signature(original, eval_str=True).parameters.values()
    args: list[object] = [
        f"<{p.name}>" for p in parameters if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
    ]
    if member.is_classmethod:
        args[0] = object
    kwargs = {p.name: f"<{p.name}>" for p in parameters if p.kind is p.KEYWORD_ONLY}
    context = _build_safe_context(original, tuple(args), kwargs)
    return {p.name for p in parameters if may_hold_a_plain_value(p.annotation)} & context.keys()


def test_decorated_methods_put_only_reviewed_parameters_in_error_context():
    functions = context_building_functions(pyfidelity_namespaces())
    assert {
        "pyfidelity._core.auth.AsyncAuthModule.login",
        "pyfidelity._core.trading.AsyncTradingModule.place_order",
        "pyfidelity._core.accounts.AsyncAccountModule.get_accounts",
    } <= functions.keys()

    in_context = {name: plain_parameters_in_context(member) for name, member in functions.items()}
    unreviewed = {name: keys - CONTEXT_SAFE_PARAMETERS for name, keys in in_context.items()}
    assert {name: keys for name, keys in unreviewed.items() if keys} == {}
    # An entry no decorated method uses is stale, and an empty run proves nothing.
    assert set[str]().union(*in_context.values()) == CONTEXT_SAFE_PARAMETERS


class DecoratedClassAndStaticMethods:
    @classmethod
    @auth_operation("probe")
    async def from_code(cls, otp: str) -> None:
        pass

    @staticmethod
    @wrap_exceptions(TradingError, "probe")
    async def check(token_id: str) -> None:
        pass


def test_context_guard_probes_decorated_classmethods_and_staticmethods():
    functions = context_building_functions([{"stub": DecoratedClassAndStaticMethods}])

    assert {name: plain_parameters_in_context(member) for name, member in functions.items()} == {
        f"{__name__}.DecoratedClassAndStaticMethods.from_code": {"otp"},
        f"{__name__}.DecoratedClassAndStaticMethods.check": {"token_id"},
    }


def test_context_cleaning_covers_nested_and_suffixed_keys():
    context = {
        "Account_Number": ACCOUNT,
        "redirect_url": URL_WITH_QUERY,
        "Redirect_URL": URL_WITH_QUERY,
        "curl": "a?b",
        "account_type": "Individual",
        "attempts": 2,
        "order": {"source_account_number": ACCOUNT, "url": URL_WITH_QUERY},
    }

    assert FidelityAPIError("It failed", context=context).context == {
        "Account_Number": "***5678",
        "redirect_url": URL,
        "Redirect_URL": URL,
        "curl": "a?b",
        "account_type": "Individual",
        "attempts": 2,
        "order": {"source_account_number": "***5678", "url": URL},
    }


@pytest.mark.asyncio
async def test_logged_browser_error_context_shows_the_url_without_its_query(
    caplog: pytest.LogCaptureFixture,
):
    browser = AsyncBrowserManager(ClientSettings())

    with patch.object(browser, "page") as page:
        page.goto = AsyncMock(side_effect=PlaywrightTimeoutError("Timeout"))
        page.url = URL_WITH_QUERY
        with caplog.at_level(logging.ERROR), pytest.raises(BrowserError) as excinfo:
            await browser.goto(URL)

    (record,) = pyfidelity_records(caplog)
    assert record.__dict__["context"]["url"] == URL
    assert excinfo.value.context["url"] == URL


@pytest.mark.asyncio
@pytest.mark.parametrize("by_keyword", [False, True], ids=["positional", "keyword"])
async def test_failed_goto_shows_its_target_url_without_its_query(
    caplog: pytest.LogCaptureFixture, by_keyword: bool
):
    browser = AsyncBrowserManager(ClientSettings())

    with patch.object(browser, "page") as page:
        page.goto = AsyncMock(side_effect=PlaywrightTimeoutError("Timeout"))
        page.url = "about:blank"
        goto = browser.goto(url=URL_WITH_QUERY) if by_keyword else browser.goto(URL_WITH_QUERY)
        with caplog.at_level(logging.ERROR), pytest.raises(BrowserError) as excinfo:
            await goto

    (record,) = pyfidelity_records(caplog)
    assert record.__dict__["context"] == {
        "operation": "goto",
        "url": "about:blank",
        "target_url": URL,
        "playwright_error": "TimeoutError",
    }
    assert f"(Target URL: {URL})" in str(excinfo.value)
    assert "?" not in str(excinfo.value)
    assert excinfo.value.context["target_url"] == URL


@pytest.mark.asyncio
async def test_unreadable_session_warning_names_the_file_and_error_class(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    session_file = tmp_path / "private-dir" / "fidelity_session.json"
    session_file.parent.mkdir()
    session_file.write_text("{not json")
    client = FidelityAsyncClient(session_file_path=session_file)

    with caplog.at_level(logging.WARNING):
        assert await client._saved_device() == (None, None)

    (record,) = pyfidelity_records(caplog)
    assert (
        record.getMessage()
        == "Ignoring unreadable session file fidelity_session.json: JSONDecodeError"
    )


def auth_with_a_session() -> Mock:
    session = SessionData(username=USERNAME, browser_state={}, fingerprint=None)
    return Mock(
        is_authenticated=True,
        check_credentials=AsyncMock(return_value=(USERNAME, PASSWORD)),
        read_open_device=AsyncMock(return_value=None),
        login=AsyncMock(),
        get_current_session_data=AsyncMock(return_value=session),
    )


@pytest.mark.asyncio
async def test_failed_save_on_close_warning_names_the_error_class(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    session_file = tmp_path / "private-dir" / "fidelity_session.json"
    client = FidelityAsyncClient(session_file_path=session_file)
    client._auth = auth_with_a_session()
    client._browser = Mock(context=object(), close=AsyncMock())
    client._keep_session = True
    denied = PermissionError(13, "Permission denied", str(session_file))

    with (
        patch("tempfile.mkstemp", side_effect=denied),
        caplog.at_level(logging.WARNING),
    ):
        await client.close()

    (record,) = pyfidelity_records(caplog)
    assert record.getMessage() == "Could not save session on close: SessionStateError"


@pytest.mark.asyncio
async def test_failed_save_after_a_login_warning_names_the_error_class(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    session_file = tmp_path / "private-dir" / "fidelity_session.json"
    client = FidelityAsyncClient(session_file_path=session_file)
    client._auth = auth_with_a_session()
    denied = PermissionError(13, "Permission denied", str(session_file))

    with (
        patch("tempfile.mkstemp", side_effect=denied),
        caplog.at_level(logging.WARNING),
    ):
        await client.login(USERNAME, PASSWORD)

    (record,) = pyfidelity_records(caplog)
    assert record.getMessage() == "Logged in, but could not save the session: SessionStateError"
