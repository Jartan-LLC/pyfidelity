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
from collections.abc import Iterator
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
    ValidationError,
)
from pyfidelity._core import _page_fetch
from pyfidelity._core._preview_check import check_preview
from pyfidelity._core._ticket_entry import EnteredOrder
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity._pages import accounts as accounts_page
from pyfidelity._pages import preview, session, ticket
from pyfidelity._settings import ClientSettings
from tests.mocked_ticket import preview_rows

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
ORDER = Order(
    account_number=ACCOUNT,
    symbol="NOK",
    quantity=Decimal(1),
    action=OrderAction.BUY,
    order_type=OrderType.MARKET,
)
ENTERED = EnteredOrder(
    account_number=ACCOUNT,
    symbol="NOK",
    action=OrderAction.BUY,
    quantity=Decimal(1),
    order_type=OrderType.MARKET,
    limit_price=None,
    time_in_force="Day",
)


class Opened(NamedTuple):
    """A client on a mocked browser, with the mocks that record what it asked for."""

    client: FidelityAsyncClient
    launch: AsyncMock
    new_context: AsyncMock
    page: Mock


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

    Every loading spinner shows, so each is waited for.
    """
    page = Mock(
        url=session.SUMMARY_URL,
        goto=AsyncMock(),
        reload=AsyncMock(),
        click=AsyncMock(),
        wait_for_load_state=AsyncMock(),
        wait_for_selector=AsyncMock(),
        is_visible=AsyncMock(return_value=True),
        evaluate=AsyncMock(side_effect=answer_fetch),
    )
    new_context = AsyncMock(return_value=Mock(new_page=AsyncMock(return_value=page)))
    launch = AsyncMock(return_value=Mock(new_context=new_context))
    # A named build needs no check that Camoufox fetched one.
    options.setdefault("executable_path", "/opt/camoufox-bin")
    client = FidelityAsyncClient(**options)
    with (
        patch("pyfidelity._core.browser.AsyncNewBrowser", launch),
        patch("pyfidelity._core.browser.async_playwright", return_value=Mock(start=AsyncMock())),
    ):
        await client._browser.start(fingerprint={"saved": True})
    return Opened(client, launch, new_context, page)


@pytest.fixture(autouse=True)
def pause() -> Iterator[AsyncMock]:
    """Record the pauses after a page load instead of sitting them out."""
    with patch("pyfidelity._core.browser.asyncio.sleep", AsyncMock()) as sleep:
        yield sleep


@pytest.mark.asyncio
async def test_two_open_clients_launch_and_wait_with_their_own_settings():
    clients = [await opened(**FIRST), await opened(**SECOND)]

    # One step of each client in turn, so that a setting they shared would show.
    for each in clients:
        await each.client._browser.goto(session.SUMMARY_URL)
    for each in clients:
        await _page_fetch.fetch(each.client._browser, ticket.TRADE_CONTAINER_URL)
    for each in clients:
        await each.client._browser.reload_page()
    for each in clients:
        await each.client._browser.click(ticket.ACCOUNT_DROPDOWN)
    for each in clients:
        await each.client._browser.wait_for_selector(ticket.SYMBOL_INPUT)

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
        # Once for the navigation, once for the reload.
        assert (
            each.page.wait_for_load_state.await_args_list == [call("load", timeout=page_load)] * 2
        )
        assert {c.kwargs["timeout"] for c in each.page.wait_for_selector.await_args_list} == {
            element
        }
        assert {c.kwargs["timeout"] for c in each.page.click.await_args_list} == {element}
        assert each.page.evaluate.await_args.args[1]["timeoutMs"] == element


def test_every_option_is_keyword_only_with_its_default():
    parameters = inspect.signature(FidelityAsyncClient).parameters.values()

    assert {p.name: p.default for p in parameters} == {
        "headless": True,
        "timezone_id": None,
        "executable_path": None,
        "page_load_timeout_ms": 60000,
        "element_timeout_ms": 10000,
        "session_file_path": None,
    }
    with pytest.raises(TypeError, match="positional"):
        FidelityAsyncClient(True)  # pyright: ignore[reportCallIssue]


def test_each_option_reaches_the_client(tmp_path: Path):
    client = FidelityAsyncClient(**SECOND, session_file_path=tmp_path / "session.json")

    assert client._browser.settings == ClientSettings(**SECOND)
    assert client.session_file_path == tmp_path / "session.json"


def test_a_client_created_without_options_has_the_default_settings():
    assert FidelityAsyncClient()._browser.settings == ClientSettings()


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


@pytest.mark.parametrize("name", ["page_load_timeout_ms", "element_timeout_ms"])
@pytest.mark.parametrize("value", [0, -1, True, 1.5, "5000", None], ids=repr)
def test_a_timeout_that_is_no_positive_whole_number_is_refused(name: str, value: object):
    with (
        patch("pyfidelity.async_client.AsyncBrowserManager") as manager,
        pytest.raises(ValidationError, match=f"{name} must be a positive whole number"),
    ):
        FidelityAsyncClient(**{name: value})  # pyright: ignore[reportArgumentType]

    manager.assert_not_called()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("headless", "false"),
        ("headless", 0),
        ("headless", None),
        ("session_file_path", 123),
        ("session_file_path", b"session.json"),
    ],
    ids=repr,
)
def test_an_option_of_another_type_is_refused(name: str, value: object):
    with (
        patch("pyfidelity.async_client.AsyncBrowserManager") as manager,
        pytest.raises(ValidationError, match=f"^{name} must be "),
    ):
        FidelityAsyncClient(**{name: value})  # pyright: ignore[reportArgumentType]

    manager.assert_not_called()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("headless", False),
        ("session_file_path", "session.json"),
        ("session_file_path", Path("session.json")),
    ],
    ids=repr,
)
def test_an_option_of_its_own_type_is_accepted(name: str, value: object):
    FidelityAsyncClient(**{name: value})  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize("name", ["page_load_timeout_ms", "element_timeout_ms"])
def test_a_timeout_of_one_millisecond_is_accepted(name: str):
    client = FidelityAsyncClient(**{name: 1})  # pyright: ignore[reportArgumentType]

    assert getattr(client._browser.settings, name) == 1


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
    client, *_, page = await opened(**options)
    await client._trading._execute_order(dataclasses.replace(ORDER, dry=False), ENTERED)

    page.click.assert_awaited_once_with(
        preview.VISIBLE_PLACE_ORDER_BUTTON, timeout=element, force=False
    )
    page.wait_for_load_state.assert_awaited_once_with("load", timeout=page_load)
    assert page.wait_for_selector.await_args_list == [
        *spinner_waits(element),
        call(preview.SUCCESS_MESSAGE, timeout=45000, state="visible"),
    ]
    pause.assert_awaited_once_with(3)


@pytest.mark.asyncio
async def test_the_waits_of_the_preview_follow_short_options():
    client, *_, page = await opened(**SHORT)

    def only_spinners(selector: str) -> bool:
        return selector in session.LOADING_SPINNERS

    page.is_visible = AsyncMock(side_effect=only_spinners)
    rows = [[label, value] for label, value in preview_rows(ORDER).items()]
    page.locator = Mock(return_value=Mock(evaluate_all=AsyncMock(return_value=[rows])))

    await check_preview(client._browser, ENTERED)

    element = SHORT["element_timeout_ms"]
    page.click.assert_awaited_once_with(preview.PREVIEW_BUTTON, timeout=element, force=False)
    page_load = call("load", timeout=SHORT["page_load_timeout_ms"])
    assert page.wait_for_load_state.await_args_list == [page_load] * 2
    assert page.wait_for_selector.await_args_list == [
        *spinner_waits(element),
        call(preview.PLACE_ORDER_OR_ERROR, timeout=element, state="visible"),
        *spinner_waits(element),
    ]


@pytest.mark.asyncio
async def test_no_option_reaches_the_account_requests_wait():
    client, *_, page = await opened(**SHORT)

    await client._accounts.get_simple_accounts()

    requests = [c.args[1] for c in page.evaluate.await_args_list]
    assert [(r["url"], r["timeoutMs"]) for r in requests] == [
        (accounts_page.TRANSFER_URL, SHORT["element_timeout_ms"]),
        (accounts_page.TRANSFER_ELIGIBILITY_FROM_URL, 30000),
    ]


LAUNCH_A_DEFAULT_CLIENT = """
import asyncio
from unittest.mock import AsyncMock, Mock, patch
from pyfidelity import FidelityAsyncClient

launch = AsyncMock(return_value=Mock(new_context=AsyncMock()))
client = FidelityAsyncClient(executable_path="/opt/camoufox-bin")
with (
    patch("pyfidelity._core.browser.AsyncNewBrowser", launch),
    patch("pyfidelity._core.browser.async_playwright", return_value=Mock(start=AsyncMock())),
):
    asyncio.run(client._browser.start(fingerprint={"saved": True}))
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


def test_a_tilde_in_the_session_path_is_expanded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(tmp_path))

    client = FidelityAsyncClient(session_file_path="~/session.json")

    assert client.session_file_path == tmp_path / "session.json"


def test_there_is_no_config_module():
    with pytest.raises(ModuleNotFoundError, match=r"pyfidelity\.config"):
        importlib.import_module("pyfidelity.config")
