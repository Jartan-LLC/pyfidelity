"""Test package for fidelity-api."""

import pytest


def skip_if_camoufox_not_fetched(error):
    """Skip the test when `error` is start() failing for want of a fetched
    Camoufox browser (`python -m camoufox fetch`)."""
    if error.context.get("browser_not_fetched"):
        pytest.skip("Camoufox browser not fetched (python -m camoufox fetch)")
