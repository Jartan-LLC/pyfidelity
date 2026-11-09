"""Unit tests for ticking the 2FA page's remember-this-device checkbox.

A remembered device skips 2FA on later logins and is one Fidelity trusts. The
SMS path calls _save_device() twice (from _handle_2fa() and submit_2fa()), so
it must never untick a box it already ticked.

Mocked-browser tests run offline; the shadow-DOM test launches the locally
fetched Camoufox browser against synthetic markup - no network - and skips when
it was never fetched (`python -m camoufox fetch`).
"""

from unittest.mock import AsyncMock, Mock, patch

import pytest

from pyfidelity.config import config
from pyfidelity.core.auth import AsyncAuthModule
from pyfidelity.core.browser import AsyncBrowserManager
from pyfidelity.exceptions import BrowserError
from tests import skip_if_camoufox_not_fetched


def auth_with_checkbox(visible: bool, checked_states: list[bool]) -> tuple[AsyncAuthModule, Mock]:
    browser = Mock(
        is_visible=AsyncMock(return_value=visible),
        is_checked=AsyncMock(side_effect=checked_states),
        click=AsyncMock(),
    )
    return AsyncAuthModule(browser), browser


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_ticks_unchecked_box_once():
    auth, browser = auth_with_checkbox(visible=True, checked_states=[False, True])

    with patch("pyfidelity.core.auth.logger") as logger:
        await auth._save_device()

    browser.click.assert_awaited_once()
    logger.warning.assert_not_called()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_leaves_ticked_box_alone():
    """A second call must not click again, which would untick the box."""
    auth, browser = auth_with_checkbox(visible=True, checked_states=[True])

    await auth._save_device()

    browser.click.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_does_nothing_without_checkbox():
    auth, browser = auth_with_checkbox(visible=False, checked_states=[])

    await auth._save_device()

    browser.click.assert_not_awaited()
    browser.is_checked.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_warns_when_tick_does_not_hold():
    auth, _ = auth_with_checkbox(visible=True, checked_states=[False, False])

    with patch("pyfidelity.core.auth.logger") as logger:
        await auth._save_device()

    logger.warning.assert_called_once()


# Synthetic stand-in for the 2FA page's checkbox, shaped like the live one: a
# custom element whose shadow root holds the native input and, on top of it, a
# separate label linked by `for`. The label intercepts clicks aimed at the input.
REMEMBER_DEVICE_PAGE = """
<script>
customElements.define("pvd-cc-auth-checkbox", class extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: "open"}).innerHTML =
      '<div style="position: relative">' +
      '<input class="pvd-checkbox__checkbox" type="checkbox"' +
      ' id="dom-trust-device-checkbox" style="margin: 0">' +
      '<label class="pvd-checkbox__label" for="dom-trust-device-checkbox"' +
      ' style="position: absolute; inset: 0 auto auto 0;' +
      ' width: 220px; height: 24px">Remember this device</label>' +
      '</div>';
  }
});
</script>
<pvd-cc-auth-checkbox pvd-id="dom-trust-device-checkbox"
                      pvd-text="Remember this device"></pvd-cc-auth-checkbox>
"""


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.asyncio
async def test_ticks_shadow_dom_checkbox_and_keeps_it_ticked(monkeypatch: pytest.MonkeyPatch):
    """The selector reaches the checkbox through the shadow root, clicks what
    receives the click (its label), and calling _save_device() twice, as the
    SMS path does, leaves it ticked."""
    # A click that cannot land fails at this timeout instead of the default 10 s.
    monkeypatch.setattr(config.timeouts, "element_wait", 2000)
    browser = AsyncBrowserManager(headless=True)
    try:
        await browser.start()
    except BrowserError as e:
        skip_if_camoufox_not_fetched(e)
        raise
    try:
        assert browser.page is not None
        await browser.page.set_content(REMEMBER_DEVICE_PAGE)
        auth = AsyncAuthModule(browser)

        await auth._save_device()
        await auth._save_device()

        checkbox = browser.page.locator("pvd-cc-auth-checkbox input[type=checkbox]")
        assert await checkbox.is_checked()
    finally:
        await browser.close()
