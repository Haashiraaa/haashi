# src/haashi/utility/_console.py

"""How ``Logger`` prints records to the console (internal)."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, ClassVar, NamedTuple, TextIO, cast

from .uiux import Colors

DEFAULT_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


class ConsoleFormat(NamedTuple):
    """The layout of one console line.

    A ``NamedTuple`` rather than a dataclass: ``dataclasses`` imports
    ``inspect``, which would make ``import haashi.utility.logger`` slower.

    Default: ``[LEVEL] message``. ``show_time`` prefixes the time and
    ``show_name`` puts the logger's name after the level:
    ``2026-12-17 19:44:56 [INFO] billing: message``. A ``fmt`` string (stdlib
    ``%(...)s`` syntax) replaces the whole layout. ``json`` prints one JSON
    object per line instead (see ``JsonFormatter``).
    """

    show_time: bool = False
    show_name: bool = False
    time_format: str = DEFAULT_TIME_FORMAT
    fmt: str | None = None
    json: bool = False

    def pattern(self) -> str:
        if self.fmt is not None:
            return self.fmt
        parts = ["%(asctime)s"] if self.show_time else []
        parts.append("[%(levelname)s]")
        if self.show_name:
            parts.append("%(name)s:")
        parts.append("%(message)s")
        return " ".join(parts)


def record_fields(record: logging.LogRecord) -> dict[str, Any]:
    """Fields bound with ``Logger.bind`` (``{}`` for any other record)."""
    fields = getattr(record, "fields", None)
    return cast("dict[str, Any]", fields) if isinstance(fields, dict) else {}


def _field(key: str, value: Any) -> str:
    text = str(value)
    if not text or any(c.isspace() or c in "\"=" for c in text):
        text = json.dumps(text)  # quote values that would be ambiguous
    return f"{key}={text}"


def format_fields(record: logging.LogRecord) -> str:
    """`` key=value key2="two words"`` for the record's bound fields."""
    fields = record_fields(record)
    return "".join(f" {_field(k, v)}" for k, v in fields.items())


def _color_enabled(stream: TextIO, color: bool | None) -> bool:
    """Decide whether to emit ANSI colors.

    ``color=True/False`` forces it. Otherwise colors are used only when the
    stream is a terminal and the ``NO_COLOR`` environment variable
    (https://no-color.org) is unset, so log files and CI output stay clean.
    """
    if color is not None:
        return color
    if os.environ.get("NO_COLOR"):
        return False
    try:
        return stream.isatty()
    except (AttributeError, ValueError):  # missing or closed stream
        return False


class _ColorFormatter(logging.Formatter):
    """Paints each formatted record with the matching ``Colors`` helper."""

    _PAINTERS: ClassVar[dict[int, Callable[[str], str]]] = {
        logging.DEBUG: Colors.debug,
        logging.INFO: Colors.info,
        logging.WARNING: Colors.warning,
        logging.ERROR: Colors.error,
        logging.CRITICAL: Colors.error,
    }

    def __init__(self, layout: ConsoleFormat, use_color: Callable[[], bool]) -> None:
        super().__init__(layout.pattern(), layout.time_format)
        self._use_color = use_color

    def formatMessage(self, record: logging.LogRecord) -> str:
        return super().formatMessage(record) + format_fields(record)

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        painter = self._PAINTERS.get(record.levelno)
        if painter is None or not self._use_color():
            return text
        return painter(text)


class JsonFormatter(logging.Formatter):
    """One JSON object per record, for log collectors (Loki, Datadog, jq...).

    Keys: ``time`` (UTC, ISO 8601, milliseconds), ``level``, ``logger`` (only
    with ``show_name``), ``message``, then the fields bound with
    ``Logger.bind`` at the top level, and ``exception`` (the formatted
    traceback) when there is one. A field named like one of those keys is
    written as ``field_<key>`` so it never hides them. Values JSON can't
    encode are written with ``str()``.
    """

    def __init__(self, show_name: bool) -> None:
        super().__init__()
        self._show_name = show_name

    def format(self, record: logging.LogRecord) -> str:
        entry = self._core(record)
        for key, value in record_fields(record).items():
            entry[f"field_{key}" if key in _JSON_KEYS else key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str, ensure_ascii=False)

    def _core(self, record: logging.LogRecord) -> dict[str, Any]:
        when = datetime.fromtimestamp(record.created, tz=timezone.utc)
        entry: dict[str, Any] = {
            "time": when.isoformat(timespec="milliseconds"),
            "level": record.levelname,
        }
        if self._show_name:
            entry["logger"] = record.name
        entry["message"] = record.getMessage()
        return entry


_JSON_KEYS = frozenset({"time", "level", "logger", "message", "exception"})


def _formatter(layout: ConsoleFormat, use_color: Callable[[], bool]) -> logging.Formatter:
    if layout.json:
        return JsonFormatter(layout.show_name)
    return _ColorFormatter(layout, use_color)


def console_handler(layout: ConsoleFormat, color: bool | None) -> logging.StreamHandler[TextIO]:
    """A stderr handler printing ``layout``, colored per ``color`` rules."""
    handler: logging.StreamHandler[TextIO] = logging.StreamHandler()
    handler.setFormatter(
        _formatter(layout, lambda: _color_enabled(handler.stream, color)))
    return handler
