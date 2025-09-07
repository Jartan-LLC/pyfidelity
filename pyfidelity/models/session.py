"""
Session data models for Fidelity API.

Provides data structures for session management and restoration.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Any, Optional


@dataclass
class SessionData:
    """
    Container for session metadata and browser state.
    
    Used for session persistence and restoration across client instances.
    """
    username: str
    created_at: datetime
    last_validated_at: datetime
    browser_state: Dict[str, Any]  # Playwright storage state
    is_authenticated: bool
    expires_at: Optional[datetime]  # Session expiration time (UTC)
    metadata: Dict[str, Any]  # For any additional metadata
