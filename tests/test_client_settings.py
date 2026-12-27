"""Unit tests for the settings each client owns: its options, the timeouts it refuses,
and which waits the two timeout options reach (#225).

These tests run offline - mocked browser, no credentials.
"""

import dataclasses
import importlib
import inspect
import json
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple
from unittest.mock import AsyncMock, Mock, call, patch

import pytest

from pyfidelity import (
    FidelityAsyncClient,
    Order,
    OrderAction,
    OrderType,
    TOTPCodeRequiredError,
    ValidationError,
)
from pyfidelity._pages import accounts as accounts_page
from pyfidelity._pages import login, preview, session, ticket
from pyfidelity._settings import ClientSettings
from pyfidelity.core import _page_fetch
from pyfidelity.core.browser import AsyncBrowserManager

pytestmark = pytest.mark.unit

FIRST: dict[str, Any] = {
    "headless": True,
    "timezone_id": "America/Chicago",
    "executable_path": "/opt/first/camoufox-bin",
    "page_load_timeout_ms": 1100,
    "element_timeout_ms": 1200,
}
SECOND: dict[str, Any] = {
    "headless": False,
    "timezone_id": "Asia/Kathmandu",
    "executable_path": "/opt/second/camoufox-bin",
    "page_load_timeout_ms": 2100,
    "element_timeout_ms": 2200,
}

# Well under every default, so a wait that follows an option can't pass for a fixed one.
SHORT: dict[str, Any] = {"page_load_timeout_ms": 50, "element_timeout_ms": 40}
LONG: dict[str, Any] = {"page_load_timeout_ms": 90000, "element_timeout_ms": 20000}

ACCOUNT = "Z12345678"


async def constructed(**options: Any) -> FidelityAsyncClient:
    return FidelityAsyncClient(**options)


both_ways_to_create = pytest.mark.parametrize(
    "create", [constructed, FidelityAsyncClient.open], ids=["constructor", "open"]
)
Create = Callable[..., Awaitable[FidelityAsyncClient]]


class Opened(NamedTuple):
    """A client on a mocked browser, with the mocks that record what it asked for."""

    client: FidelityAsyncClient
    launch: AsyncMock
    new_context: AsyncMock
    page: Mock
    account_option: Mock


async def answer_fetch(_script: str, request: dict[str, Any]) -> dict[str, Any]:
    """Answer an in-page request: the transfer page's HTML, or one account's balances."""
    if request["url"] == accounts_page.TRANSFER_URL:
        text = '<meta name="csrf-token" content="token">'
    else:
        text = json.dumps(
            {
                "brokerageAcctDetails": [
                    {
                        "acctNum": ACCOUNT,
                        "acctName": "Individual",
                        "balanceDetail": {"totalAcctVal": 1, "totalAcctCashToWithdraw": 1},
                    }
                ]
            }
        )
    return {
        "timedOut": False,
        "status": 200,
        "contentType": "text/html",
        "url": request["url"],
        "text": text,
    }


async def opened(**options: Any) -> Opened:
    """Start a client's browser on mocks.

    Every loading spinner shows, so each is waited for; the account option doesn't
    show until it is waited for.
    """
    account_option = Mock(
        is_visible=AsyncMock(return_value=False), wait_for=AsyncMock(), click=AsyncMock()
    )
    locator = Mock()
    locator.filter.return_value.first = account_option
    page = Mock(
        url=session.SUMMARY_URL,
        goto=AsyncMock(),
        reload=AsyncMock(),
        click=AsyncMock(),
        wait_for_load_state=AsyncMock(),
        wait_for_selector=AsyncMock(),
        is_visible=AsyncMock(return_value=True),
        evaluate=AsyncMock(side_effect=answer_fetch),
        locator=Mock(return_value=locator),
    )
    new_context = AsyncMock(return_value=Mock(new_page=AsyncMock(return_value=page)))
    launch = AsyncMock(return_value=Mock(new_context=new_context))
    # A named build needs no check that Camoufox fetched one.
    options.setdefault("executable_path", "/opt/camoufox-bin")
    client = FidelityAsyncClient(**options)
    with (
        patch("pyfidelity.core.browser.AsyncNewBrowser", launch),
        patch("pyfidelity.core.browser.async_playwright", return_value=Mock(start=AsyncMock())),
    ):
        await client.browser.start(fingerprint={"saved": True})
    return Opened(client, launch, new_context, page, account_option)


@pytest.fixture(autouse=True)
def pause() -> Iterator[AsyncMock]:
    """Record the pauses after a page load instead of sitting them out."""
    with patch("pyfidelity.core.browser.asyncio.sleep", AsyncMock()) as sleep:
        yield sleep


@pytest.mark.asyncio
async def test_two_open_clients_launch_and_wait_with_their_own_settings():
    clients = [await opened(**FIRST), await opened(**SECOND)]

    # One step of each client in turn, so that a setting they shared would show.
    for each in clients:
        await each.client.browser.goto(session.SUMMARY_URL)
    for each in clients:
        await _page_fetch.fetch(each.client.browser, ticket.TRADE_CONTAINER_URL)
    for each in clients:
        await each.client.trading._select_account(ACCOUNT)
    for each in clients:
        await each.client.browser.wait_for_selector(ticket.SYMBOL_INPUT)

    for each, options in zip(clients, (FIRST, SECOND), strict=True):
        page_load = options["page_load_timeout_ms"]
        element = options["element_timeout_ms"]
        assert each.launch.await_args is not None
        assert each.launch.await_args.kwargs["headless"] is options["headless"]
        assert each.launch.await_args.kwargs["executable_path"] == options["executable_path"]
        assert each.new_context.await_args is not None
        assert each.new_context.await_args.kwargs["timezone_id"] == options["timezone_id"]
        each.page.goto.assert_awaited_once_with(
            session.SUMMARY_URL, timeout=page_load, wait_until="load"
        )
        # Once for the navigation, once for the account selection's reload.
        assert (
            each.page.wait_for_load_state.await_args_list == [call("load", timeout=page_load)] * 2
        )
        assert {c.kwargs["timeout"] for c in each.page.wait_for_selector.await_args_list} == {
            element
        }
        assert {c.kwargs["timeout"] for c in each.page.click.await_args_list} == {element}
        assert each.page.evaluate.await_args.args[1]["timeoutMs"] == element
        each.account_option.wait_for.assert_awaited_once_with(timeout=element)
        each.account_option.click.assert_awaited_once_with(timeout=element)


@pytest.mark.parametrize(
    "create", [FidelityAsyncClient, FidelityAsyncClient.open], ids=["constructor", "open"]
)
def test_every_option_is_keyword_only_with_the_same_default(create: Callable[..., Any]):
    parameters = inspect.signature(create).parameters.values()

    assert {p.name: p.default for p in parameters} == {
        "headless": True,
        "timezone_id": None,
        "executable_path": None,
        "page_load_timeout_ms": 60000,
        "element_timeout_ms": 10000,
        "session_file_path": None,
    }
    with pytest.raises(TypeError, match="positional"):
        create(True)


@both_ways_to_create
@pytest.mark.asyncio
async def test_each_option_reaches_the_client(create: Create, tmp_path: Path):
    client = await create(**SECOND, session_file_path=tmp_path / "session.json")

    assert client.browser.settings == ClientSettings(**SECOND)
    assert client.session_file_path == tmp_path / "session.json"


@pytest.mark.asyncio
async def test_a_client_created_without_options_has_the_default_settings():
    assert FidelityAsyncClient().browser.settings == ClientSettings()
    assert (await FidelityAsyncClient.open()).browser.settings == ClientSettings()


@pytest.mark.parametrize("name", list(FIRST))
def test_a_setting_cannot_be_reassigned(name: str):
    settings = ClientSettings(**FIRST)

    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(settings, name, SECOND[name])

    assert settings == ClientSettings(**FIRST)


@pytest.mark.parametrize("name", list(FIRST))
def test_settings_compare_by_every_value(name: str):
    assert ClientSettings(**FIRST) == ClientSettings(**FIRST)
    assert ClientSettings(**FIRST) != ClientSettings(**FIRST | {name: SECOND[name]})


def test_the_browser_manager_needs_settings():
    with pytest.raises(TypeError, match="settings"):
        AsyncBrowserManager()  # pyright: ignore[reportCallIssue]


@both_ways_to_create
@pytest.mark.parametrize("name", ["page_load_timeout_ms", "element_timeout_ms"])
@pytest.mark.parametrize("value", [0, -1, True, 1.5, "5000", None], ids=repr)
@pytest.mark.asyncio
async def test_a_timeout_that_is_no_positive_whole_number_is_refused(
    create: Create, name: str, value: object
):
    with (
        patch("pyfidelity.async_client.AsyncBrowserManager") as manager,
        pytest.raises(ValidationError, match=f"{name} must be a positive whole number"),
    ):
        await create(**{name: value})

    manager.assert_not_called()


@both_ways_to_create
@pytest.mark.parametrize("name", ["page_load_timeout_ms", "element_timeout_ms"])
@pytest.mark.asyncio
async def test_a_timeout_of_one_millisecond_is_accepted(create: Create, name: str):
    client = await create(**{name: 1})

    assert getattr(client.browser.settings, name) == 1


def spinner_waits(timeout: int) -> list[Any]:
    return [call(s, timeout=timeout, state="hidden") for s in session.LOADING_SPINNERS]


@pytest.mark.parametrize(
    ("options", "page_load", "element"),
    [(SHORT, 60000, 10000), (LONG, 90000, 20000)],
    ids=["short-options", "long-options"],
)
@pytest.mark.asyncio
async def test_no_option_shortens_a_wait_from_the_place_order_click_on(
    pause: AsyncMock, options: dict[str, Any], page_load: int, element: int
):
    """Giving up early there would report an order Fidelity received as failed, and a
    retry would place it twice."""
    client, *_, page, _ = await opened(**options)
    order = Order(
        account_number=ACCOUNT,
        symbol="AAPL",
        quantity=Decimal(1),
        action=OrderAction.BUY,
        order_type=OrderType.MARKET,
        dry=False,
    )

    await client.trading._execute_order(order)

    page.click.assert_awaited_once_with(preview.PLACE_ORDER_BUTTON, timeout=element, force=False)
    page.wait_for_load_state.assert_awaited_once_with("load", timeout=page_load)
    assert page.wait_for_selector.await_args_list == [
        *spinner_waits(element),
        call(preview.SUCCESS_MESSAGE, timeout=45000, state="visible"),
    ]
    pause.assert_awaited_once_with(3)


@pytest.mark.asyncio
async def test_the_waits_of_the_preview_follow_short_options():
    client, *_, page, _ = await opened(**SHORT)

    await client.trading._preview_order()

    element = SHORT["element_timeout_ms"]
    page.click.assert_awaited_once_with(preview.PREVIEW_BUTTON, timeout=element, force=False)
    page.wait_for_load_state.assert_awaited_once_with("load", timeout=SHORT["page_load_timeout_ms"])
    assert page.wait_for_selector.await_args_list == spinner_waits(element)


@pytest.mark.asyncio
async def test_no_option_reaches_the_account_requests_wait():
    client, *_, page, _ = await opened(**SHORT)

    await client.accounts.get_simple_accounts()

    requests = [c.args[1] for c in page.evaluate.await_args_list]
    assert [(r["url"], r["timeoutMs"]) for r in requests] == [
        (accounts_page.TRANSFER_URL, SHORT["element_timeout_ms"]),
        (accounts_page.TRANSFER_ELIGIBILITY_FROM_URL, 30000),
    ]


@pytest.mark.asyncio
async def test_no_option_reaches_the_2fa_widgets_wait():
    client, *_, page, _ = await opened(**SHORT)
    page.url = login.LOGIN_URL

    with pytest.raises(TOTPCodeRequiredError):
        await client.auth._handle_2fa(save_device=False)

    page.wait_for_selector.assert_awaited_once_with(
        login.TWO_FACTOR_WIDGET, timeout=5000, state="visible"
    )


LAUNCH_A_DEFAULT_CLIENT = """
import asyncio
from unittest.mock import AsyncMock, Mock, patch
from pyfidelity import FidelityAsyncClient

launch = AsyncMock(return_value=Mock(new_context=AsyncMock()))
client = FidelityAsyncClient(executable_path="/opt/camoufox-bin")
with (
    patch("pyfidelity.core.browser.AsyncNewBrowser", launch),
    patch("pyfidelity.core.browser.async_playwright", return_value=Mock(start=AsyncMock())),
):
    asyncio.run(client.browser.start(fingerprint={"saved": True}))
print(launch.await_args.kwargs["headless"])
"""


def test_fidelity_headless_in_the_environment_changes_nothing():
    """Set before Python starts, so a read at import would show too."""
    result = subprocess.run(  # noqa: S603 -- this file's own script
        [sys.executable, "-c", LAUNCH_A_DEFAULT_CLIENT],
        env=os.environ | {"FIDELITY_HEADLESS": "false"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert (result.stdout.strip(), result.returncode) == ("True", 0), result.stderr


def test_there_is_no_config_module():
    with pytest.raises(ModuleNotFoundError, match=r"pyfidelity\.config"):
        importlib.import_module("pyfidelity.config")
