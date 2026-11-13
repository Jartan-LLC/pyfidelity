"""Unit tests for FidelityConfig's factories (#62): each config owns its browser and
timeout settings, so building one never changes another's."""

import pytest

from pyfidelity import config as config_module
from pyfidelity.config import BrowserConfig, FidelityConfig, TimeoutConfig

pytestmark = pytest.mark.unit


def test_for_testing_returns_a_config():
    test_config = FidelityConfig.for_testing()

    assert test_config.browser.headless is True
    assert test_config.timeouts.page_load == 15000


def test_for_testing_leaves_other_configs_alone():
    module_settings = (
        config_module.config.browser.headless,
        config_module.config.timeouts.page_load,
    )

    FidelityConfig.for_testing()

    assert FidelityConfig().browser == BrowserConfig()
    assert FidelityConfig().timeouts == TimeoutConfig()
    assert (
        config_module.config.browser.headless,
        config_module.config.timeouts.page_load,
    ) == module_settings


def test_from_env_leaves_other_configs_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    module_headless = config_module.config.browser.headless
    monkeypatch.setenv("FIDELITY_HEADLESS", "false" if module_headless else "true")

    env_config = FidelityConfig.from_env()

    assert env_config.browser.headless is not module_headless
    assert FidelityConfig().browser == BrowserConfig()
    assert config_module.config.browser.headless is module_headless
