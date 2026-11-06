"""
Configuration management for Fidelity API.

Centralizes URLs, selectors, timeouts, and other configuration settings.
"""

import os
import platform
from dataclasses import dataclass
from typing import Any, Dict

from fake_useragent import UserAgent


@dataclass
class BrowserConfig:
    """Browser configuration settings."""

    headless: bool = True
    timeout: int = 15000  # milliseconds

    # Stealth settings
    stealth_enabled: bool = True
    disable_webgl: bool = True
    disable_software_rasterizer: bool = True
    useragent: str = None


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
        "username_input": "#dom-username-input",
        "password_input": "#dom-pswd-input",
        "login_button": 'button:has-text("Log in")',
        "totp_input": 'input[placeholder="XXXXXX"]',
        "continue_button": 'button:has-text("Continue")',
        "submit_button": 'button:has-text("Submit")',
        # "Remember this device" on the current 2FA page: a pvd checkbox whose
        # native input sits in its shadow root under a separate label that
        # receives clicks, so target the label (is_checked() reads its input).
        # The second label is the older UI's.
        "save_device_checkbox": (
            'label[for="dom-trust-device-checkbox"], '
            'label:has-text("Don\'t ask me again")'
        ),
        # Authentication error messages
        "invalid_credentials": 'p:has-text("You\'ve entered an incorrect username or password")',
        "rate_limit_error": 'h1:has-text("Sorry, we can\'t complete this action right now.")',
        "all_accounts_header": 'text="All accounts"',
        # 2FA selectors
        "totp_code_input": 'input[placeholder="XXXXX"]',
        "totp_code_prompt": 'text="Enter the code from your"',
        "send_notification_button": 'button:has-text("Send notification")',
        "notification_sent_header": 'h1:has-text("We sent a notification to")',
        "timeout_header": 'h1:has-text("Too much time has passed")',
        "try_another_way_link": 'a:has-text("Try another way")',
        "text_me_button": 'button:has-text("Text me the code")',
        "sms_code_input": 'input[placeholder="XXXXXX"]',
        # Navigation
        "fidelity_loading": [
            ".pvd-spinner__mask-inner",
            ".loading-spinner-mask-after",
            "pvd-loading-spinner",
        ],
        # Account page
        "account_dropdown": "#eq-ticket-account-label",
        "account_option": "option",
        "available_actions_button": 'button:has-text("Available Actions")',
        "download_menuitem": '[role="menuitem"]:has-text("Download")',
        "total_account_value": "div.pvd-description-list__item:has(dt:text-is('Total account value')) dd.pvd-description-list__description",
        "cash_available_withdraw": "div.pvd-description-list__item:has(dt:text-is('Cash available to withdraw')) dd.pvd-description-list__description",
        "total_account_value_legacy": "tr:has(th:text('Total account value')) td.pvd-table__data-cell--right",
        "cash_available_withdraw_legacy": "tr:has(th:text('Cash available to withdraw')) td.pvd-table__data-cell--right",
        # Trading page
        "symbol_input": "#eq-ticket-dest-symbol",
        "symbol_autosuggest": "#symbol-listbox-autosuggest",
        "quantity_container": ".eqt-quantity__container",
        "quantity_input": "#eqt-shared-quantity",
        "action_buy": 'label[for="buy-segment"]',
        "action_sell": 'label[for="sell-segment"]',
        "order_type_market": 'label[for="market-yes-segment"]',
        "order_type_limit": 'label[for="market-no-segment"]',
        "limit_price_container": "#limit-price",
        "limit_price_input": "#eqt-ordsel-limit-price-field",
        "preview_button": 'button:has-text("Preview order")',
        "place_order_button": 'button:has-text("Place order")',
        # Trading - Extended hours
        "extended_hours_trading": 'text="Extended hours trading"',
        "extended_hours_off": 'text="Extended hours trading: OffUntil 8:00 PM ET"',
        # Trading - Fee detection
        "foreign_settlement_fee": ':has-text("foreign settlement fee")',
        # Trading - Error messages
        "account_restricted_error": ':has-text("The account specified in this order is restricted.")',
        "insufficient_funds_error": ':has-text("The Estimated Order Value for this order exceeds your")',
        "position_not_owned_error": ':has-text("was not found in cash in account")',
        "conflicting_order_error": ':has-text("Due to an existing, conflicting order")',
        "close_dialog_button": 'button:has-text("Close dialog")',
        # Transfer page
        "from_dropdown": "select:first-of-type",
        "to_dropdown": "select:last-of-type",
        "transfer_amount_input": "#transfer-amount",
        # Common elements
        "error_dialog": 'div[role="dialog"]',
        "error_message": ".pvd-inline-alert__content",
        "success_message": 'text="Order received"',
        # Backwards compatibility
        "old_action_dropdown": ".eq-ticket-action-label",
        "old_action_buy": '[role="option"]:has-text("Buy")',
        "old_action_sell": '[role="option"]:has-text("Sell")',
        "old_quantity_container": "#eqt-mts-stock-quatity",
        "old_order_type_dropdown": "#dest-dropdownlist-button-ordertype",
        "old_limit_price_input": "#eqt-mts-limit-price",
        "old_limit_order_option": '[role="option"]:has-text("Limit")',
        "old_market_order_option": '[role="option"]:has-text("Market")',
        "old_limit_price_text": "Limit price",
        "old_limit_price_label": "Limit price",
    }

    @staticmethod
    def get_account_option_selector(account_number: str) -> str:
        """Get selector for specific account option in trading dropdown."""
        return f'[role="option"]:has-text("{account_number.upper()}")'

    # XPath selectors for complex elements
    XPATH_SELECTORS = {
        "account_balance": "//tr[@class='pvd-table__row'][2]/td[2]",
        "last_price": "//span[@class='last-price']",
        "quote_panel": "#quote-panel",
    }

    # Default configuration instances
    browser: BrowserConfig = BrowserConfig()
    timeouts: TimeoutConfig = TimeoutConfig()

    @classmethod
    def from_env(cls) -> "FidelityConfig":
        """Create configuration from environment variables."""
        config = cls()

        # Browser config from env
        config.browser.headless = (
            os.getenv("FIDELITY_HEADLESS", "true").lower() == "true"
        )
        config.browser.timeout = int(os.getenv("FIDELITY_TIMEOUT", "30000"))

        # Map current OS to fake_useragent OS names
        system = platform.system()
        os_mapping = {
            "Windows": "Windows",
            "Darwin": "Mac OS X",  # macOS
            "Linux": "Linux",
        }
        current_os = os_mapping.get(system, "Windows")  # Default to Windows if unknown

        # Generate a random Firefox user agent matching the current OS
        ua = UserAgent(browsers=["Firefox"], os=[current_os])
        config.browser.useragent = ua.random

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
