"""Credential management for integration tests.

Handles secure loading of Fidelity credentials from environment variables
"""

import os
from typing import NamedTuple, Optional


class FidelityCredentials(NamedTuple):
    """Container for Fidelity credentials."""

    username: str
    password: str
    totp_secret: Optional[str] = None

    def __repr__(self):
        """Show the username only: a traceback or log that prints this object must
        not print the password or the TOTP secret."""
        totp = "None" if self.totp_secret is None else "'***'"
        return (
            f"FidelityCredentials(username={self.username!r}, password='***', "
            f"totp_secret={totp})"
        )


def get_credentials() -> Optional[FidelityCredentials]:
    """
    Get Fidelity credentials from environment variables

    Priority order:
    1. Environment variables

    Returns:
        FidelityCredentials if available, None otherwise
    """
    # Try environment variables first
    username = os.getenv("FIDELITY_USERNAME")
    password = os.getenv("FIDELITY_PASSWORD")
    totp_secret = os.getenv("FIDELITY_TOTP_SECRET")

    if username and password:
        return FidelityCredentials(
            username=username, password=password, totp_secret=totp_secret
        )

    return None


def has_credentials() -> bool:
    """Check if credentials are available."""
    creds = get_credentials()
    return (
        creds is not None and creds.username is not None and creds.password is not None
    )


def has_totp_secret() -> bool:
    """Check if TOTP secret is available."""
    creds = get_credentials()
    return creds is not None and creds.totp_secret is not None


if __name__ == "__main__":
    # Test credential loading
    creds = get_credentials()
    if creds is not None:
        print("✓ Username found: {creds.username}")
        print("✓ Password found.")
        if creds.totp_secret:
            print("✓ TOTP secret found.")
        else:
            print("✗ TOTP secret not found.")
    else:
        print("✗ No credentials found.")

    print("\nTo set up credentials:")
    print("   export FIDELITY_USERNAME='your_username'")
    print("   export FIDELITY_PASSWORD='your_password'")
    print("   export FIDELITY_TOTP_SECRET='your_totp_secret'  # optional")
