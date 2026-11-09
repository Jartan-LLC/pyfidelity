"""
Logging utilities for Fidelity API.

Follows standard Python library logging practices - creates loggers but
does not configure them. Configuration is left to the application.
"""

import logging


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


# Package logger - modules should use get_logger(__name__) instead
logger = get_logger(__name__)
