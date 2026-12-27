"""The settings one client launches its browser and waits with."""

from dataclasses import dataclass
from pathlib import Path

DEFAULT_PAGE_LOAD_TIMEOUT_MS = 60000
DEFAULT_ELEMENT_TIMEOUT_MS = 10000


@dataclass(frozen=True, kw_only=True)
class ClientSettings:
    """What FidelityAsyncClient's options set, except the session file's path.

    FidelityAsyncClient's class docstring says what each means. The client refuses bad
    timeouts; this class checks nothing.
    """

    headless: bool = True
    timezone_id: str | None = None
    executable_path: str | Path | None = None
    page_load_timeout_ms: int = DEFAULT_PAGE_LOAD_TIMEOUT_MS
    element_timeout_ms: int = DEFAULT_ELEMENT_TIMEOUT_MS
