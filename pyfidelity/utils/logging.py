"""
Logging utilities for Fidelity API.

Follows standard Python library logging practices - creates loggers but
does not configure them. Configuration is left to the application.
"""

import logging
from typing import Set


# Sensitive keywords to redact from logs
SENSITIVE_KEYWORDS: Set[str] = {
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "key",
    "auth",
    "totp",
    "otp",
    "pin",
    "code",
    "credential",
    "login",
}


def get_logger(name: str) -> logging.Logger:
    """
    Get a logger for the given name.

    This follows standard Python library practices - we create loggers
    but do not configure them. The application is responsible for
    configuring logging as needed.

    Args:
        name: Logger name (typically __name__)

    Returns:
        Logger instance
    """
    return logging.getLogger(name)


def sanitize_for_logging(data: dict) -> dict:
    """
    Sanitize a dictionary by redacting sensitive values.

    Args:
        data: Dictionary to sanitize

    Returns:
        Dictionary with sensitive values redacted
    """
    if not isinstance(data, dict):
        return data

    sanitized = {}
    for key, value in data.items():
        key_lower = key.lower()
        if any(sensitive in key_lower for sensitive in SENSITIVE_KEYWORDS):
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = sanitize_for_logging(value)
        else:
            sanitized[key] = value

    return sanitized


# Package logger - modules should use get_logger(__name__) instead
logger = get_logger(__name__)
