# src/haashi/utility/_levels.py

"""Turning level names, numbers and the ``LOG_LEVEL`` variable into levels (internal)."""

from __future__ import annotations

import logging
import os

from .exceptions import LoggingError

LEVEL_ENV_VAR = "LOG_LEVEL"
DEFAULT_LEVEL = logging.WARNING

# logging.getLevelNamesMapping() is 3.11+, and getLevelName(str) is deprecated.
_NAMES: dict[str, int] = {
    "CRITICAL": logging.CRITICAL,
    "FATAL": logging.CRITICAL,
    "ERROR": logging.ERROR,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "INFO": logging.INFO,
    "DEBUG": logging.DEBUG,
    "NOTSET": logging.NOTSET,
}


def parse_level(level: int | str, source: str = "level") -> int:
    """``logging.INFO``, ``20``, ``"20"``, ``"info"`` or ``"INFO"`` -> ``20``.

    Raises:
        LoggingError: If ``level`` is not a known level name or a number.
    """
    if isinstance(level, int):
        return level
    text = level.strip()
    if text.isdigit():
        return int(text)
    named = _NAMES.get(text.upper())
    if named is not None:
        return named
    raise LoggingError(
        f"{source} must be a level name (DEBUG, INFO, WARNING, ERROR, CRITICAL) "
        f"or a number, got {level!r}")


def resolve_level(level: int | str | None) -> int:
    """``level`` if given, else ``$LOG_LEVEL`` if set, else ``WARNING``."""
    if level is not None:
        return parse_level(level)
    from_env = os.environ.get(LEVEL_ENV_VAR, "").strip()
    if from_env:
        return parse_level(from_env, f"${LEVEL_ENV_VAR}")
    return DEFAULT_LEVEL
