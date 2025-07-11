"""
Browser management utilities for Fidelity API.

Provides shared browser automation functionality used across all modules.
"""

import asyncio
from typing import Optional, Union, List, Any
from playwright.async_api import (
    async_playwright,
    Browser,
    BrowserContext,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)
from playwright.sync_api import (
    sync_playwright,
    Browser as SyncBrowser,
    BrowserContext as SyncBrowserContext,
    Page as SyncPage,
    TimeoutError as SyncPlaywrightTimeoutError,
)
from playwright_stealth import Stealth

from ..config import config
from ..exceptions import (
    BrowserError,
    PageLoadError,
    ElementNotFoundError,
    FidelityTimeoutError,
)
from ..utils.logging import get_logger
from ..utils.retry import retry_with_backoff

logger = get_logger(__name__)


class BaseBrowserManager:
    """Base class for browser management functionality."""

    def __init__(
        self, headless: Optional[bool] = None, profile_path: Optional[str] = None
    ):
        self.headless = headless if headless is not None else config.browser.headless
        self.profile_path = profile_path
        self.stealth = Stealth() if config.browser.stealth_enabled else None

    def _get_browser_args(self) -> List[str]:
        """Get browser launch arguments."""
        args = []
        if config.browser.disable_webgl:
            args.append("--disable-webgl")
        if config.browser.disable_software_rasterizer:
            args.append("--disable-software-rasterizer")
        return args

    def _get_context_options(self) -> dict:
        """Get browser context options."""
        options = {
            "viewport": {
                "width": config.browser.viewport_width,
                "height": config.browser.viewport_height,
            },
            "user_agent": config.browser.user_agent,
        }

        if self.profile_path:
            options["storage_state"] = self.profile_path

        return options


class AsyncBrowserManager(BaseBrowserManager):
    """Async browser manager for Playwright automation."""

    def __init__(
        self, headless: Optional[bool] = None, profile_path: Optional[str] = None
    ):
        super().__init__(headless, profile_path)
        self.playwright = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self._stealth_context = None

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()

    async def start(self) -> None:
        """Start the browser and create context."""
        try:
            logger.debug("Starting async browser")

            if self.stealth:
                # Use stealth-enabled playwright
                self._stealth_context = self.stealth.use_async(async_playwright())
                self.playwright = await self._stealth_context.__aenter__()
            else:
                # Use regular playwright without stealth
                self.playwright = await async_playwright().start()

            self.browser = await self.playwright.firefox.launch(
                headless=self.headless, args=self._get_browser_args()
            )

            self.context = await self.browser.new_context(**self._get_context_options())
            self.page = await self.context.new_page()

            logger.debug("Async browser started successfully")

        except Exception as e:
            logger.error(f"Failed to start async browser: {e}")
            await self.close()
            raise BrowserError(f"Failed to start browser: {e}") from e

    async def close(self) -> None:
        """Close the browser and cleanup resources."""
        logger.debug("Closing async browser")

        # Save session state (if possible)
        if self.profile_path and self.context:
            try:
                await self.context.storage_state(path=self.profile_path)
            except Exception as e:
                logger.warning(f"Failed to save session state: {e}")

        # Close context
        if self.context:
            try:
                await self.context.close()
            except Exception as e:
                logger.warning(f"Failed to close browser context: {e}")

        # Close browser
        if self.browser:
            try:
                await self.browser.close()
            except Exception as e:
                logger.warning(f"Failed to close browser: {e}")

        # Stop playwright
        if self.playwright:
            try:
                await self.playwright.stop()
            except Exception as e:
                logger.warning(f"Failed to stop playwright: {e}")

        # Close stealth context
        if self._stealth_context:
            try:
                await self._stealth_context.__aexit__(None, None, None)
            except Exception as e:
                logger.warning(f"Failed to close stealth context: {e}")

        # Always reset attributes
        self.page = None
        self.context = None
        self.browser = None
        self.playwright = None
        self._stealth_context = None

    @retry_with_backoff(max_attempts=3)
    async def goto(self, url: str, timeout: Optional[int] = None) -> None:
        """Navigate to a URL with retry logic."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.page_load

        try:
            logger.debug(f"Navigating to: {url}")
            await self.page.goto(url, timeout=timeout, wait_until="load")
            await self.wait_for_load_state()
            logger.debug(f"Successfully navigated to: {url}")

        except PlaywrightTimeoutError as e:
            raise FidelityTimeoutError(f"Page load timeout for {url}") from e
        except Exception as e:
            raise PageLoadError(f"Failed to load page {url}: {e}") from e

    async def wait_for_load_state(
        self, state: str = "load", timeout: Optional[int] = None
    ) -> None:
        """Wait for page load state."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.page_load

        try:
            await self.page.wait_for_load_state(state, timeout=timeout)
        except PlaywrightTimeoutError as e:
            raise FidelityTimeoutError(
                f"Timeout waiting for load state: {state}"
            ) from e

    async def wait_for_selector(
        self, selector: str, timeout: Optional[int] = None, state: str = "visible"
    ) -> None:
        """Wait for an element to be present."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        try:
            await self.page.wait_for_selector(selector, timeout=timeout, state=state)
        except PlaywrightTimeoutError as e:
            raise ElementNotFoundError(f"Element not found: {selector}") from e

    async def wait_for_loading_to_finish(self, timeout: Optional[int] = None) -> None:
        """Wait for common Fidelity loading indicators to disappear."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait
        loading_selectors = [
            config.SELECTORS["loading_spinner"],
            config.SELECTORS["loading_overlay"],
            ".pvd-spinner__mask-inner",
            ".loading-spinner-mask-after",
            "pvd-loading-spinner",
        ]

        for selector in loading_selectors:
            try:
                await self.page.wait_for_selector(
                    selector, timeout=1000, state="hidden"
                )
            except PlaywrightTimeoutError:
                # Loading indicator might not be present, continue
                continue

    async def click(self, selector: str, timeout: Optional[int] = None) -> None:
        """Click an element."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        try:
            await self.wait_for_selector(selector, timeout)
            await self.page.click(selector, timeout=timeout)
        except PlaywrightTimeoutError as e:
            raise ElementNotFoundError(f"Cannot click element: {selector}") from e

    async def fill(
        self, selector: str, value: str, timeout: Optional[int] = None
    ) -> None:
        """Fill an input field."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        try:
            await self.wait_for_selector(selector, timeout)
            await self.page.fill(selector, value, timeout=timeout)
        except PlaywrightTimeoutError as e:
            raise ElementNotFoundError(f"Cannot fill element: {selector}") from e

    async def get_text(self, selector: str, timeout: Optional[int] = None) -> str:
        """Get text content of an element."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        try:
            await self.wait_for_selector(selector, timeout)
            return await self.page.text_content(selector) or ""
        except PlaywrightTimeoutError as e:
            raise ElementNotFoundError(
                f"Cannot get text from element: {selector}"
            ) from e

    async def select_option(
        self, selector: str, value: str, timeout: Optional[int] = None
    ) -> None:
        """Select an option from a dropdown."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        try:
            await self.wait_for_selector(selector, timeout)
            await self.page.select_option(selector, value, timeout=timeout)
        except PlaywrightTimeoutError as e:
            raise ElementNotFoundError(
                f"Cannot select option in element: {selector}"
            ) from e

    async def is_visible(self, selector: str) -> bool:
        """Check if an element is visible."""
        if not self.page:
            return False

        try:
            return await self.page.is_visible(selector)
        except Exception:
            return False

    @property
    def url(self) -> str:
        """Get current page URL."""
        if not self.page:
            return ""
        return self.page.url


class SyncBrowserManager(BaseBrowserManager):
    """Sync browser manager for Playwright automation."""

    def __init__(
        self, headless: Optional[bool] = None, profile_path: Optional[str] = None
    ):
        super().__init__(headless, profile_path)
        self.playwright = None
        self.browser: Optional[SyncBrowser] = None
        self.context: Optional[SyncBrowserContext] = None
        self.page: Optional[SyncPage] = None
        self._stealth_context = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def start(self) -> None:
        """Start the browser and create context."""
        try:
            logger.debug("Starting sync browser")

            if self.stealth:
                # Use stealth-enabled playwright
                self._stealth_context = self.stealth.use_sync(sync_playwright())
                self.playwright = self._stealth_context.__enter__()
            else:
                # Use regular playwright without stealth
                self.playwright = sync_playwright().start()

            self.browser = self.playwright.firefox.launch(
                headless=self.headless, args=self._get_browser_args()
            )

            self.context = self.browser.new_context(**self._get_context_options())
            self.page = self.context.new_page()

            logger.debug("Sync browser started successfully")

        except Exception as e:
            logger.error(f"Failed to start sync browser: {e}")
            self.close()
            raise BrowserError(f"Failed to start browser: {e}") from e

    def close(self) -> None:
        """Close the browser and cleanup resources."""
        logger.debug("Closing sync browser")

        # Save session state (if possible)
        if self.profile_path and self.context:
            try:
                self.context.storage_state(path=self.profile_path)
            except Exception as e:
                logger.warning(f"Failed to save session state: {e}")

        # Close context
        if self.context:
            try:
                self.context.close()
            except Exception as e:
                logger.warning(f"Failed to close browser context: {e}")

        # Close browser
        if self.browser:
            try:
                self.browser.close()
            except Exception as e:
                logger.warning(f"Failed to close browser: {e}")

        # Stop playwright
        if self.playwright:
            try:
                self.playwright.stop()
            except Exception as e:
                logger.warning(f"Failed to stop playwright: {e}")

        # Close stealth context
        if self._stealth_context:
            try:
                self._stealth_context.__exit__(None, None, None)
            except Exception as e:
                logger.warning(f"Failed to close stealth context: {e}")

        # Always reset attributes
        self.page = None
        self.context = None
        self.browser = None
        self.playwright = None
        self._stealth_context = None

    def goto(self, url: str, timeout: Optional[int] = None) -> None:
        """Navigate to a URL."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.page_load

        try:
            logger.debug(f"Navigating to: {url}")
            self.page.goto(url, timeout=timeout, wait_until="load")
            self.wait_for_load_state()
            logger.debug(f"Successfully navigated to: {url}")

        except SyncPlaywrightTimeoutError as e:
            raise FidelityTimeoutError(f"Page load timeout for {url}") from e
        except Exception as e:
            raise PageLoadError(f"Failed to load page {url}: {e}") from e

    def wait_for_load_state(
        self, state: str = "load", timeout: Optional[int] = None
    ) -> None:
        """Wait for page load state."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.page_load

        try:
            self.page.wait_for_load_state(state, timeout=timeout)
        except SyncPlaywrightTimeoutError as e:
            raise FidelityTimeoutError(
                f"Timeout waiting for load state: {state}"
            ) from e

    def wait_for_selector(
        self, selector: str, timeout: Optional[int] = None, state: str = "visible"
    ) -> None:
        """Wait for an element to be present."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        try:
            self.page.wait_for_selector(selector, timeout=timeout, state=state)
        except SyncPlaywrightTimeoutError as e:
            raise ElementNotFoundError(f"Element not found: {selector}") from e

    def wait_for_loading_to_finish(self, timeout: Optional[int] = None) -> None:
        """Wait for common Fidelity loading indicators to disappear."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait
        loading_selectors = [
            config.SELECTORS["loading_spinner"],
            config.SELECTORS["loading_overlay"],
            ".pvd-spinner__mask-inner",
            ".loading-spinner-mask-after",
            "pvd-loading-spinner",
        ]

        for selector in loading_selectors:
            try:
                self.page.wait_for_selector(selector, timeout=1000, state="hidden")
            except SyncPlaywrightTimeoutError:
                # Loading indicator might not be present, continue
                continue

    def click(self, selector: str, timeout: Optional[int] = None) -> None:
        """Click an element."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        try:
            self.wait_for_selector(selector, timeout)
            self.page.click(selector, timeout=timeout)
        except SyncPlaywrightTimeoutError as e:
            raise ElementNotFoundError(f"Cannot click element: {selector}") from e

    def fill(self, selector: str, value: str, timeout: Optional[int] = None) -> None:
        """Fill an input field."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        try:
            self.wait_for_selector(selector, timeout)
            self.page.fill(selector, value, timeout=timeout)
        except SyncPlaywrightTimeoutError as e:
            raise ElementNotFoundError(f"Cannot fill element: {selector}") from e

    def get_text(self, selector: str, timeout: Optional[int] = None) -> str:
        """Get text content of an element."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        try:
            self.wait_for_selector(selector, timeout)
            return self.page.text_content(selector) or ""
        except SyncPlaywrightTimeoutError as e:
            raise ElementNotFoundError(
                f"Cannot get text from element: {selector}"
            ) from e

    def select_option(
        self, selector: str, value: str, timeout: Optional[int] = None
    ) -> None:
        """Select an option from a dropdown."""
        if not self.page:
            raise BrowserError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        try:
            self.wait_for_selector(selector, timeout)
            self.page.select_option(selector, value, timeout=timeout)
        except SyncPlaywrightTimeoutError as e:
            raise ElementNotFoundError(
                f"Cannot select option in element: {selector}"
            ) from e

    def is_visible(self, selector: str) -> bool:
        """Check if an element is visible."""
        if not self.page:
            return False

        try:
            return self.page.is_visible(selector)
        except Exception:
            return False

    @property
    def url(self) -> str:
        """Get current page URL."""
        if not self.page:
            return ""
        return self.page.url
