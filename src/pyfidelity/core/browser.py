"""Browser management utilities for Fidelity API.

Provides async browser automation functionality used across all modules.
"""

import asyncio
import contextlib
import os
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

from pyfidelity.config import config
from pyfidelity.exceptions import BrowserError
from pyfidelity.utils.exception_handlers import browser_operation
from pyfidelity.utils.logging import get_logger

logger = get_logger(__name__)

# Reusing the fingerprint saved with a session is how pyfidelity stays the same
# device across runs; Camoufox warns on every launch that passes one. Its other
# leak warnings stay on.
warnings.filterwarnings("ignore", message="Passing your own fingerprint", category=LeakWarning)


def host_os() -> str:
    """Camoufox's name for this machine's OS.

    The fingerprint claims the OS the browser really runs on, so its fonts and
    rendering stay consistent with what it reports.
    """
    return {"Windows": "windows", "Darwin": "macos"}.get(platform.system(), "linux")


def unset_if_blank(
    executable_path: str | Path | None,
) -> str | Path | None:
    """`executable_path`, or None when it is a blank string.

    Camoufox would launch "" as the working directory, and skip
    CAMOUFOX_EXECUTABLE_PATH for it. A Path is kept: Path("") is Path("."), which
    cannot be told apart from a path the caller meant.
    """
    if isinstance(executable_path, str) and not executable_path.strip():
        return None
    return executable_path


def require_fetched_browser(executable_path: str | Path | None) -> None:
    """Raise BrowserError where launching would make Camoufox download a browser.

    Camoufox looks in its cache folder only when neither `executable_path` nor a
    non-blank CAMOUFOX_EXECUTABLE_PATH names a build, and downloads one when the
    folder lacks a usable one. camoufox_path() is the lookup that launch uses;
    asked not to download, it raises instead.

    camoufox.pkgman and camoufox.exceptions are not part of Camoufox's
    documented interface. They are imported here, not at the top of the module,
    so that a Camoufox upgrade renaming them fails only a start() that needs
    this check, not `import pyfidelity`.
    """
    if unset_if_blank(executable_path) is not None:
        return
    if os.environ.get("CAMOUFOX_EXECUTABLE_PATH", "").strip():
        return

    # Not at the top of the module: see the docstring.
    from camoufox.exceptions import CamoufoxNotInstalled, UnsupportedVersion  # noqa: PLC0415
    from camoufox.pkgman import camoufox_path  # noqa: PLC0415

    try:
        camoufox_path(download_if_missing=False)
    except (CamoufoxNotInstalled, UnsupportedVersion) as e:
        raise BrowserError(
            f"Camoufox has no browser to launch: {e} Run "
            "`python -m camoufox fetch`, or pass executable_path.",
            operation="start",
            context={"browser_not_fetched": True},
        ) from e


class AsyncBrowserManager:
    """Async browser manager for Playwright automation of Camoufox.

    Camoufox is a Firefox build that hides automation inside the browser:
    Fidelity flags Playwright's own Firefox, and script-level stealth patches are
    detectable. Manages browser lifecycle, page interactions, and element
    operations. Typically used as a shared resource across multiple modules
    rather than directly by end users.

    Args:
        headless: Whether to run browser in headless mode. If None, uses config default.
        timezone_id: IANA time zone pages see, such as "America/New_York".
        executable_path: Camoufox executable to launch instead of the one in
            Camoufox's cache folder.

    Attributes:
        headless: Browser headless mode setting
        timezone_id: IANA time zone pages see; None leaves the host's
        executable_path: Camoufox executable to launch, or None; see __init__
        fingerprint: Camoufox fingerprint of the running browser, kept in the
            session file so later runs present the same device
        playwright: Playwright instance
        browser: Browser instance
        context: Browser context instance
        page: Current page instance

    Example:
        ::

            # Typical usage within other modules
            browser = AsyncBrowserManager(headless=True)
            auth_module = AsyncAuthModule(browser)
            await auth_module.login("username", "password")

            # Direct usage (less common)
            browser = AsyncBrowserManager()
            await browser.start()
            try:
                await browser.goto("https://example.com")
                await browser.click("#login-button")
            finally:
                await browser.close()
    """

    def __init__(
        self,
        headless: bool | None = None,
        timezone_id: str | None = None,
        executable_path: str | Path | None = None,
    ):
        """Initialize the async browser manager.

        Args:
            headless: Whether to run browser in headless mode. If None, uses config default.
            timezone_id: IANA time zone pages see, such as "America/New_York".
                None leaves the host's, which is UTC in most containers.
            executable_path: Camoufox executable to launch, for a build kept
                outside Camoufox's cache folder, such as one an application
                bundles. Camoufox reads the build's other files from beside it,
                or on macOS from the app bundle's Contents/Resources. None, or
                a blank string, launches the build CAMOUFOX_EXECUTABLE_PATH
                names when that is set and not blank, else the one
                `python -m camoufox fetch` installed; when none was fetched or
                the fetched one is outdated, start() raises BrowserError rather
                than letting Camoufox download one. A fetched build whose
                executable is gone is not caught then: its launch fails with a
                BrowserError caused by Camoufox's CamoufoxNotInstalled.
        """
        self.headless = headless if headless is not None else config.browser.headless
        self.timezone_id = timezone_id
        self.executable_path = unset_if_blank(executable_path)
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

    @browser_operation("start")
    async def start(
        self,
        browser_state: dict[str, Any] | None = None,
        fingerprint: dict[str, Any] | None = None,
    ) -> None:
        """Start Camoufox and create a context with optional state restoration.

        Args:
            browser_state: Optional Playwright storage state (cookies, local
                storage) to start from.
            fingerprint: Camoufox fingerprint to present. Pass the one saved with
                the session so Fidelity sees the same device; when None a new one
                is generated, which Fidelity sees as a new device.

        Raises:
            BrowserError: If browser is already started or startup fails, including
                when Camoufox has no usable browser to launch (see __init__) and
                when Firefox does not know `timezone_id`. A launch that fails or is
                cancelled closes what it opened, so start() can be called again.
        """
        # If browser already started raise error
        if self.playwright is not None:
            raise BrowserError(
                "A browser is already opened for this client",
                operation="start",
                context={"already_open": True},
            )

        # Checked before Playwright starts, so a failure leaves nothing to close.
        require_fetched_browser(self.executable_path)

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
                headless=self.headless,
                fingerprint=self.fingerprint,
                os=host_os(),
                humanize=False,
                locale="en-US",
                executable_path=self.executable_path,
            )
            # Set on the context, not in AsyncNewBrowser's config, where a
            # timezone raises Camoufox's geolocation LeakWarning.
            self.context = await self.browser.new_context(
                storage_state=cast("StorageState | None", browser_state),
                timezone_id=self.timezone_id,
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
        """Close the browser and cleanup all resources.

        Performs complete cleanup by closing page, context, browser, and Playwright
        instances in proper order. Playwright is stopped and all instance
        attributes reset to None even when an earlier step fails, so the manager
        can be started again. Safe to call multiple times.

        Raises:
            BrowserError: If cleanup operations fail.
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

    @browser_operation("goto")
    async def goto(
        self,
        url: str,
        timeout_ms: int | None = None,
        wait_until: Literal["domcontentloaded", "load", "networkidle"] = "load",
    ) -> None:
        """Navigate to a URL with loading state management.

        Navigates to the specified URL and waits for page load completion,
        including custom Fidelity loading indicators.

        Args:
            url: Target URL to navigate to.
            timeout_ms: Page load timeout in milliseconds. Uses config default if None.
            wait_until: Page load state to wait for ('load', 'domcontentloaded',
                'networkidle'); wait_for_loading() waits for it again.

        Raises:
            BrowserError: If browser is not initialized, navigation fails, or timeout occurs.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="goto",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or config.timeouts.page_load

        await self.page.goto(url, timeout=timeout_ms, wait_until=wait_until)
        await self.wait_for_loading(state=wait_until, timeout_ms=timeout_ms)

    async def _wait_for_fidelity_loading(self, timeout_ms: int | None = None) -> None:
        """Wait for common Fidelity loading indicators to disappear.

        Checks for known Fidelity loading selectors and waits for them to become
        hidden before proceeding.

        Args:
            timeout_ms: Wait timeout in milliseconds. Uses config default if None.

        Raises:
            BrowserError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="_wait_for_fidelity_loading",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or config.timeouts.element_wait

        for selector in config.LOADING_SELECTORS:
            if await self.is_visible(selector):
                await self.wait_for_selector(selector, timeout_ms=timeout_ms, state="hidden")

    @browser_operation("wait_for_loading")
    async def wait_for_loading(
        self,
        state: Literal["domcontentloaded", "load", "networkidle"] = "load",
        timeout_ms: int | None = None,
    ) -> None:
        """Wait for page load state and Fidelity-specific loading completion.

        Waits for the specified page load state, then waits for Fidelity loading
        indicators to disappear, and adds a brief delay for stability.

        Args:
            state: Page load state to wait for ('load', 'domcontentloaded', 'networkidle').
            timeout_ms: Wait timeout in milliseconds. Uses config default if None.

        Raises:
            BrowserError: If browser is not initialized or wait times out.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="wait_for_loading",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or config.timeouts.page_load

        await self.page.wait_for_load_state(state, timeout=timeout_ms)
        await self._wait_for_fidelity_loading()
        await asyncio.sleep(3)

    @browser_operation("wait_for_selector")
    async def wait_for_selector(
        self,
        selector: str,
        timeout_ms: int | None = None,
        state: Literal["attached", "detached", "hidden", "visible"] = "visible",
    ) -> None:
        """Wait for an element to reach the specified state.

        Args:
            selector: CSS selector or XPath for the target element.
            timeout_ms: Wait timeout in milliseconds. Uses config default if None.
            state: Element state to wait for ('visible', 'hidden', 'attached', 'detached').

        Raises:
            BrowserError: If browser is not initialized, element not found, or wait times out.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="wait_for_selector",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or config.timeouts.element_wait

        await self.page.wait_for_selector(selector, timeout=timeout_ms, state=state)

    @browser_operation("click")
    async def click(
        self, selector: str, timeout_ms: int | None = None, force: bool = False
    ) -> None:
        """Click an element identified by selector.

        Args:
            selector: CSS selector or XPath for the target element.
            timeout_ms: Click timeout in milliseconds. Uses config default if None.
            force: Click even if Playwright's actionability checks (visible, stable,
                enabled, receiving events) don't pass.

        Raises:
            BrowserError: If browser is not initialized, element not found, element not clickable, or timeout occurs.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="click",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or config.timeouts.element_wait

        await self.page.click(selector, timeout=timeout_ms, force=force)

    @browser_operation("fill")
    async def fill(self, selector: str, value: str, timeout_ms: int | None = None) -> None:
        """Fill an input field with the specified value.

        Clears existing content and types the new value into the input field.

        Args:
            selector: CSS selector or XPath for the input element.
            value: Text value to enter into the field.
            timeout_ms: Fill timeout in milliseconds. Uses config default if None.

        Raises:
            BrowserError: If browser is not initialized, element not found, element not fillable, or timeout occurs.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="fill",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or config.timeouts.element_wait

        await self.page.fill(selector, value, timeout=timeout_ms)

    @browser_operation("type_text")
    async def type_text(self, selector: str, text: str, timeout_ms: int | None = None) -> None:
        """Type into an input field one key at a time, with human-like gaps.

        Unlike fill(), which inserts the whole value at once, this sends a key
        event per character. Bot detection on the login page records keystroke
        timing, and a field that fills without key presses scores as automation.
        Clears the field first, since the page may pre-fill it (a remembered
        username).

        Args:
            selector: CSS selector or XPath for the input element.
            text: Text to type. Never logged.
            timeout_ms: Wait timeout for the field in milliseconds. Uses config
                default if None.

        Raises:
            BrowserError: If browser is not initialized, element not found, or
                timeout occurs.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="type_text",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or config.timeouts.element_wait

        await self.page.click(selector, timeout=timeout_ms)
        await self.page.fill(selector, "", timeout=timeout_ms)
        for char in text:
            await self.page.keyboard.type(char)
            await asyncio.sleep(random.uniform(0.06, 0.22))  # noqa: S311 -- typing jitter, not security

    @browser_operation("get_text")
    async def get_text(self, selector: str, timeout_ms: int | None = None) -> str:
        """Get text content of an element.

        Args:
            selector: CSS selector or XPath for the target element.
            timeout_ms: Wait timeout in milliseconds. Uses config default if None.

        Returns:
            Text content of the element, or empty string if no content.

        Raises:
            BrowserError: If browser is not initialized, element not found, or timeout occurs.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="get_text",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or config.timeouts.element_wait

        return await self.page.text_content(selector, timeout=timeout_ms) or ""

    @browser_operation("get_texts")
    async def get_texts(self, selector: str) -> list[str]:
        """Get the text content of every element matching the selector.

        Reads the elements present now, without waiting for any to appear.

        Args:
            selector: CSS selector or XPath for the target elements.

        Returns:
            Each matching element's text content, in page order; empty if none
            matches.

        Raises:
            BrowserError: If browser is not initialized or reading the texts fails.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="get_texts",
                context={"not_initialized": True},
            )

        return await self.page.locator(selector).all_text_contents()

    @browser_operation("select_option")
    async def select_option(self, selector: str, value: str, timeout_ms: int | None = None) -> None:
        """Select an option from a dropdown element.

        Args:
            selector: CSS selector or XPath for the select element.
            value: Value of the option to select.
            timeout_ms: Selection timeout in milliseconds. Uses config default if None.

        Raises:
            BrowserError: If browser is not initialized, element not found, option not found, or timeout occurs.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="select_option",
                context={"not_initialized": True},
            )

        timeout_ms = timeout_ms or config.timeouts.element_wait

        await self.page.select_option(selector, value, timeout=timeout_ms)

    @browser_operation("locator")
    async def locator(self, selector: str) -> Locator:
        """Create a locator for an element.

        Args:
            selector: CSS selector or XPath for the target element.

        Returns:
            Playwright Locator object for the element.

        Raises:
            BrowserError: If browser is not initialized or locator creation fails.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="locator",
                context={"not_initialized": True},
            )

        return self.page.locator(selector)

    @browser_operation("select")
    async def select(self, selector: str):
        """Select and return the first matching element.

        Args:
            selector: CSS selector or XPath for the target element.

        Returns:
            ElementHandle for the first matching element, or None if not found.

        Raises:
            BrowserError: If browser is not initialized or query fails.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="select",
                context={"not_initialized": True},
            )

        return await self.page.query_selector(selector)

    @browser_operation("select_all")
    async def select_all(self, selector: str):
        """Select and return all matching elements.

        Args:
            selector: CSS selector or XPath for the target elements.

        Returns:
            List of ElementHandle objects for all matching elements.

        Raises:
            BrowserError: If browser is not initialized or query fails.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="select_all",
                context={"not_initialized": True},
            )

        return await self.page.query_selector_all(selector)

    @browser_operation("press_key")
    async def press_key(self, key: str) -> None:
        """Press a keyboard key.

        Args:
            key: Key name to press (e.g., 'Enter', 'Escape', 'ArrowDown').

        Raises:
            BrowserError: If browser is not initialized or key press fails.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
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
        """Handle download operations with callback or async context manager.

        Args:
            callback: Optional async function to execute that triggers download.

        Returns:
            Download object if callback provided, or download context manager.

        Raises:
            BrowserError: If browser is not initialized or download handling fails.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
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
        """Check if a checkbox or radio button is checked.

        Args:
            selector: CSS selector or XPath for the checkbox/radio element.

        Returns:
            True if the element is checked, False otherwise.

        Raises:
            BrowserError: If browser is not initialized or element not found.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="is_checked",
                context={"not_initialized": True},
            )

        return await self.page.is_checked(selector)

    @browser_operation("is_visible")
    async def is_visible(self, selector: str) -> bool:
        """Check if an element is visible on the page.

        Args:
            selector: CSS selector or XPath for the target element.

        Returns:
            True if the element is visible, False otherwise.

        Raises:
            BrowserError: If browser is not initialized or visibility check fails.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="is_visible",
                context={"not_initialized": True},
            )

        return await self.page.is_visible(selector)

    @browser_operation("reload_page")
    async def reload_page(self) -> None:
        """Reload the current page and wait for loading completion.

        Raises:
            BrowserError: If browser is not initialized or reload fails.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="reload_page",
                context={"not_initialized": True},
            )

        await self.page.reload()
        await self.wait_for_loading()

    @browser_operation("get_page_content")
    async def get_page_content(self) -> str:
        """Get the full HTML content of the current page.

        Returns:
            Complete HTML source of the current page.

        Raises:
            BrowserError: If browser is not initialized or content retrieval fails.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="get_page_content",
                context={"not_initialized": True},
            )

        return await self.page.content()

    def get_by_label(self, text: str, exact: bool | None = None) -> Locator:
        """Create a locator for an element by its associated label text.

        Args:
            text: Label text to search for.
            exact: Whether to match text exactly. If None, uses default matching.

        Returns:
            Playwright Locator object for the labeled element.

        Raises:
            BrowserError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="get_by_label",
                context={"not_initialized": True},
            )

        return self.page.get_by_label(text, exact=exact)

    def get_by_text(self, text: str, exact: bool | None = None) -> Locator:
        """Create a locator for an element containing the specified text.

        Args:
            text: Text content to search for.
            exact: Whether to match text exactly. If None, uses default matching.

        Returns:
            Playwright Locator object for the element containing the text.

        Raises:
            BrowserError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="get_by_text",
                context={"not_initialized": True},
            )

        return self.page.get_by_text(text, exact=exact)

    @browser_operation("get_cookies")
    async def get_cookies(self) -> list[Cookie]:
        """Get all cookies from the current browser context.

        Returns:
            List of cookie dictionaries with keys like 'name', 'value', 'domain', 'expires', etc.

        Raises:
            BrowserError: If browser context is not initialized or cookie retrieval fails.
        """
        if not self.context:
            raise BrowserError(
                "Browser not initialized",
                operation="get_cookies",
                context={"not_initialized": True},
            )

        return await self.context.cookies()

    @browser_operation("get_state")
    async def get_state(self) -> dict[str, Any]:
        """Extract current browser state for session saving.

        Captures browser context state including cookies, local storage,
        and session storage for later restoration.

        Returns:
            Dictionary containing browser state data.

        Raises:
            BrowserError: If browser context is not initialized or state extraction fails.
        """
        if not self.context:
            raise BrowserError(
                "Browser not initialized",
                operation="get_state",
                context={"not_initialized": True},
            )

        # Saved to the session file as JSON, so callers handle it as a plain dict.
        return cast("dict[str, Any]", await self.context.storage_state())

    @property
    def url(self) -> str:
        """Get current page URL.

        Returns:
            Current page URL as string.

        Raises:
            BrowserError: If browser page is not initialized.
        """
        if not self.page:
            raise BrowserError(
                "Browser not initialized",
                operation="get_url",
                context={"not_initialized": True},
            )

        return self.page.url
