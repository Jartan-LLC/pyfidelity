"""The Camoufox browser every other module drives Fidelity's site with."""

import asyncio
import contextlib
import platform
import random
import warnings
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Self, cast, overload

# camoufox's own annotation leaves AsyncNewBrowser's **kwargs untyped.
from camoufox import AsyncNewBrowser  # pyright: ignore[reportUnknownVariableType]
from camoufox._warnings import LeakWarning
from camoufox.fingerprints import generate_fingerprint
from playwright.async_api import (
    Browser,
    BrowserContext,
    Cookie,
    Download,
    Locator,
    Page,
    StorageState,
    async_playwright,
)

from pyfidelity._pages import session
from pyfidelity._settings import ClientSettings
from pyfidelity._utils.exception_handlers import browser_operation
from pyfidelity._utils.logging import get_logger
from pyfidelity.exceptions import BrowserError

logger = get_logger(__name__)

# Reusing the fingerprint saved with a session is how pyfidelity stays the same
# device across runs; Camoufox warns on every launch that passes one. Its other
# leak warnings stay on.
warnings.filterwarnings("ignore", message="Passing your own fingerprint", category=LeakWarning)


def host_os() -> str:
    """Return Camoufox's name for this machine's OS.

    The fingerprint claims the OS the browser really runs on, so its fonts and
    rendering stay consistent with what it reports.
    """
    return {"Windows": "windows", "Darwin": "macos"}.get(platform.system(), "linux")


def unset_if_blank(
    executable_path: str | Path | None,
) -> str | Path | None:
    """Return `executable_path`, or None when it is a blank string.

    Camoufox would launch "" as the working directory. A Path is kept: Path("")
    is Path("."), which cannot be told apart from a path the caller meant.
    """
    if isinstance(executable_path, str) and not executable_path.strip():
        return None
    return executable_path


def require_fetched_browser(executable_path: str | Path | None) -> None:
    """Raise where launching would make Camoufox download a browser, about 1.3 GB, unasked.

    Without `executable_path`, Camoufox launches the build its own
    CAMOUFOX_EXECUTABLE_PATH variable names, else the one in its cache folder,
    and downloads one when the folder lacks a usable one. camoufox_path() is the
    lookup that launch uses; asked not to download, it raises instead. A fetched
    build whose executable is gone is not caught here: its launch fails with a
    BrowserError caused by Camoufox's CamoufoxNotInstalled.

    When that lookup fails, Camoufox is asked whether its variable names a
    build: launch_options() refuses `browser` together with the variable, in a
    ValueError naming it, and never downloads the build `browser` selects. Any
    other answer refuses the start.

    camoufox.pkgman and camoufox.exceptions are not part of Camoufox's
    documented interface. The Camoufox imports are here, not at the top of the
    module, so that an upgrade renaming one fails only a start() that needs
    this check, not `import pyfidelity`.

    Args:
        executable_path: The build to launch. None or a blank string leaves the choice to
            Camoufox.

    Raises:
        BrowserError: If Camoufox has no usable build to launch.
    """
    if unset_if_blank(executable_path) is not None:
        return

    # Not at the top of the module: see the docstring.
    from camoufox import launch_options  # noqa: PLC0415
    from camoufox.exceptions import CamoufoxNotInstalled, UnsupportedVersion  # noqa: PLC0415
    from camoufox.pkgman import camoufox_path  # noqa: PLC0415

    try:
        camoufox_path(download_if_missing=False)
    except (CamoufoxNotInstalled, UnsupportedVersion) as e:
        try:
            launch_options(browser="pyfidelity/not-installed")
        except Exception as answer:
            if isinstance(answer, ValueError) and "CAMOUFOX_EXECUTABLE_PATH" in str(answer):
                return
        raise BrowserError(
            f"Camoufox has no browser to launch: {e} Run "
            "`python -m camoufox fetch`, or pass executable_path.",
            operation="start",
            context={"browser_not_fetched": True},
        ) from e


class AsyncBrowserManager:
    """One Camoufox browser with one page, and the operations the other modules use on it.

    Camoufox is a Firefox build that hides automation inside the browser:
    Fidelity flags Playwright's own Firefox, and script-level stealth patches are
    detectable.

    Every `timeout_ms` is in milliseconds; None or 0 means the wait in `settings`. A selector
    is any that Playwright takes. Where several elements match, an operation uses the first, but
    a locator() that has to be one element raises when it is used.

    Args:
        settings: How to launch the browser, and the default waits of every
            method that takes `timeout_ms`.

    Attributes:
        settings: The settings given to the constructor; the feature modules
            read their waits from here too.
        fingerprint: Camoufox fingerprint of the browser last started, kept in the
            session file so later runs present the same device. None before the first
            start(); close() leaves it.
        playwright: The Playwright instance, or None while no browser is open.
        browser: The browser, or None while none is open.
        context: The browser's context, or None while no browser is open.
        page: The page every operation works on, or None while no browser is open.

    Example:
        ::

            # Typical usage within other modules
            browser = AsyncBrowserManager(ClientSettings())
            auth_module = AsyncAuthModule(browser)
            await auth_module.login("username", "password")

            # Direct usage (less common)
            browser = AsyncBrowserManager(ClientSettings(headless=False))
            await browser.start()
            try:
                await browser.goto("https://example.com")
                await browser.click("#login-button")
            finally:
                await browser.close()
    """

    def __init__(self, settings: ClientSettings):
        """Take the settings the class docstring describes, without starting a browser."""
        self.settings = settings
        self.fingerprint: dict[str, Any] | None = None

        self.playwright = None
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None

    async def __aenter__(self) -> Self:
        """Start the browser for an `async with` block."""
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Close the browser when the `async with` block exits."""
        await self.close()

    @property
    def is_open(self) -> bool:
        """Whether start() would refuse because a browser is open or being launched."""
        return self.playwright is not None

    @browser_operation("start", keeps_text=True)
    async def start(
        self,
        browser_state: dict[str, Any] | None = None,
        fingerprint: dict[str, Any] | None = None,
    ) -> None:
        """Start Camoufox and open a page.

        A start that fails or is cancelled closes what it opened, so start() can be called again.

        Args:
            browser_state: Playwright storage state (cookies, local storage) to start from, or
                None for an empty one.
            fingerprint: Camoufox fingerprint to present. Pass the one saved with
                the session so Fidelity sees the same device; when None a new one
                is generated, which Fidelity sees as a new device.

        Raises:
            BrowserTimeoutError: If the launch times out.
            BrowserError: If a browser is already open or the start fails in another way, as when
                Camoufox has no usable browser to launch or Firefox does not know the settings'
                time zone.
        """
        if self.is_open:
            raise BrowserError(
                "A browser is already open. Call close() before starting another.",
                operation="start",
                context={"already_open": True},
            )

        # Checked before Playwright starts, so a failure leaves nothing to close.
        executable_path = unset_if_blank(self.settings.executable_path)
        require_fetched_browser(executable_path)

        self.fingerprint = fingerprint or generate_fingerprint(os=host_os())
        self.playwright = await async_playwright().start()
        try:
            # Camoufox's own launcher, not playwright.firefox.launch(): it also
            # sets the context defaults its fingerprint relies on (no fixed
            # viewport). humanize stays off: its curved cursor paths hover
            # Fidelity's top navigation, whose submenu then covers the trade
            # ticket's controls.
            self.browser = await AsyncNewBrowser(
                self.playwright,
                headless=self.settings.headless,
                fingerprint=self.fingerprint,
                os=host_os(),
                humanize=False,
                locale="en-US",
                executable_path=executable_path,
            )
            # Set on the context, not in AsyncNewBrowser's config, where a
            # timezone raises Camoufox's geolocation LeakWarning.
            self.context = await self.browser.new_context(
                storage_state=cast("StorageState | None", browser_state),
                timezone_id=self.settings.timezone_id,
            )
            self.page = await self.context.new_page()
        except BaseException:
            # Left set, self.playwright makes every later start() fail as
            # already open until the caller calls close(). BaseException covers
            # a cancelled start, such as one under asyncio.wait_for. close() logs
            # its own failure; the caller gets the error that ended the start.
            with contextlib.suppress(Exception):
                await self.close()
            raise

    @browser_operation("close")
    async def close(self) -> None:
        """Close the browser. Safe to call when none is open.

        Even when a step fails, Playwright is stopped and the manager can be started again.

        Raises:
            BrowserError: If closing fails.
        """
        # A close that fails skips the ones after it; stopping Playwright below
        # still ends the browser process.
        try:
            if self.page:
                await self.page.close()
            if self.context:
                await self.context.close()
            if self.browser:
                await self.browser.close()
        finally:
            try:
                if self.playwright:
                    await self.playwright.stop()
            finally:
                self.page = None
                self.context = None
                self.browser = None
                self.playwright = None

    # Keep this parameter named url: browser_operation keys the redacted "target_url" on it.
    @browser_operation("goto")
    async def goto(
        self,
        url: str,
        timeout_ms: int | None = None,
        wait_until: Literal["domcontentloaded", "load", "networkidle"] = "load",
    ) -> None:
        """Open a URL and wait as wait_for_loading() does, its pause included.

        Args:
            url: URL to open.
            timeout_ms: How long opening the URL may take, and then again reaching `wait_until`.
                The settings' page load timeout by default.
            wait_until: Page load state to wait for.

        Raises:
            BrowserTimeoutError: If the page or a loading spinner takes too long.
            BrowserError: If no browser is open or the navigation fails in another way.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="goto",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or self.settings.page_load_timeout_ms

        await self.page.goto(url, timeout=timeout_ms, wait_until=wait_until)
        await self.wait_for_loading(state=wait_until, timeout_ms=timeout_ms)

    async def _wait_for_fidelity_loading(self, timeout_ms: int | None = None) -> None:
        """Wait for each of Fidelity's loading spinners that shows now to disappear.

        `timeout_ms` limits the wait for each one; the settings' element timeout by default.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="_wait_for_fidelity_loading",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or self.settings.element_timeout_ms

        for selector in session.LOADING_SPINNERS:
            if await self.is_visible(selector):
                await self.wait_for_selector(selector, timeout_ms=timeout_ms, state="hidden")

    @browser_operation("wait_for_loading")
    async def wait_for_loading(
        self,
        state: Literal["domcontentloaded", "load", "networkidle"] = "load",
        timeout_ms: int | None = None,
        spinner_timeout_ms: int | None = None,
    ) -> None:
        """Wait for the page to load and Fidelity's loading spinners to go, then pause.

        The pause of a few seconds lets the page settle, and every call has it.

        Args:
            state: Page load state to wait for.
            timeout_ms: How long reaching `state` may take. The settings' page load timeout by
                default.
            spinner_timeout_ms: How long each spinner may stay. The settings' element timeout by
                default.

        Raises:
            BrowserTimeoutError: If the page or a spinner takes too long.
            BrowserError: If no browser is open or the wait fails in another way.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="wait_for_loading",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or self.settings.page_load_timeout_ms

        await self.page.wait_for_load_state(state, timeout=timeout_ms)
        await self._wait_for_fidelity_loading(spinner_timeout_ms)
        await asyncio.sleep(3)

    @browser_operation("wait_for_selector")
    async def wait_for_selector(
        self,
        selector: str,
        timeout_ms: int | None = None,
        state: Literal["attached", "detached", "hidden", "visible"] = "visible",
    ) -> None:
        """Wait for an element to reach a state.

        Args:
            selector: Selector of the element.
            timeout_ms: How long to wait. The settings' element timeout by default.
            state: State to wait for. An element that isn't in the page counts as "hidden".

        Raises:
            BrowserTimeoutError: If the element doesn't reach the state in time.
            BrowserError: If no browser is open or the wait fails in another way.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="wait_for_selector",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or self.settings.element_timeout_ms

        await self.page.wait_for_selector(selector, timeout=timeout_ms, state=state)

    @browser_operation("click")
    async def click(
        self, selector: str, timeout_ms: int | None = None, force: bool = False
    ) -> None:
        """Wait until an element can be clicked, and click it.

        Args:
            selector: Selector of the element.
            timeout_ms: How long to wait. The settings' element timeout by default.
            force: Click even if Playwright's actionability checks (visible, stable,
                enabled, receiving events) don't pass.

        Raises:
            BrowserTimeoutError: If the element isn't there or can't be clicked in time.
            BrowserError: If no browser is open or the click fails in another way.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="click",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or self.settings.element_timeout_ms

        await self.page.click(selector, timeout=timeout_ms, force=force)

    @browser_operation("fill")
    async def fill(self, selector: str, value: str, timeout_ms: int | None = None) -> None:
        """Replace what an input field holds, all at once.

        The page sees no key presses: use type_text() for a field that watches them.

        Args:
            selector: Selector of the field.
            value: Text the field is to hold.
            timeout_ms: How long to wait for the field. The settings' element timeout by default.

        Raises:
            BrowserTimeoutError: If the field isn't there or can't be edited in time.
            BrowserError: If no browser is open, the element is no input field or the operation
                fails in another way.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="fill",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or self.settings.element_timeout_ms

        await self.page.fill(selector, value, timeout=timeout_ms)

    @browser_operation("type_text")
    async def type_text(
        self,
        selector: str,
        text: str,
        timeout_ms: int | None = None,
        *,
        click_selector: str | None = None,
    ) -> None:
        """Replace what an input field holds, one key at a time with human-like gaps.

        Unlike fill(), this sends a key event per character. Bot detection on the login page
        records keystroke timing, and a field that fills without key presses scores as
        automation. The trade ticket limits a number's decimals only as they are typed.

        Args:
            selector: Selector of the field.
            text: Text to type. Never logged.
            timeout_ms: How long the click may take, and then clearing the field. The settings'
                element timeout by default.
            click_selector: What to click first, for an input that its label may
                cover. The input itself if None.

        Raises:
            BrowserTimeoutError: If the click or clearing the field takes too long.
            BrowserError: If no browser is open or the operation fails in another way.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="type_text",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or self.settings.element_timeout_ms

        await self.page.click(click_selector or selector, timeout=timeout_ms)
        # Also focuses the input, whatever was clicked.
        await self.page.fill(selector, "", timeout=timeout_ms)
        for char in text:
            await self.page.keyboard.type(char)
            await asyncio.sleep(random.uniform(0.06, 0.22))  # noqa: S311 -- typing jitter, not security

    @browser_operation("get_text")
    async def get_text(self, selector: str, timeout_ms: int | None = None) -> str:
        """Wait for an element and return its text, hidden parts included.

        Args:
            selector: Selector of the element.
            timeout_ms: How long to wait. The settings' element timeout by default.

        Returns:
            The text as the page's source has it, or "" if the element holds none.

        Raises:
            BrowserTimeoutError: If the element isn't there in time.
            BrowserError: If no browser is open or the read fails in another way.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="get_text",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or self.settings.element_timeout_ms

        return await self.page.text_content(selector, timeout=timeout_ms) or ""

    @browser_operation("select_option")
    async def select_option(self, selector: str, value: str, timeout_ms: int | None = None) -> None:
        """Choose an option of a `<select>` element.

        Args:
            selector: Selector of the `<select>` element.
            value: The option's value or label.
            timeout_ms: How long to wait for the element and the option. The settings' element
                timeout by default.

        Raises:
            BrowserTimeoutError: If the element or the option isn't there in time.
            BrowserError: If no browser is open or the choice fails in another way.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="select_option",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or self.settings.element_timeout_ms

        await self.page.select_option(selector, value, timeout=timeout_ms)

    @browser_operation("locator")
    async def locator(self, selector: str) -> Locator:
        """Return a Playwright locator, for what no other method here does.

        Making one doesn't look at the page: only using it does, and what fails then is
        Playwright's own error unless a decorated method converts it.

        Args:
            selector: Selector of the element.

        Returns:
            The locator, whether or not an element matches.

        Raises:
            BrowserError: If no browser is open.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="locator",
                context={"not_initialized": True},
            )

        return self.page.locator(selector)

    @browser_operation("select")
    async def select(self, selector: str):
        """Return the first element that matches, without waiting for one.

        Args:
            selector: Selector of the element.

        Returns:
            A handle to the element, or None if none matches.

        Raises:
            BrowserError: If no browser is open or the lookup fails.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="select",
                context={"not_initialized": True},
            )

        return await self.page.query_selector(selector)

    @browser_operation("select_all")
    async def select_all(self, selector: str):
        """Return every element that matches, without waiting for one.

        Args:
            selector: Selector of the elements.

        Returns:
            Handles to the elements, or [] if none matches.

        Raises:
            BrowserError: If no browser is open or the lookup fails.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="select_all",
                context={"not_initialized": True},
            )

        return await self.page.query_selector_all(selector)

    @browser_operation("press_key")
    async def press_key(self, key: str) -> None:
        """Press a key, which goes to the element that has the focus.

        Args:
            key: Playwright's name for the key, such as "Enter", "Escape" or "ArrowDown".

        Raises:
            BrowserError: If no browser is open or the key press fails.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="press_key",
                context={"not_initialized": True},
            )

        await self.page.keyboard.press(key)

    # Type-only declarations of the two ways to call expect_download, so a type
    # checker knows which one returns a Download. The decorated definition after
    # them is the one that runs.
    @overload
    async def expect_download(self, callback: Callable[[], Awaitable[object]]) -> Download: ...

    @overload
    async def expect_download(
        self, callback: None = None
    ) -> contextlib.AbstractAsyncContextManager[Any]: ...

    @browser_operation("expect_download")
    async def expect_download(
        self, callback: Callable[[], Awaitable[object]] | None = None
    ) -> Download | contextlib.AbstractAsyncContextManager[Any]:
        """Return the download that `callback` starts.

        Playwright's own limit of 30 seconds applies, whatever the settings say.

        Args:
            callback: Starts the download, such as by a click. The limit includes its time. If
                None, the caller starts the download inside the returned context manager.

        Returns:
            The download once it has begun, or without `callback` Playwright's context manager
            that waits for one. What fails in that isn't converted to a BrowserError.

        Raises:
            BrowserTimeoutError: If no download begins in time.
            BrowserError: If no browser is open or the download fails in another way. An error of
                pyfidelity's own from `callback` passes through.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="expect_download",
                context={"not_initialized": True},
            )

        if callback:
            # Callback pattern
            async with self.page.expect_download() as download_info:
                await callback()
            return await download_info.value
        # Async context manager pattern # TODO UNTESTED
        return self.page.expect_download()

    @browser_operation("is_checked")
    async def is_checked(self, selector: str) -> bool:
        """Wait for a checkbox or radio button and return whether it is checked.

        Playwright's own limit of 30 seconds applies, whatever the settings say.

        Args:
            selector: Selector of the checkbox or radio button, or of its label.

        Returns:
            True if it is checked, False if it isn't.

        Raises:
            BrowserTimeoutError: If the element isn't there in time.
            BrowserError: If no browser is open, the element is no checkbox or radio button, or
                the read fails in another way.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="is_checked",
                context={"not_initialized": True},
            )

        return await self.page.is_checked(selector)

    @browser_operation("is_visible")
    async def is_visible(self, selector: str) -> bool:
        """Return whether an element shows now, without waiting for it.

        Args:
            selector: Selector of the element. Only the first match counts, which may be a hidden
                copy: end the selector in ":visible" to look for any that shows.

        Returns:
            True if the first match is visible, False if it is hidden or nothing matches.

        Raises:
            BrowserError: If no browser is open or the look fails.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="is_visible",
                context={"not_initialized": True},
            )

        return await self.page.is_visible(selector)

    @browser_operation("reload_page")
    async def reload_page(self) -> None:
        """Reload the page and wait as wait_for_loading() does, its pause included.

        Playwright's own limit of 30 seconds applies to the reload, whatever the settings say.

        Raises:
            BrowserTimeoutError: If the reload or the wait after it takes too long.
            BrowserError: If no browser is open or the reload fails in another way.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="reload_page",
                context={"not_initialized": True},
            )

        await self.page.reload()
        await self.wait_for_loading()

    @browser_operation("get_page_content")
    async def get_page_content(self) -> str:
        """Return the page's whole HTML, which can hold account numbers and balances.

        Returns:
            The HTML as the page is now, scripts' changes included.

        Raises:
            BrowserError: If no browser is open or the read fails.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="get_page_content",
                context={"not_initialized": True},
            )

        return await self.page.content()

    def get_by_label(self, text: str, exact: bool | None = None) -> Locator:
        """Return a Playwright locator for an input by the text of its label.

        Args:
            text: The label's text.
            exact: Whether the label must be `text` as a whole, in the same case. None and False
                also match a part of it, in any case.

        Returns:
            The locator, whether or not an element matches.

        Raises:
            BrowserError: If no browser is open.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="get_by_label",
                context={"not_initialized": True},
            )

        return self.page.get_by_label(text, exact=exact)

    def get_by_text(self, text: str, exact: bool | None = None) -> Locator:
        """Return a Playwright locator for an element by its text.

        Args:
            text: The element's text.
            exact: Whether the element must hold `text` as a whole, in the same case. None and
                False also match a part of it, in any case.

        Returns:
            The locator, whether or not an element matches.

        Raises:
            BrowserError: If no browser is open.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="get_by_text",
                context={"not_initialized": True},
            )

        return self.page.get_by_text(text, exact=exact)

    @browser_operation("get_cookies")
    async def get_cookies(self) -> list[Cookie]:
        """Return every cookie the browser holds, the live login's among them.

        Returns:
            Playwright's cookies, of every site the browser visited, or [] if it holds none.

        Raises:
            BrowserError: If no browser is open or the read fails.
        """
        if not self.context:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="get_cookies",
                context={"not_initialized": True},
            )

        return await self.context.cookies()

    @browser_operation("get_state")
    async def get_state(self) -> dict[str, Any]:
        """Return the browser's state, for start() to restore. It holds the live login.

        Returns:
            Playwright's storage state: the cookies, and each origin's local storage. Session
            storage isn't in it.

        Raises:
            BrowserError: If no browser is open or the read fails.
        """
        if not self.context:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="get_state",
                context={"not_initialized": True},
            )

        # Saved to the session file as JSON, so callers handle it as a plain dict.
        return cast("dict[str, Any]", await self.context.storage_state())

    @property
    def url(self) -> str:
        """The page's current URL, its query included.

        Raises:
            BrowserError: If no browser is open.
        """
        if not self.page:
            raise BrowserError(
                "No browser is open. Log in or load a session first.",
                operation="get_url",
                context={"not_initialized": True},
            )

        return self.page.url
