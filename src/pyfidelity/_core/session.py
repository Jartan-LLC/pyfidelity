"""Session data models for Fidelity API.

Provides data structures for session management and restoration.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(kw_only=True)
class SessionData:
    """Container for session metadata and browser state.

    Used for session persistence and restoration across client instances.
    """

    username: str
    created_at: datetime
    last_validated_at: datetime
    browser_state: dict[str, Any]  # Playwright storage state
    is_authenticated: bool
    expires_at: datetime | None  # Session expiration time (UTC)
    metadata: dict[str, Any]  # For any additional metadata

    def __repr__(self) -> str:
        """Show the class name only: the browser state holds live login cookies."""
        return f"{type(self).__name__}()"
