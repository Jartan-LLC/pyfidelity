"""Unit tests for the Camoufox browser manager.

Fidelity rate-limits logins it scores as automated or as coming from an unknown
device. These tests check that a saved fingerprint makes a later launch present
the same device, that the browser looks like a consistent Firefox, that it
reports the time zone it is given, that it launches a build kept outside
Camoufox's cache folder, that a missing browser fails the start instead of being
downloaded, and that login fields are typed key by key.

The launch tests start the locally fetched Camoufox browser and open at most a
data: URL - no network, no credentials - and skip when it was never fetched
(`python -m camoufox fetch`). No test downloads the browser.
"""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest
from camoufox.exceptions import CamoufoxNotInstalled, UnsupportedVersion
from camoufox.fingerprints import generate_fingerprint
from camoufox.pkgman import camoufox_path, launch_path

from pyfidelity import FidelityAsyncClient
from pyfidelity._core.browser import (
    AsyncBrowserManager,
    host_os,
    require_fetched_browser,
)
from pyfidelity._settings import ClientSettings
from pyfidelity.exceptions import BrowserError
from tests import camoufox_not_fetched, skip_if_camoufox_not_fetched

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


async def read_device(
    fingerprint: dict[str, Any], timezone_id: str | None = None
) -> dict[str, Any]:
    """Launch Camoufox as pyfidelity does and return what page scripts see."""
    manager = AsyncBrowserManager(ClientSettings(timezone_id=timezone_id))
    try:
        await manager.start(fingerprint=fingerprint)
    except BrowserError as e:
        skip_if_camoufox_not_fetched(e)
        raise
    try:
        assert manager.page is not None
        assert manager.browser is not None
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
    device = await read_device(generate_fingerprint(os=host_os()), timezone_id="Asia/Kathmandu")

    assert device["timeZone"] == "Asia/Kathmandu"
    assert device["januaryOffset"] == -345


@pytest.mark.unit
@pytest.mark.asyncio
async def test_unknown_time_zone_fails_the_start():
    """Firefox rejects a zone it does not know, so a mistyped one cannot leave
    pages on the host's zone unnoticed."""
    manager = AsyncBrowserManager(ClientSettings(timezone_id="Not/AZone"))
    try:
        with pytest.raises(BrowserError) as excinfo:
            await manager.start()
        skip_if_camoufox_not_fetched(excinfo.value)
    finally:
        await manager.close()

    assert "Not/AZone" in str(excinfo.value.__cause__)


async def start_with_mocked_launch(
    manager: AsyncBrowserManager, find_browser: Mock | None = None
) -> AsyncMock:
    """Start `manager` on a mocked, closeable browser; return the mocked launch.

    `find_browser` stands in for Camoufox's lookup of its fetched browser, so the
    test does not depend on what this machine has fetched; by default it finds
    one.
    """
    context = Mock(new_page=AsyncMock(), close=AsyncMock())
    new_context = AsyncMock(return_value=context)
    launch = AsyncMock(return_value=Mock(new_context=new_context, close=AsyncMock()))
    playwright = Mock(start=AsyncMock())

    with (
        patch("pyfidelity._core.browser.AsyncNewBrowser", launch),
        patch("pyfidelity._core.browser.async_playwright", return_value=playwright),
        patch("camoufox.pkgman.camoufox_path", find_browser or Mock()),
    ):
        await manager.start(fingerprint={"saved": True})
    return launch


@pytest.mark.unit
@pytest.mark.asyncio
async def test_unset_time_zone_leaves_the_hosts():
    """Without timezone_id the context gets none, so pages see the host's zone."""
    launch = await start_with_mocked_launch(AsyncBrowserManager(ClientSettings()))

    new_context = launch.return_value.new_context
    assert new_context.await_args.kwargs["timezone_id"] is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_client_time_zone_reaches_the_browser_context():
    """The client passes timezone_id to the browser context."""
    client = FidelityAsyncClient(timezone_id="America/Chicago")
    try:
        launch = await start_with_mocked_launch(client._browser)
    finally:
        await client.close()

    new_context = launch.return_value.new_context
    assert new_context.await_args.kwargs["timezone_id"] == "America/Chicago"


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("executable_path", [None, "", "  "])
async def test_unset_executable_path_launches_the_fetched_browser(
    monkeypatch: pytest.MonkeyPatch, executable_path: str | None
):
    """Without executable_path Camoufox resolves the browser itself, once
    pyfidelity has checked, without downloading, that one was fetched. A blank
    string counts as unset."""
    monkeypatch.delenv("CAMOUFOX_EXECUTABLE_PATH", raising=False)
    find_browser = Mock()

    launch = await start_with_mocked_launch(
        AsyncBrowserManager(ClientSettings(executable_path=executable_path)),
        find_browser,
    )

    assert launch.await_args is not None
    assert launch.await_args.kwargs["executable_path"] is None
    find_browser.assert_called_once_with(download_if_missing=False)


@pytest.mark.unit
@pytest.mark.parametrize("executable_path", ["", "  "])
def test_blank_executable_path_gets_the_fetch_check(
    monkeypatch: pytest.MonkeyPatch, executable_path: str
):
    """require_fetched_browser() treats a blank string as unset, as the manager
    does, so it checks the fetched browser instead of skipping the check."""
    monkeypatch.delenv("CAMOUFOX_EXECUTABLE_PATH", raising=False)
    missing = Mock(side_effect=CamoufoxNotInstalled("nothing fetched"))

    with patch("camoufox.pkgman.camoufox_path", missing), pytest.raises(BrowserError):
        require_fetched_browser(executable_path)


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "executable_path", ["/opt/app/camoufox-bin", Path("/opt/app/camoufox-bin")]
)
async def test_client_executable_path_reaches_the_launch(executable_path: str | Path):
    """The client passes executable_path, a str or a Path, to Camoufox's
    launch, and the cache folder is not consulted for a build the
    caller named."""
    client = FidelityAsyncClient(executable_path=executable_path)
    find_browser = Mock()
    try:
        launch = await start_with_mocked_launch(client._browser, find_browser)
    finally:
        await client.close()

    assert launch.await_args is not None
    assert launch.await_args.kwargs["executable_path"] is executable_path
    find_browser.assert_not_called()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_build_named_in_camoufoxs_variable_launches_with_nothing_fetched(
    monkeypatch: pytest.MonkeyPatch,
):
    """Camoufox launches the build its own variable names, so an empty cache
    folder is no reason to refuse; Camoufox reads the variable, not pyfidelity."""
    monkeypatch.setenv("CAMOUFOX_EXECUTABLE_PATH", "/opt/ci/camoufox-bin")
    find_browser = Mock(side_effect=CamoufoxNotInstalled("nothing fetched"))

    launch = await start_with_mocked_launch(AsyncBrowserManager(ClientSettings()), find_browser)

    assert launch.await_args is not None
    assert launch.await_args.kwargs["executable_path"] is None


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        Mock(return_value={}),
        Mock(side_effect=RuntimeError("CAMOUFOX_EXECUTABLE_PATH names a binary too")),
        Mock(side_effect=ValueError("browser= is no longer supported")),
    ],
    ids=["returns", "another-type", "variable-not-named"],
)
async def test_unknown_answer_from_camoufox_fails_the_start(
    monkeypatch: pytest.MonkeyPatch, answer: Mock
):
    """An answer pyfidelity doesn't know refuses the start, even with the
    variable set: launching could make Camoufox download a browser."""
    monkeypatch.setenv("CAMOUFOX_EXECUTABLE_PATH", "/opt/ci/camoufox-bin")
    missing = CamoufoxNotInstalled("nothing fetched")

    with patch("camoufox.launch_options", answer), pytest.raises(BrowserError) as excinfo:
        await start_with_mocked_launch(
            AsyncBrowserManager(ClientSettings()), Mock(side_effect=missing)
        )

    answer.assert_called_once()
    assert excinfo.value.context["browser_not_fetched"] is True
    assert excinfo.value.__cause__ is missing


@pytest.mark.unit
@pytest.mark.asyncio
async def test_fetched_browser_starts_without_asking_camoufox_for_a_named_build():
    """A usable fetched build settles the check, so a normal start does no more."""
    with patch("camoufox.launch_options") as launch_options:
        await start_with_mocked_launch(AsyncBrowserManager(ClientSettings()))

    launch_options.assert_not_called()


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "missing",
    [
        CamoufoxNotInstalled("official/stable is not installed."),
        UnsupportedVersion("Camoufox executable is outdated."),
    ],
)
@pytest.mark.parametrize("variable", [None, "", "  "])
async def test_missing_browser_fails_the_start_before_launching(
    monkeypatch: pytest.MonkeyPatch, missing: Exception, variable: str | None
):
    """Where Camoufox would download a browser, start() raises BrowserError
    instead, before Playwright starts, so the manager can be started again.
    Camoufox takes a blank CAMOUFOX_EXECUTABLE_PATH as unset."""
    if variable is None:
        monkeypatch.delenv("CAMOUFOX_EXECUTABLE_PATH", raising=False)
    else:
        monkeypatch.setenv("CAMOUFOX_EXECUTABLE_PATH", variable)
    manager = AsyncBrowserManager(ClientSettings())
    launch = AsyncMock()

    with (
        patch("pyfidelity._core.browser.AsyncNewBrowser", launch),
        patch("pyfidelity._core.browser.async_playwright") as playwright,
        patch("camoufox.pkgman.camoufox_path", Mock(side_effect=missing)),
        pytest.raises(BrowserError) as excinfo,
    ):
        await manager.start()

    assert "python -m camoufox fetch" in str(excinfo.value)
    assert excinfo.value.context["browser_not_fetched"] is True
    assert excinfo.value.__cause__ is missing
    playwright.assert_not_called()
    launch.assert_not_called()
    await start_with_mocked_launch(manager)
    await manager.close()


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("launch_error", "raised"),
    [
        (RuntimeError("executable doesn't exist"), BrowserError),
        (asyncio.CancelledError(), asyncio.CancelledError),
    ],
)
async def test_failed_launch_leaves_the_manager_startable(
    launch_error: BaseException, raised: type[BaseException]
):
    """A launch that fails after Playwright started, as one from an
    executable_path that does not exist does, or that is cancelled, stops
    Playwright again, so start() can be called again without close()."""
    manager = AsyncBrowserManager(ClientSettings(executable_path="/missing/camoufox"))
    playwright = Mock(stop=AsyncMock())
    failed_launch = AsyncMock(side_effect=launch_error)

    with (
        patch("pyfidelity._core.browser.AsyncNewBrowser", failed_launch),
        patch(
            "pyfidelity._core.browser.async_playwright",
            return_value=Mock(start=AsyncMock(return_value=playwright)),
        ),
        pytest.raises(raised),
    ):
        await manager.start()

    playwright.stop.assert_awaited_once()
    await start_with_mocked_launch(manager)
    await manager.close()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_failed_cleanup_still_leaves_the_manager_startable():
    """When stopping Playwright fails too, the caller gets the launch's error,
    and start() can still be called again."""
    manager = AsyncBrowserManager(ClientSettings(executable_path="/missing/camoufox"))
    launch_error = RuntimeError("executable doesn't exist")
    playwright = Mock(stop=AsyncMock(side_effect=RuntimeError("driver gone")))

    with (
        patch("pyfidelity._core.browser.AsyncNewBrowser", AsyncMock(side_effect=launch_error)),
        patch(
            "pyfidelity._core.browser.async_playwright",
            return_value=Mock(start=AsyncMock(return_value=playwright)),
        ),
        pytest.raises(BrowserError) as excinfo,
    ):
        await manager.start()

    assert excinfo.value.__cause__ is launch_error
    await start_with_mocked_launch(manager)
    await manager.close()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_close_stops_playwright_when_closing_the_browser_fails():
    """close() raises the browser's failure but still stops Playwright and
    clears the manager."""
    manager = AsyncBrowserManager(ClientSettings())
    playwright = Mock(stop=AsyncMock())
    manager.playwright = playwright
    manager.browser = Mock(close=AsyncMock(side_effect=RuntimeError("crashed")))

    with pytest.raises(BrowserError):
        await manager.close()

    playwright.stop.assert_awaited_once()
    assert manager.playwright is None
    assert manager.browser is None


def run_with_empty_camoufox_cache(
    cache_home: Path, script: str, *args: str, extra_env: dict[str, str] | None = None
) -> Any:
    """Run `script` in a Python whose Camoufox cache folder is the empty
    `cache_home`, and return the JSON it prints.

    Camoufox fixes its cache folder at import from XDG_CACHE_HOME, so a fresh
    process is the way to give it another one. Its browser download is replaced
    by one that raises, so the test cannot download the browser if the check
    fails.
    CAMOUFOX_EXECUTABLE_PATH is dropped from the inherited environment;
    `extra_env` sets variables for the script.
    """
    guard = (
        "import camoufox.pkgman\n"
        "def refuse(*args, **kwargs):\n"
        "    raise AssertionError('Camoufox tried to download the browser')\n"
        "camoufox.pkgman.CamoufoxFetcher.install = refuse\n"
    )
    env = dict(os.environ, XDG_CACHE_HOME=str(cache_home))
    env.pop("CAMOUFOX_EXECUTABLE_PATH", None)
    env.update(extra_env or {})
    # This checkout's pyfidelity under src/, not whichever one is installed.
    env["PYTHONPATH"] = os.pathsep.join(
        filter(
            None,
            [str(Path(__file__).resolve().parents[1] / "src"), env.get("PYTHONPATH")],
        )
    )
    # This interpreter running the test's own script; the return code is asserted below.
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", guard + script, *args],
        cwd=cache_home,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


linux_only = pytest.mark.skipif(
    sys.platform != "linux",
    reason="Camoufox's cache folder follows XDG_CACHE_HOME only on Linux",
)

START_WITHOUT_BROWSER = """
import asyncio, json
from pyfidelity._settings import ClientSettings
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity.exceptions import BrowserError

async def main():
    manager = AsyncBrowserManager(ClientSettings())
    try:
        await manager.start()
    except BrowserError as e:
        return {"error": str(e), "cause": type(e.__cause__).__name__}
    finally:
        await manager.close()
    return {"error": None}

print(json.dumps(asyncio.run(main())))
"""


@pytest.mark.unit
@linux_only
def test_missing_browser_raises_instead_of_downloading(tmp_path: Path):
    """With nothing in Camoufox's cache folder, start() raises BrowserError and
    nothing is downloaded.

    This runs Camoufox's own camoufox_path(), which is not part of its
    documented interface: after a Camoufox upgrade, a failure here means that
    lookup no longer behaves as pyfidelity relies on.
    """
    outcome = run_with_empty_camoufox_cache(tmp_path, START_WITHOUT_BROWSER)

    assert outcome["cause"] == "CamoufoxNotInstalled"
    assert "python -m camoufox fetch" in outcome["error"]
    assert not (tmp_path / "camoufox" / "browsers").exists()


START_WITH_RENAMED_LOOKUP = """
import asyncio, json
import camoufox.pkgman
del camoufox.pkgman.camoufox_path
from pyfidelity._settings import ClientSettings
from pyfidelity._core.browser import AsyncBrowserManager
from pyfidelity.exceptions import BrowserError

async def main():
    manager = AsyncBrowserManager(ClientSettings())
    try:
        await manager.start()
    except BrowserError as e:
        return {"cause": type(e.__cause__).__name__}
    finally:
        await manager.close()
    return {"cause": None}

print(json.dumps(asyncio.run(main())))
"""


@pytest.mark.unit
def test_renamed_camoufox_lookup_fails_only_the_start(tmp_path: Path):
    """If a Camoufox upgrade renames camoufox_path, pyfidelity still imports,
    and a start() that needs the lookup raises BrowserError."""
    outcome = run_with_empty_camoufox_cache(tmp_path, START_WITH_RENAMED_LOOKUP)

    assert outcome == {"cause": "ImportError"}


START_FROM_EXECUTABLE = """
import asyncio, json, sys
from pyfidelity._settings import ClientSettings
from pyfidelity._core.browser import AsyncBrowserManager

async def main():
    executable_path = sys.argv[1] if len(sys.argv) > 1 else None
    manager = AsyncBrowserManager(ClientSettings(executable_path=executable_path))
    try:
        await manager.start()
        await manager.page.goto("data:text/html,<title>outside</title>")
        return {"title": await manager.page.title()}
    finally:
        await manager.close()

print(json.dumps(asyncio.run(main())))
"""


@pytest.mark.unit
@linux_only
@pytest.mark.parametrize("named_by", ["executable_path", "CAMOUFOX_EXECUTABLE_PATH"])
def test_launches_a_build_outside_camoufoxs_cache_folder(tmp_path: Path, named_by: str):
    """executable_path, or CAMOUFOX_EXECUTABLE_PATH, launches a build that
    Camoufox's cache folder does not hold: here the locally fetched one, run
    with an empty cache folder.

    pyfidelity lets the variable's case start because Camoufox's own error names
    the variable. After a Camoufox upgrade, a failure of that case means Camoufox
    no longer honours the variable, or no longer says so that way.
    """
    try:
        executable = launch_path(camoufox_path(download_if_missing=False))
    except (CamoufoxNotInstalled, UnsupportedVersion):
        camoufox_not_fetched()

    if named_by == "executable_path":
        outcome = run_with_empty_camoufox_cache(tmp_path, START_FROM_EXECUTABLE, executable)
    else:
        outcome = run_with_empty_camoufox_cache(
            tmp_path,
            START_FROM_EXECUTABLE,
            extra_env={"CAMOUFOX_EXECUTABLE_PATH": executable},
        )

    assert outcome == {"title": "outside"}
    assert not (tmp_path / "camoufox" / "browsers").exists()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_type_text_types_each_key_after_clearing_the_field():
    page = Mock(click=AsyncMock(), fill=AsyncMock(), keyboard=Mock(type=AsyncMock()))
    manager = AsyncBrowserManager(ClientSettings())
    manager.page = page

    with patch("pyfidelity._core.browser.asyncio.sleep", AsyncMock()) as sleep:
        await manager.type_text("#field", "abc")

    timeout = ClientSettings().element_timeout_ms
    page.click.assert_awaited_once_with("#field", timeout=timeout)
    page.fill.assert_awaited_once_with("#field", "", timeout=timeout)
    assert [c.args[0] for c in page.keyboard.type.await_args_list] == ["a", "b", "c"]
    delays = [c.args[0] for c in sleep.await_args_list]
    assert len(delays) == 3
    assert all(0.06 <= d <= 0.22 for d in delays)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_type_text_clicks_what_it_is_told_to_and_types_into_the_input():
    page = Mock(click=AsyncMock(), fill=AsyncMock(), keyboard=Mock(type=AsyncMock()))
    manager = AsyncBrowserManager(ClientSettings())
    manager.page = page

    await manager.type_text("#field", "a", click_selector="#label")

    timeout = ClientSettings().element_timeout_ms
    page.click.assert_awaited_once_with("#label", timeout=timeout)
    page.fill.assert_awaited_once_with("#field", "", timeout=timeout)
    page.keyboard.type.assert_awaited_once_with("a")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_get_text_waits_the_given_timeout():
    page = Mock(text_content=AsyncMock(return_value="$1.00"))
    manager = AsyncBrowserManager(ClientSettings())
    manager.page = page

    text = await manager.get_text("#price", timeout_ms=1000)

    assert text == "$1.00"
    page.text_content.assert_awaited_once_with("#price", timeout=1000)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_get_text_waits_the_element_wait_by_default():
    page = Mock(text_content=AsyncMock(return_value="$1.00"))
    manager = AsyncBrowserManager(ClientSettings())
    manager.page = page

    await manager.get_text("#price")

    page.text_content.assert_awaited_once_with(
        "#price", timeout=ClientSettings().element_timeout_ms
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_expect_download_starts_the_download_inside_playwrights_wait():
    events: list[str] = []
    download = Mock()

    class DownloadWait:
        async def __aenter__(self) -> Mock:
            events.append("wait")
            info = Mock()
            info.value = asyncio.sleep(0, result=download)
            return info

        async def __aexit__(self, *_: object) -> None:
            events.append("done")

    page = Mock(expect_download=Mock(return_value=DownloadWait()))
    manager = AsyncBrowserManager(ClientSettings())
    manager.page = page

    async def start_download() -> None:
        events.append("click")

    assert await manager.expect_download(start_download) is download
    assert events == ["wait", "click", "done"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_launch_keeps_the_cursor_direct():
    """Camoufox's humanized cursor stays off: its curved paths hover Fidelity's
    top navigation, whose submenu then covers the trade ticket's controls."""
    launch = await start_with_mocked_launch(AsyncBrowserManager(ClientSettings()))

    assert launch.await_args is not None
    assert launch.await_args.kwargs["humanize"] is False


@pytest.mark.unit
@pytest.mark.asyncio
async def test_type_text_requires_started_browser():
    manager = AsyncBrowserManager(ClientSettings())

    with pytest.raises(BrowserError) as excinfo:
        await manager.type_text("#field", "abc")

    assert excinfo.value.context["not_initialized"] is True
