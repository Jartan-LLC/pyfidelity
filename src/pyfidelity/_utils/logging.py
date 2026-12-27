"""The library's loggers. Configuring them is left to the application."""

import logging


def get_logger(name: str) -> logging.Logger:
    """Return the logger of a module, without configuring it.

    Args:
        name: The module's `__name__`, or the name to log under.

    Returns:
        The logger.
    """
    return logging.getLogger(name)


# Package logger - modules should use get_logger(__name__) instead
logger = get_logger(__name__)
