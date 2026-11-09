"""Unit tests for the integration tests' credentials container."""

import pytest

from tests.integration.credentials import FidelityCredentials

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("totp_secret", ["JBSWY3DPEHPK3PXP", None])
def test_repr_shows_neither_the_password_nor_the_totp_secret(totp_secret: str | None) -> None:
    credentials = FidelityCredentials("someone", "hunter2-secret", totp_secret)

    shown = repr(credentials)

    assert "hunter2-secret" not in shown
    if totp_secret:
        assert totp_secret not in shown
    assert "someone" in shown
