"""Unit tests for the Camoufox browser manager.

Fidelity rate-limits logins it scores as automated or as coming from an unknown
device. These tests check that a saved fingerprint makes a later launch present
the same device and that the browser looks like a consistent Firefox.

The launch tests start the locally fetched Camoufox browser against a data: URL
- no network, no credentials - and skip when it was never fetched
(`python -m camoufox fetch`).
"""

import pytest
from camoufox.fingerprints import generate_fingerprint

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
})"""


async def read_device(fingerprint):
    """Launch Camoufox as pyfidelity does and return what page scripts see."""
    manager = AsyncBrowserManager(headless=True)
    try:
        await manager.start(fingerprint=fingerprint)
    except BrowserError as e:
        if type(e.__cause__).__name__ == "CamoufoxNotInstalled":
            pytest.skip("Camoufox browser not fetched (python -m camoufox fetch)")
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
