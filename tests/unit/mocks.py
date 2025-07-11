"""Mock objects for unit testing PyFidelity without real browser interactions."""

from typing import Dict, Any, Optional, List
from unittest.mock import Mock, MagicMock
from decimal import Decimal
import asyncio


class MockPage:
    """Mock Playwright page object."""
    
    def __init__(self):
        self.url = "https://digital.fidelity.com/prgw/digital/login/full-page"
        self._content = ""
        self._downloads = []
        self.keyboard = MockKeyboard()  # Make keyboard an instance, not a method
        
    def content(self) -> str:
        return self._content
        
    def is_checked(self, selector: str) -> bool:
        return True
        
    def locator(self, selector: str):
        return MockLocator()
        
    def expect_download(self):
        return MockDownloadContext()
        
    def reload(self):
        pass


class MockKeyboard:
    """Mock keyboard interactions."""
    
    def press(self, key: str):
        pass


class MockLocator:
    """Mock locator object."""
    
    def all(self) -> List['MockElement']:
        return [MockElement("Account 1 (Z123456)"), MockElement("Account 2 (Z789012)")]


class MockElement:
    """Mock page element."""
    
    def __init__(self, text: str = "", value: str = ""):
        self._text = text
        self._value = value
        
    def inner_text(self) -> str:
        return self._text
        
    def get_attribute(self, name: str) -> Optional[str]:
        if name == "value":
            return self._value
        return None


class MockDownloadContext:
    """Mock download context manager."""
    
    def __enter__(self):
        return self
        
    def __exit__(self, *args):
        pass
        
    @property
    def value(self):
        return MockDownload()


class MockDownload:
    """Mock download object."""
    
    def read_text(self) -> str:
        # Mock CSV content for positions
        return """Account Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value
Z123456,Test Account,AAPL,Apple Inc,10,150.00,1500.00
Z123456,Test Account,SPAXX,Fidelity Government Cash Reserves,500.00,1.00,500.00
Z789012,Test Account 2,MSFT,Microsoft Corp,5,300.00,1500.00"""


class MockBrowserManager:
    """Mock browser manager for testing."""
    
    def __init__(self):
        self.page = MockPage()
        self.url = self.page.url
        self._responses = {}
        self._form_data = {}
        
    def goto(self, url: str):
        """Mock navigation to URL."""
        self.url = url
        self.page.url = url
        
        # Simulate different pages based on URL
        if "summary" in url:
            self.page._content = self._get_summary_page()
        elif "login" in url:
            self.page._content = self._get_login_page()
        elif "trade" in url:
            self.page._content = self._get_trade_page()
        elif "positions" in url:
            self.page._content = self._get_positions_page()
            
    def fill(self, selector: str, value: str):
        """Mock filling form fields."""
        self._form_data[selector] = value
        
    def click(self, selector: str, timeout: int = 5000):
        """Mock clicking elements."""
        # Simulate login flow
        if "login" in selector.lower() and self._form_data:
            if "summary" not in self.url:
                # Simulate successful login - go directly to summary page
                self.goto("https://digital.fidelity.com/ftgw/digital/portfolio/summary")
        # Simulate 2FA flow
        elif "Text me the code" in selector:
            # User requested SMS, stay on login page but show SMS input
            pass
        elif "Continue" in selector or "Submit" in selector:
            # 2FA code submitted, go to summary
            self.goto("https://digital.fidelity.com/ftgw/digital/portfolio/summary")
                
    def select_option(self, selector: str, value: str):
        """Mock selecting dropdown options."""
        self._form_data[selector] = value
        
    def wait_for_selector(self, selector: str, timeout: int = 5000):
        """Mock waiting for selector."""
        pass
        
    def wait_for_loading_to_finish(self):
        """Mock waiting for page load."""
        pass
        
    def is_visible(self, selector: str) -> bool:
        """Mock element visibility check."""
        # Simulate 2FA scenarios
        if "XXXXXX" in selector:
            return True
        if "Try another way" in selector:
            return True
        if "Enter the code from your authenticator app" in selector:
            return True
        return False
        
    def get_text(self, selector: str) -> str:
        """Mock getting element text."""
        if "last_price" in selector:
            return "$150.00"
        if "balance" in selector:
            return "$10,000.00"
        return "Mock Text"
        
    def _get_login_page(self) -> str:
        return """
        <html>
            <body>
                <input name="username" />
                <input name="password" />
                <button>Log In</button>
            </body>
        </html>
        """
        
    def _get_summary_page(self) -> str:
        return """
        <html>
            <body>
                <h1>Account Summary</h1>
                <div>Total Balance: $25,000.00</div>
            </body>
        </html>
        """
        
    def _get_trade_page(self) -> str:
        return """
        <html>
            <body>
                <h1>Trade</h1>
                <select name="account">
                    <option value="Z123456">Test Account (Z123456)</option>
                </select>
                <input name="symbol" />
                <input name="quantity" />
                <button>Preview Order</button>
            </body>
        </html>
        """
        
    def _get_positions_page(self) -> str:
        return """
        <html>
            <body>
                <h1>Positions</h1>
                <button name="Available Actions">Download</button>
                <menuitem name="Download">Download CSV</menuitem>
            </body>
        </html>
        """


class AsyncMockBrowserManager(MockBrowserManager):
    """Async version of mock browser manager."""
    
    async def goto(self, url: str):
        """Async mock navigation."""
        super().goto(url)
        
    async def fill(self, selector: str, value: str):
        """Async mock form filling."""
        super().fill(selector, value)
        
    async def click(self, selector: str, timeout: int = 5000):
        """Async mock clicking."""
        super().click(selector, timeout)
        
    async def select_option(self, selector: str, value: str):
        """Async mock option selection."""
        super().select_option(selector, value)
        
    async def wait_for_selector(self, selector: str, timeout: int = 5000):
        """Async mock waiting for selector."""
        await asyncio.sleep(0.01)  # Simulate small delay
        
    async def wait_for_loading_to_finish(self):
        """Async mock waiting for page load."""
        await asyncio.sleep(0.01)  # Simulate small delay
        
    async def is_visible(self, selector: str) -> bool:
        """Async mock visibility check."""
        return super().is_visible(selector)
        
    async def get_text(self, selector: str) -> str:
        """Async mock text retrieval."""
        return super().get_text(selector)


def create_mock_auth_module(async_mode: bool = False, scenario: str = "login_success"):
    """Create a mock auth module for testing."""
    if async_mode:
        from pyfidelity.core.auth import AsyncAuthModule
        mock_browser = AsyncMockBrowserManager()
        auth_module = AsyncAuthModule(mock_browser)
    else:
        from pyfidelity.core.auth import SyncAuthModule
        mock_browser = MockBrowserManager()
        auth_module = SyncAuthModule(mock_browser)
    
    # Configure mock browser based on scenario
    if scenario == "login_success":
        # Mock successful login - browser goes directly to summary page
        def mock_goto(url):
            if "login" in url:
                mock_browser.url = "https://digital.fidelity.com/ftgw/digital/portfolio/summary"
                mock_browser.page.url = mock_browser.url
        
        if async_mode:
            async def async_mock_goto(url):
                mock_goto(url)
            mock_browser.goto = async_mock_goto
        else:
            mock_browser.goto = mock_goto
            
    elif scenario == "2fa_required":
        # Mock 2FA required scenario
        mock_browser.url = "https://digital.fidelity.com/prgw/digital/login/full-page"
        mock_browser.page.url = mock_browser.url
        
    return auth_module


def create_mock_trading_module(async_mode: bool = False):
    """Create a mock trading module for testing."""
    if async_mode:
        from pyfidelity.core.trading import AsyncTradingModule
        mock_browser = AsyncMockBrowserManager()
        return AsyncTradingModule(mock_browser)
    else:
        from pyfidelity.core.trading import SyncTradingModule
        mock_browser = MockBrowserManager()
        return SyncTradingModule(mock_browser)


def create_mock_account_module(async_mode: bool = False):
    """Create a mock account module for testing."""
    if async_mode:
        from pyfidelity.core.accounts import AsyncAccountModule
        mock_browser = AsyncMockBrowserManager()
        return AsyncAccountModule(mock_browser)
    else:
        from pyfidelity.core.accounts import SyncAccountModule
        mock_browser = MockBrowserManager()
        return SyncAccountModule(mock_browser)


# Mock responses for different scenarios
MOCK_RESPONSES = {
    "login_success": {
        "url": "https://digital.fidelity.com/ftgw/digital/portfolio/summary",
        "content": "<html><body><h1>Account Summary</h1></body></html>"
    },
    "login_2fa_required": {
        "url": "https://digital.fidelity.com/prgw/digital/login/full-page",
        "content": '<html><body><input placeholder="XXXXXX" /></body></html>'
    },
    "login_failed": {
        "url": "https://digital.fidelity.com/prgw/digital/login/full-page",
        "content": '<html><body><div class="error">Invalid credentials</div></body></html>'
    },
    "positions_csv": """Account Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value
Z123456,Test Account,AAPL,Apple Inc,10,150.00,1500.00
Z123456,Test Account,SPAXX,Fidelity Government Cash Reserves,500.00,1.00,500.00""",
}
