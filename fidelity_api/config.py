"""
Configuration management for Fidelity API.

Centralizes URLs, selectors, timeouts, and other configuration settings.
"""

from typing import Dict, Any
from dataclasses import dataclass
import os


@dataclass
class BrowserConfig:
    """Browser configuration settings."""
    headless: bool = True
    timeout: int = 30000  # milliseconds
    viewport_width: int = 1920
    viewport_height: int = 1080
    user_agent: str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    
    # Stealth settings
    stealth_enabled: bool = True
    disable_webgl: bool = True
    disable_software_rasterizer: bool = True


@dataclass
class RetryConfig:
    """Retry configuration for operations."""
    max_attempts: int = 3
    base_delay: float = 1.0  # seconds
    max_delay: float = 60.0  # seconds
    exponential_base: float = 2.0
    jitter: bool = True


@dataclass
class TimeoutConfig:
    """Timeout configuration for various operations."""
    page_load: int = 60000  # milliseconds
    element_wait: int = 10000
    login: int = 30000
    trade_execution: int = 45000
    account_load: int = 30000


class FidelityConfig:
    """Main configuration class for Fidelity API."""
    
    # Base URLs
    BASE_URL = "https://digital.fidelity.com"
    LOGIN_URL = f"{BASE_URL}/prgw/digital/login/full-page"
    SUMMARY_URL = f"{BASE_URL}/ftgw/digital/portfolio/summary"
    POSITIONS_URL = f"{BASE_URL}/ftgw/digital/portfolio/positions"
    TRADE_URL = f"{BASE_URL}/ftgw/digital/trade-equity/index/orderEntry"
    TRANSFER_URL = f"{BASE_URL}/ftgw/digital/transfer/?quicktransfer=cash-shares"
    
    # CSS Selectors
    SELECTORS = {
        # Login page
        "username_input": 'input[name="username"]',
        "password_input": 'input[name="password"]',
        "login_button": 'button[type="submit"]',
        "totp_input": 'input[placeholder="XXXXXX"]',
        "continue_button": 'button:has-text("Continue")',
        "submit_button": 'button:has-text("Submit")',
        "save_device_checkbox": 'label:has-text("Don\'t ask me again")',
        
        # Navigation
        "loading_spinner": ".pvd-spinner__mask-inner",
        "loading_overlay": ".loading-spinner-mask-after",
        
        # Account page
        "account_dropdown": "#dest-acct-dropdown",
        "account_option": '[role="option"]',
        
        # Trading page
        "symbol_input": 'input[label="Symbol"]',
        "quantity_input": "#eqt-mts-stock-quatity",
        "action_dropdown": ".eq-ticket-action-label",
        "order_type_dropdown": "#dest-dropdownlist-button-ordertype",
        "limit_price_input": 'input[label="Limit price"]',
        "preview_button": 'button:has-text("Preview order")',
        "place_order_button": 'button:has-text("Place order")',
        
        # Transfer page
        "from_dropdown": 'select[label="From"]',
        "to_dropdown": 'select[label="To"]',
        "transfer_amount_input": "#transfer-amount",
        
        # Common elements
        "error_dialog": '[role="dialog"]',
        "error_message": ".pvd-inline-alert__content",
        "success_message": 'text="Order received"',
    }
    
    # XPath selectors for complex elements
    XPATH_SELECTORS = {
        "account_balance": "//tr[@class='pvd-table__row'][2]/td[2]",
        "last_price": "//span[@class='last-price']",
        "quote_panel": "#quote-panel",
    }
    
    # Default configuration instances
    browser: BrowserConfig = BrowserConfig()
    retry: RetryConfig = RetryConfig()
    timeouts: TimeoutConfig = TimeoutConfig()
    
    @classmethod
    def from_env(cls) -> "FidelityConfig":
        """Create configuration from environment variables."""
        config = cls()
        
        # Browser config from env
        config.browser.headless = os.getenv("FIDELITY_HEADLESS", "true").lower() == "true"
        config.browser.timeout = int(os.getenv("FIDELITY_TIMEOUT", "30000"))
        
        # Retry config from env
        config.retry.max_attempts = int(os.getenv("FIDELITY_MAX_RETRIES", "3"))
        config.retry.base_delay = float(os.getenv("FIDELITY_RETRY_DELAY", "1.0"))
        
        return config
    
    @classmethod
    def for_testing(cls) -> "FidelityConfig":
        """Create configuration optimized for testing."""
        config = cls()
        config.browser.headless = True
        config.browser.timeout = 10000
        config.retry.max_attempts = 1
        config.timeouts.page_load = 15000
        return config
    
    def update(self, **kwargs) -> None:
        """Update configuration with provided values."""
        for key, value in kwargs.items():
            if hasattr(self, key):
                setattr(self, key, value)
            else:
                raise ValueError(f"Unknown configuration key: {key}")


# Global configuration instance
config = FidelityConfig.from_env()
