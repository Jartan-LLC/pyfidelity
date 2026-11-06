"""Unit tests for the Camoufox browser manager.

Fidelity rate-limits logins it scores as automated or as coming from an unknown
device. These tests check that a saved fingerprint makes a later launch present
the same device, that the browser looks like a consistent Firefox, that it
reports the time zone it is given, and that login fields are typed key by key.

The launch tests start the locally fetched Camoufox browser and open at most a
data: URL - no network, no credentials - and skip when it was never fetched
(`python -m camoufox fetch`).
"""

from unittest.mock import AsyncMock, Mock, patch

import pytest
from camoufox.fingerprints import generate_fingerprint

from pyfidelity import FidelityAsyncClient
from pyfidelity.config import config
from pyfidelity.core.browser import AsyncBrowserManager, host_os
from pyfidelity.exceptions import BrowserError

PAGE = "data:text/html,<title>device</title>"

DEVICE_JS = """() => ({
    userAgent: navigator.userAgent,
    platform: navigator.platform,
    oscpu: navigator.oscpu,
    vendor: navigator.vendor,
    languages: navigator.languages,
    hardwareConcurrency: navigator.hardwareConcurrency,
    plugins: navigator.plugins.length,
    screen: [screen.width, screen.height, screen.colorDepth],
    window: [outerWidth, outerHeight],
    hasWindowChrome: typeof window.chrome !== "undefined",
    webdriver: navigator.webdriver,
    timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    januaryOffset: new Date(Date.UTC(2026, 0, 15)).getTimezoneOffset(),
})"""


def skip_if_camoufox_not_fetched(error):
    """Skip the test when `error` is start() failing for a never-fetched browser."""
    if type(error.__cause__).__name__ == "CamoufoxNotInstalled":
        pytest.skip("Camoufox browser not fetched (python -m camoufox fetch)")


async def read_device(fingerprint, timezone_id=None):
    """Launch Camoufox as pyfidelity does and return what page scripts see."""
    manager = AsyncBrowserManager(headless=True, timezone_id=timezone_id)
    try:
        await manager.start(fingerprint=fingerprint)
    except BrowserError as e:
        skip_if_camoufox_not_fetched(e)
        raise
    try:
        await manager.page.goto(PAGE)
        device = await manager.page.evaluate(DEVICE_JS)
        device["engine_version"] = manager.browser.version
        return device
    finally:
        await manager.close()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_same_fingerprint_presents_same_device():
    """Two launches from one saved fingerprint look like one device.

    Screen and window size are what vary between fingerprints on a given host
    (the OS, engine and rendering are the host's), so a launch that ignored the
    saved fingerprint would differ there.
    """
    fingerprint = generate_fingerprint(os=host_os())

    first = await read_device(fingerprint)
    second = await read_device(fingerprint)

    assert first == second


@pytest.mark.unit
@pytest.mark.asyncio
async def test_presents_consistent_firefox():
    """No automation flag, no Chrome traits, and a user agent naming the engine."""
    device = await read_device(generate_fingerprint(os=host_os()))

    major = device["engine_version"].split(".")[0]
    assert device["webdriver"] is False
    assert device["hasWindowChrome"] is False
    assert device["vendor"] == ""
    assert f"Firefox/{major}." in device["userAgent"]
    assert device["oscpu"] in device["userAgent"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_pages_report_the_given_time_zone():
    """Dates and Intl in the page follow timezone_id, not the host's zone.

    Kathmandu's UTC+5:45 is an unlikely zone for the machine running the tests,
    so a launch that ignored the setting would report another.
    """
    device = await read_device(
        generate_fingerprint(os=host_os()), timezone_id="Asia/Kathmandu"
    )

    assert device["timeZone"] == "Asia/Kathmandu"
    assert device["januaryOffset"] == -345


@pytest.mark.unit
@pytest.mark.asyncio
async def test_unknown_time_zone_fails_the_start():
    """Firefox rejects a zone it does not know, so a mistyped one cannot leave
    pages on the host's zone unnoticed."""
    manager = AsyncBrowserManager(headless=True, timezone_id="Not/AZone")
    try:
        with pytest.raises(BrowserError) as excinfo:
            await manager.start()
        skip_if_camoufox_not_fetched(excinfo.value)
    finally:
        await manager.close()

    assert "Not/AZone" in str(excinfo.value.__cause__)


async def start_with_mocked_launch(manager):
    """Start `manager` on a mocked, closeable browser; return its new_context."""
    context = Mock(new_page=AsyncMock(), close=AsyncMock())
    new_context = AsyncMock(return_value=context)
    launch = AsyncMock(return_value=Mock(new_context=new_context, close=AsyncMock()))
    playwright = Mock(start=AsyncMock())

    with patch("pyfidelity.core.browser.AsyncNewBrowser", launch), patch(
        "pyfidelity.core.browser.async_playwright", return_value=playwright
    ):
        await manager.start(fingerprint={"saved": True})
    return new_context


@pytest.mark.unit
@pytest.mark.asyncio
async def test_unset_time_zone_leaves_the_hosts():
    """Without timezone_id the context gets none, so pages see the host's zone."""
    new_context = await start_with_mocked_launch(AsyncBrowserManager(headless=True))

    assert new_context.await_args.kwargs["timezone_id"] is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_client_time_zone_reaches_the_browser_context():
    """open() passes timezone_id through the client to the browser context."""
    client = await FidelityAsyncClient.open(timezone_id="America/Chicago")
    try:
        new_context = await start_with_mocked_launch(client.browser)
    finally:
        await client.close()

    assert new_context.await_args.kwargs["timezone_id"] == "America/Chicago"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_type_text_types_each_key_after_clearing_the_field():
    page = Mock(click=AsyncMock(), fill=AsyncMock(), keyboard=Mock(type=AsyncMock()))
    manager = AsyncBrowserManager(headless=True)
    manager.page = page

    with patch("pyfidelity.core.browser.asyncio.sleep", AsyncMock()) as sleep:
        await manager.type_text("#field", "abc")

    timeout = config.timeouts.element_wait
    page.click.assert_awaited_once_with("#field", timeout=timeout)
    page.fill.assert_awaited_once_with("#field", "", timeout=timeout)
    assert [c.args[0] for c in page.keyboard.type.await_args_list] == ["a", "b", "c"]
    delays = [c.args[0] for c in sleep.await_args_list]
    assert len(delays) == 3 and all(0.06 <= d <= 0.22 for d in delays)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_launch_keeps_the_cursor_direct():
    """Camoufox's humanized cursor stays off: its curved paths hover Fidelity's
    top navigation, whose submenu then covers the trade ticket's controls."""
    context = Mock(new_page=AsyncMock())
    launch = AsyncMock(return_value=Mock(new_context=AsyncMock(return_value=context)))
    playwright = Mock(start=AsyncMock())

    with patch("pyfidelity.core.browser.AsyncNewBrowser", launch), patch(
        "pyfidelity.core.browser.async_playwright", return_value=playwright
    ):
        await AsyncBrowserManager(headless=True).start(fingerprint={"saved": True})

    assert launch.await_args.kwargs["humanize"] is False


@pytest.mark.unit
@pytest.mark.asyncio
async def test_type_text_requires_started_browser():
    manager = AsyncBrowserManager(headless=True)

    with pytest.raises(BrowserError) as excinfo:
        await manager.type_text("#field", "abc")

    assert excinfo.value.context["not_initialized"] is True
