# src/haashi/utility/handlers.py

"""Standard ``logging.Handler`` classes backed by haashi's error logs."""

from __future__ import annotations

import logging

from ._console import record_fields
from ._types import ErrorWriter, PathLike
from .exceptions import LoggedError


class ErrorLogHandler(logging.Handler):
    """A ``logging.Handler`` that persists records with an error writer.

    Attach it to any standard logger (the root logger, a library's logger, or
    ``Logger(...).logger``) and every record at ``level`` or above is written
    to a JSONL error log by default, or to any ``ErrorWriter``.

    A record logged with an exception (``logger.exception(...)`` or
    ``exc_info=True``) stores that exception and its traceback. A record
    without one stores a :class:`LoggedError` carrying the message, so
    ``logger.error("disk full")`` is persisted too (``only_exceptions=True``
    skips those).

    The entry's ``context`` is, in order: ``extra={"context": ...}`` on the
    call, a ``context`` bound with ``Logger.bind``, the handler's ``context``,
    then the logger's name.

    Like every stdlib handler, a failure while writing is reported through
    ``handleError`` (printed to stderr) and never raised into your code.

    Example:
        >>> import logging
        >>> from haashi.utility import ErrorLogHandler, JsonlErrorLogger
        >>> handler = ErrorLogHandler(JsonlErrorLogger(log_dir="/var/log/myapp"))
        >>> logging.getLogger().addHandler(handler)
        >>> try:
        ...     1 / 0
        ... except ZeroDivisionError:
        ...     logging.getLogger("billing").exception("charge failed")
    """

    def __init__(
        self,
        writer: ErrorWriter | None = None,
        level: int = logging.ERROR,
        *,
        path: PathLike | None = None,
        use_script_dir: bool = True,
        context: str | None = None,
        only_exceptions: bool = False,
    ) -> None:
        """
        Args:
            writer: Where entries go. Default: a ``JsonlErrorLogger()``.
            level: Lowest level persisted. Default ``logging.ERROR``.
            path: Log file, forwarded to ``writer.log_error``.
            use_script_dir: Forwarded to ``writer.log_error``.
            context: Default ``context`` label for entries.
            only_exceptions: Skip records that carry no exception.
        """
        super().__init__(level)
        if writer is None:
            from .logger import JsonlErrorLogger

            writer = JsonlErrorLogger()
        self.writer: ErrorWriter = writer
        self.path = path
        self.use_script_dir = use_script_dir
        self.context = context
        self.only_exceptions = only_exceptions

    def emit(self, record: logging.LogRecord) -> None:
        exception = _record_exception(record)
        if exception is None and self.only_exceptions:
            return
        try:
            self.writer.log_error(
                exception or LoggedError(record.getMessage()),
                context=self._context(record),
                path=self.path,
                use_script_dir=self.use_script_dir,
            )
        except Exception:
            self.handleError(record)

    def _context(self, record: logging.LogRecord) -> str:
        extra = getattr(record, "context", None)
        if extra is None:
            extra = record_fields(record).get("context")
        if extra is not None:
            return str(extra)
        return self.context or record.name


def _record_exception(record: logging.LogRecord) -> BaseException | None:
    if not record.exc_info:
        return None
    return record.exc_info[1]
