"""
Browser management utilities for Fidelity API.

Provides async browser automation functionality used across all modules.
"""

import asyncio
from typing import Optional, List, Any, Dict
from playwright.async_api import (
    async_playwright,
    Browser,
    BrowserContext,
    Page
)
from playwright_stealth import Stealth
from playwright.async_api import Locator

from ..config import config
from ..exceptions import (
    BrowserError,
    BrowserAlreadyOpenError,
    BrowserNotOpenError
)
from ..utils.logging import get_logger

logger = get_logger(__name__)


class AsyncBrowserManager:
    """
    Async browser manager for Playwright automation.
    
    Provides comprehensive browser automation capabilities using Playwright with optional
    stealth mode. Manages browser lifecycle, page interactions, and element operations
    for web scraping and automation tasks. Typically used as a shared resource across
    multiple modules rather than directly by end users.
    
    Args:
        headless: Whether to run browser in headless mode. If None, uses config default.
        
    Attributes:
        headless: Browser headless mode setting
        stealth: Stealth mode instance for anti-detection
        playwright: Playwright instance
        browser: Browser instance
        context: Browser context instance  
        page: Current page instance
        
    Example:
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

    def __init__(self, headless: Optional[bool] = None):
        """
        Initialize the async browser manager.
        
        Args:
            headless: Whether to run browser in headless mode. If None, uses config default.
        """
        self.headless = headless if headless is not None else config.browser.headless
        self.stealth = Stealth() if config.browser.stealth_enabled else None
        
        self.playwright = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self._stealth_context = None

    def _get_browser_args(self) -> List[str]:
        """
        Get browser launch arguments based on configuration.
        
        Returns:
            List of browser launch arguments for performance and compatibility.
        """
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

    async def start(self, browser_state: Optional[dict] = None) -> None:
        """
        Start the browser and create context with optional state restoration.
        
        Initializes Playwright, launches Firefox browser, creates browser context,
        and opens a new page. Optionally restores previous browser state including
        cookies and local storage.
        
        Args:
            browser_state: Optional browser state dict to restore session data.
            
        Raises:
            BrowserAlreadyOpenError: If browser is already started.
            BrowserError: If browser startup fails.
        """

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
        """
        Close the browser and cleanup all resources.
        
        Performs complete cleanup by closing page, context, browser, and Playwright
        instances in proper order. Resets all instance attributes to None.
        Safe to call multiple times.
        """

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
        """
        Navigate to a URL with loading state management.
        
        Navigates to the specified URL and waits for page load completion,
        including custom Fidelity loading indicators.
        
        Args:
            url: Target URL to navigate to.
            timeout: Page load timeout in milliseconds. Uses config default if None.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.page_load

        await self.page.goto(url, timeout=timeout, wait_until="load")
        await self.wait_for_loading()

    async def _wait_for_fidelity_loading(self, timeout: Optional[int] = None) -> None:
        """
        Wait for common Fidelity loading indicators to disappear.
        
        Checks for known Fidelity loading selectors and waits for them to become
        hidden before proceeding.
        
        Args:
            timeout: Wait timeout in milliseconds. Uses config default if None.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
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
        """
        Wait for page load state and Fidelity-specific loading completion.
        
        Waits for the specified page load state, then waits for Fidelity loading
        indicators to disappear, and adds a brief delay for stability.
        
        Args:
            state: Page load state to wait for ('load', 'domcontentloaded', 'networkidle').
            timeout: Wait timeout in milliseconds. Uses config default if None.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.page_load

        await self.page.wait_for_load_state(state, timeout=timeout)
        await self._wait_for_fidelity_loading()
        await asyncio.sleep(3)

    async def wait_for_selector(
        self, selector: str, timeout: Optional[int] = None, state: str = "visible"
    ) -> None:
        """
        Wait for an element to reach the specified state.
        
        Args:
            selector: CSS selector or XPath for the target element.
            timeout: Wait timeout in milliseconds. Uses config default if None.
            state: Element state to wait for ('visible', 'hidden', 'attached', 'detached').
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        timeout = timeout or config.timeouts.element_wait

        await self.page.wait_for_selector(selector, timeout=timeout, state=state)

    async def click(self, selector: str, timeout: Optional[int] = None) -> None:
        """
        Click an element identified by selector.
        
        Args:
            selector: CSS selector or XPath for the target element.
            timeout: Click timeout in milliseconds. Uses config default if None.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        await self.page.click(selector, timeout=timeout)

    async def fill(
        self, selector: str, value: str, timeout: Optional[int] = None
    ) -> None:
        """
        Fill an input field with the specified value.
        
        Clears existing content and types the new value into the input field.
        
        Args:
            selector: CSS selector or XPath for the input element.
            value: Text value to enter into the field.
            timeout: Fill timeout in milliseconds. Uses config default if None.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait
        
        await self.page.fill(selector, value, timeout=timeout)

    async def get_text(self, selector: str, timeout: Optional[int] = None) -> str:
        """
        Get text content of an element.
        
        Args:
            selector: CSS selector or XPath for the target element.
            timeout: Wait timeout in milliseconds. Uses config default if None.
            
        Returns:
            Text content of the element, or empty string if no content.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        return await self.page.text_content(selector) or ""

    async def select_option(
        self, selector: str, value: str, timeout: Optional[int] = None
    ) -> None:
        """
        Select an option from a dropdown element.
        
        Args:
            selector: CSS selector or XPath for the select element.
            value: Value of the option to select.
            timeout: Selection timeout in milliseconds. Uses config default if None.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        timeout = timeout or config.timeouts.element_wait

        await self.page.select_option(selector, value, timeout=timeout)
    
    async def locator(self, selector: str) -> Locator:
        """
        Create a locator for an element.
        
        Args:
            selector: CSS selector or XPath for the target element.
            
        Returns:
            Playwright Locator object for the element.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.locator(selector)
    
    async def select(self, selector: str):
        """
        Select and return the first matching element.
        
        Args:
            selector: CSS selector or XPath for the target element.
            
        Returns:
            ElementHandle for the first matching element, or None if not found.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.query_selector(selector)
    
    async def select_all(self, selector: str):
        """
        Select and return all matching elements.
        
        Args:
            selector: CSS selector or XPath for the target elements.
            
        Returns:
            List of ElementHandle objects for all matching elements.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.query_selector_all(selector)
    
    async def press_key(self, key: str) -> None:
        """
        Press a keyboard key.
        
        Args:
            key: Key name to press (e.g., 'Enter', 'Escape', 'ArrowDown').
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        await self.page.keyboard.press(key)
    
    async def expect_download(self, callback=None):
        """
        Handle download operations with callback or async context manager.
        
        Args:
            callback: Optional async function to execute that triggers download.
            
        Returns:
            Download object if callback provided, or download context manager.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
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
        """
        Check if a checkbox or radio button is checked.
        
        Args:
            selector: CSS selector or XPath for the checkbox/radio element.
            
        Returns:
            True if the element is checked, False otherwise.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.is_checked(selector)

    async def is_visible(self, selector: str) -> bool:
        """
        Check if an element is visible on the page.
        
        Args:
            selector: CSS selector or XPath for the target element.
            
        Returns:
            True if the element is visible, False otherwise.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.is_visible(selector)
    
    async def reload_page(self) -> None:
        """
        Reload the current page and wait for loading completion.
        
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        await self.page.reload()
        await self.wait_for_loading()
    
    async def get_page_content(self) -> str:
        """
        Get the full HTML content of the current page.
        
        Returns:
            Complete HTML source of the current page.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.page.content()

    def get_by_label(self, text: str, exact: bool = None) -> Locator:
        """
        Create a locator for an element by its associated label text.
        
        Args:
            text: Label text to search for.
            exact: Whether to match text exactly. If None, uses default matching.
            
        Returns:
            Playwright Locator object for the labeled element.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")
        
        return self.page.get_by_label(text, exact=exact)
    
    def get_by_text(self, text: str, exact: bool = None) -> Locator:
        """
        Create a locator for an element containing the specified text.
        
        Args:
            text: Text content to search for.
            exact: Whether to match text exactly. If None, uses default matching.
            
        Returns:
            Playwright Locator object for the element containing the text.
            
        Raises:
            BrowserNotOpenError: If browser is not initialized.
        """
        if not self.page:
            raise BrowserNotOpenError("Browser not initialized")

        return self.page.get_by_text(text, exact=exact)

    async def get_cookies(self) -> List[Dict[str, Any]]:
        """
        Get all cookies from the current browser context.
        
        Returns:
            List of cookie dictionaries with keys like 'name', 'value', 'domain', 'expires', etc.
            
        Raises:
            BrowserNotOpenError: If browser context is not initialized.
        """
        if not self.context:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.context.cookies()

    async def get_state(self) -> dict:
        """
        Extract current browser state for session saving.
        
        Captures browser context state including cookies, local storage,
        and session storage for later restoration.
        
        Returns:
            Dictionary containing browser state data.
            
        Raises:
            BrowserNotOpenError: If browser context is not initialized.
        """
        if not self.context:
            raise BrowserNotOpenError("Browser not initialized")
        
        return await self.context.storage_state()

    @property
    def url(self) -> str:
        """
        Get current page URL.
        
        Returns:
            Current page URL as string.
            
        Raises:
            BrowserNotOpenError: If browser page is not initialized.
        """
        if not self.page:
            BrowserNotOpenError("Browser not initialized")
        
        return self.page.url
