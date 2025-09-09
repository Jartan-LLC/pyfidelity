"""
Browser management utilities for Fidelity API.

Provides async browser automation functionality used across all modules.
"""

import os
import asyncio
from typing import Optional, List, Any, Dict
from playwright.async_api import (
    async_playwright,
    Browser,
    BrowserContext,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)
from playwright_stealth import Stealth
from playwright.async_api import Locator

from ..config import config
from ..exceptions import (
    BrowserError,
    PageLoadError,
    ElementNotFoundError,
    ElementNotClickableError,
    BrowserAlreadyOpenError,
    BrowserNotOpenError,
    ElementNotFillableError,
    ElementNotSelectableError
)
from ..utils.logging import get_logger

logger = get_logger(__name__)


class AsyncBrowserManager:
    """Async browser manager for Playwright automation."""

    def __init__(self, headless: Optional[bool] = None):
        self.headless = headless if headless is not None else config.browser.headless
        self.stealth = Stealth() if config.browser.stealth_enabled else None
        
        self.playwright = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self._stealth_context = None

    def _get_browser_args(self) -> List[str]:
        """Get browser launch arguments."""
        args = []
        if config.browser.disable_webgl:
            args.append("--disable-webgl")
        if config.browser.disable_software_rasterizer:
            args.append("--disable-software-rasterizer")
        return args

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()

    async def start(self, browser_state: Optional[dict] = None) -> None: # TODO add check for already started
        """Start the browser and create context."""

        # If browser already started raise error
        if self.playwright is not None:
            raise BrowserAlreadyOpenError("A browser is already opened for this client")

        try:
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

            self.context = await self.browser.new_context(storage_state=browser_state, user_agent=config.browser.useragent)
            self.page = await self.context.new_page()


        except Exception as e:
            await self.close()
            raise BrowserError(f"Failed to start browser: {e}") from e

    async def close(self) -> None:
        """Close the browser and cleanup resources."""

        # Close page
        if self.page:
            await self.page.close()

        # Close context
        if self.context:
            await self.context.close()

        # Close browser
        if self.browser:
            await self.browser.close()

        # Stop playwright
        if self.playwright:
            await self.playwright.stop()

        # Close stealth context
        if self._stealth_context:
            await self._stealth_context.__aexit__(None, None, None)

        # Reset attributes
        self.page = None
        self.context = None
        self.browser = None
        self.playwright = None
        self._stealth_context = None

    async def goto(self, url: str, timeout: Optional[int] = None) -> None:
        """Navigate to a URL with retry logic."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.page_load

        await self.page.goto(url, timeout=timeout, wait_until="load")
        await self.wait_for_loading()

    async def _wait_for_fidelity_loading(self, timeout: Optional[int] = None) -> None:
        """Wait for common Fidelity loading indicators to disappear."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait
        loading_selectors = config.SELECTORS["fidelity_loading"]

        for selector in loading_selectors:
            if await self.is_visible(selector):
                await self.wait_for_selector(selector, timeout=timeout, state="hidden")
    
    async def wait_for_loading(
        self, state: str = "load", timeout: Optional[int] = None
    ) -> None:
        """Wait for page load state."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.page_load

        await self.page.wait_for_load_state(state, timeout=timeout)
        await self._wait_for_fidelity_loading()
        await asyncio.sleep(3)

    async def wait_for_selector(
        self, selector: str, timeout: Optional[int] = None, state: str = "visible"
    ) -> None:
        """Wait for an element to be present."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        timeout = timeout or config.timeouts.element_wait

        await self.page.wait_for_selector(selector, timeout=timeout, state=state)

    async def click(self, selector: str, timeout: Optional[int] = None) -> None:
        """Click an element."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        await self.page.click(selector, timeout=timeout)

    async def fill(
        self, selector: str, value: str, timeout: Optional[int] = None
    ) -> None:
        """Fill an input field."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait
        
        await self.page.fill(selector, value, timeout=timeout)

    async def get_text(self, selector: str, timeout: Optional[int] = None) -> str:
        """Get text content of an element."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        return await self.page.text_content(selector) or ""

    async def select_option(
        self, selector: str, value: str, timeout: Optional[int] = None
    ) -> None:
        """Select an option from a dropdown."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        await self.page.select_option(selector, value, timeout=timeout)
    
    async def locator(self, selector: str) -> Locator:
        """Locate an element."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.locator(selector)
    
    async def select(self, selector: str):
        """Select an element."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.query_selector(selector)
    
    async def select_all(self, selector: str):
        """Select all of an element."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.query_selector_all(selector)
    
    async def press_key(self, key: str) -> None:
        """Presses the provided keyboard key."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        await self.page.keyboard.press(key)
    
    async def expect_download(self, callback=None):
        """Handle download operations with callback or async context manager."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        if callback:
            # Callback pattern
            async with self.page.expect_download() as download_info:
                result = await callback()
            download = await download_info.value
            return download
        else:
            # Async context manager pattern # TODO UNTESTED
            return self.page.expect_download()
    
    async def is_checked(self, selector: str) -> bool:
        """Check if checkbox is checked."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.is_checked(selector)

    async def is_visible(self, selector: str) -> bool:
        """Check if an element is visible."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.is_visible(selector)
    
    async def reload_page(self) -> None:
        """Reloads the page"""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        await self.page.reload()
        await self.wait_for_loading()
    
    async def get_page_content(self) -> str:
        """Returns the page content."""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.content()

    def get_by_label(self, text: str, exact: bool = None) -> Locator:
        """Returns a locator by label"""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return self.page.get_by_label(text, exact=exact)
    
    def get_by_text(self, text: str, exact: bool = None) -> Locator:
        """Return a locator by text"""
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        return self.page.get_by_text(text, exact=exact)

    async def get_cookies(self) -> List[Dict[str, Any]]:
        """
        Get all cookies from the current browser context.
        
        Returns:
            List of cookie dictionaries with keys like 'name', 'value', 'domain', 'expires', etc.
            
        Raises:
            BrowserError: If browser context is not initialized
        """
        if not self.context:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.context.cookies()

    async def get_state(self) -> dict:
        """Extract current browser state for session saving."""
        if not self.context:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.context.storage_state()

    @property
    def url(self) -> str:
        """Get current page URL."""
        if not self.page:
            BrowserNotOpenError("Browser not initialized")
        
        return self.page.url
