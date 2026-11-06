"""Unit tests for transfer-page account parsing.

Regression coverage for the Fidelity "Move money" redesign, which moved the
transfer page's account dropdown into a pvd-select shadow root. That template
emits indented markup, so option.inner_text() started returning text wrapped in
newlines and every account silently failed to parse, leaving get_accounts()
returning an empty list with no error.

These tests run offline - no real browser, no credentials.
"""

from unittest.mock import AsyncMock, Mock

import pytest

from pyfidelity.config import config
from pyfidelity.core.accounts import AsyncAccountModule
from pyfidelity.exceptions import AccountError, BrowserError


def parse(text):
    """Call the parser as an unbound helper (it touches no instance state)."""
    return AsyncAccountModule._parse_account_number_and_nickname(None, text)


# Whitespace captured from the pvd-select shadow DOM on the "Move money" page;
# account numbers are fakes.
SHADOW_DOM_OPTIONS = [
    (
        "\n              Individual (Z12345678)\n            ",
        ("Z12345678", "Individual"),
    ),
    (
        "\n              Individual (Z87654321)\n            ",
        ("Z87654321", "Individual"),
    ),
]

# The pre-redesign format, which must keep working.
LEGACY_OPTIONS = [
    ("Individual (Z12345678)", ("Z12345678", "Individual")),
    ("ROTH IRA (123456789)", ("123456789", "ROTH IRA")),
]

# Real dropdown entries that are not accounts and must be skipped.
NON_ACCOUNT_OPTIONS = [
    "\n              Select one\n            ",
    "\n              BANK OF AMERICA, N.A. (****0000)\n            ",
    "\n              Add a bank or recipient\n            ",
    "\n              Transfer an account to Fidelity\n            ",
]


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize("text,expected", SHADOW_DOM_OPTIONS)
def test_parses_shadow_dom_option_text(text, expected):
    """Option text wrapped in newlines and indentation still parses."""
    assert parse(text) == expected


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize("text,expected", LEGACY_OPTIONS)
def test_parses_legacy_option_text(text, expected):
    """The pre-redesign single-line format is unaffected."""
    assert parse(text) == expected


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize("text", NON_ACCOUNT_OPTIONS)
def test_rejects_non_account_options(text):
    """Placeholders, linked banks and action entries are not accounts."""
    assert parse(text) is None


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.parametrize("text", ["", None])
def test_rejects_empty_option_text(text):
    """Empty or missing option text is rejected rather than raising."""
    assert parse(text) is None


@pytest.mark.unit
@pytest.mark.accounts
def test_balance_selectors_target_description_list():
    """Balances live in a pvd description list, not the pre-redesign table."""
    for key in ("total_account_value", "cash_available_withdraw"):
        selector = config.SELECTORS[key]
        assert "pvd-description-list" in selector, f"{key} is not the current markup"
        assert "pvd-table" not in selector, f"{key} still targets the legacy table"


@pytest.mark.unit
@pytest.mark.accounts
def test_legacy_balance_selectors_retained():
    """The old table selectors stay available for _detect_balance_selectors."""
    for key in ("total_account_value_legacy", "cash_available_withdraw_legacy"):
        assert "pvd-table" in config.SELECTORS[key]


def module_showing(visible_keys):
    """An account module whose browser renders only the given balance markup."""
    visible = {config.SELECTORS[key] for key in visible_keys}
    browser = Mock(url="https://example.test/transfer")
    browser.wait_for_selector = AsyncMock()
    browser.is_visible = AsyncMock(side_effect=lambda selector: selector in visible)
    return AsyncAccountModule(browser)


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_detects_description_list_balances():
    """The current layout resolves to the description-list selectors."""
    module = module_showing(["total_account_value"])

    assert await module._detect_balance_selectors() == (
        config.SELECTORS["total_account_value"],
        config.SELECTORS["cash_available_withdraw"],
    )


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_detects_legacy_table_balances_with_a_single_wait():
    """The legacy layout resolves without first timing out on the current one."""
    module = module_showing(["total_account_value_legacy"])

    assert await module._detect_balance_selectors() == (
        config.SELECTORS["total_account_value_legacy"],
        config.SELECTORS["cash_available_withdraw_legacy"],
    )
    module.browser.wait_for_selector.assert_awaited_once_with(
        f"{config.SELECTORS['total_account_value']}, "
        f"{config.SELECTORS['total_account_value_legacy']}"
    )


@pytest.mark.unit
@pytest.mark.accounts
@pytest.mark.asyncio
async def test_missing_balances_raise_account_error():
    """When no known layout renders, the wait failure surfaces as AccountError."""
    module = module_showing([])
    timeout = BrowserError("Browser operation 'wait_for_selector' failed")
    module.browser.wait_for_selector = AsyncMock(side_effect=timeout)

    with pytest.raises(AccountError) as excinfo:
        await module._detect_balance_selectors()

    assert excinfo.value.__cause__ is timeout
    assert len(excinfo.value.context["tried_selectors"]) == 2
