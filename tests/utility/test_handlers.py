"""ErrorLogHandler: haashi error logs behind the standard logging.Handler API."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from haashi.utility import (
    ErrorLogger,
    ErrorLogHandler,
    JsonlErrorLogger,
    LoggedError,
    Logger,
)


@pytest.fixture
def std_logger() -> Iterator[logging.Logger]:
    """A private stdlib logger, detached from the registry and the root."""
    lg = logging.Logger("app.billing", logging.DEBUG)
    lg.propagate = False
    yield lg
    for h in list(lg.handlers):
        lg.removeHandler(h)


def entries(writer: JsonlErrorLogger | ErrorLogger) -> list[dict[str, str]]:
    return cast("list[dict[str, str]]", writer.view_error_entries(limit=None))


class TestErrorLogHandlerWrites:
    def test_exception_record_stores_the_real_exception(
        self, tmp_path: Path, std_logger: logging.Logger
    ) -> None:
        writer = JsonlErrorLogger(log_dir=tmp_path)
        std_logger.addHandler(ErrorLogHandler(writer))
        try:
            raise ZeroDivisionError("division by zero")
        except ZeroDivisionError:
            std_logger.exception("charge failed")
        [entry] = entries(writer)
        assert entry["type"] == "ZeroDivisionError"
        assert "Traceback" in entry["traceback"]
        assert entry["context"] == "app.billing"

    def test_plain_error_is_stored_as_logged_error(
        self, tmp_path: Path, std_logger: logging.Logger
    ) -> None:
        writer = JsonlErrorLogger(log_dir=tmp_path)
        std_logger.addHandler(ErrorLogHandler(writer))
        std_logger.error("disk %s", "full")
        [entry] = entries(writer)
        assert entry["type"] == LoggedError.__name__
        assert entry["message"] == "disk full"

    def test_records_below_level_are_skipped(
        self, tmp_path: Path, std_logger: logging.Logger
    ) -> None:
        writer = JsonlErrorLogger(log_dir=tmp_path)
        std_logger.addHandler(ErrorLogHandler(writer))
        std_logger.warning("just a warning")
        assert entries(writer) == []

    def test_only_exceptions_skips_plain_records(
        self, tmp_path: Path, std_logger: logging.Logger
    ) -> None:
        writer = JsonlErrorLogger(log_dir=tmp_path)
        std_logger.addHandler(ErrorLogHandler(writer, only_exceptions=True))
        std_logger.error("no exception here")
        assert entries(writer) == []

    def test_works_with_the_json_array_error_logger(
        self, tmp_path: Path, std_logger: logging.Logger
    ) -> None:
        writer = ErrorLogger(log_dir=tmp_path)
        std_logger.addHandler(ErrorLogHandler(writer, level=logging.WARNING))
        std_logger.warning("heads up")
        assert [e["message"] for e in entries(writer)] == ["heads up"]

    def test_default_writer_is_jsonl(self) -> None:
        assert isinstance(ErrorLogHandler().writer, JsonlErrorLogger)


class TestErrorLogHandlerContext:
    def test_extra_context_wins(
        self, tmp_path: Path, std_logger: logging.Logger
    ) -> None:
        writer = JsonlErrorLogger(log_dir=tmp_path)
        std_logger.addHandler(ErrorLogHandler(writer, context="handler"))
        std_logger.error("x", extra={"context": "job-42"})
        assert entries(writer)[0]["context"] == "job-42"

    def test_bound_context_is_used(self, tmp_path: Path) -> None:
        writer = JsonlErrorLogger(log_dir=tmp_path)
        lg = Logger()
        lg.logger.addHandler(ErrorLogHandler(writer, context="handler"))
        lg.bind(context="job-7").error("x")
        assert entries(writer)[0]["context"] == "job-7"

    def test_handler_context_beats_logger_name(
        self, tmp_path: Path, std_logger: logging.Logger
    ) -> None:
        writer = JsonlErrorLogger(log_dir=tmp_path)
        std_logger.addHandler(ErrorLogHandler(writer, context="handler"))
        std_logger.error("x")
        assert entries(writer)[0]["context"] == "handler"

    def test_path_is_forwarded(
        self, tmp_path: Path, std_logger: logging.Logger
    ) -> None:
        target = tmp_path / "custom.jsonl"
        std_logger.addHandler(ErrorLogHandler(JsonlErrorLogger(), path=target))
        std_logger.error("x")
        assert target.exists()


class TestErrorLogHandlerSafety:
    def test_write_failure_never_raises(
        self, std_logger: logging.Logger, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        class Broken:
            def log_error(self, *args: object, **kwargs: object) -> Path:
                raise OSError("disk gone")

        monkeypatch.setattr(logging, "raiseExceptions", True)
        std_logger.addHandler(ErrorLogHandler(Broken()))
        std_logger.error("x")  # must not raise
        assert "disk gone" in capsys.readouterr().err

    def test_attaches_to_a_haashi_logger(self, tmp_path: Path) -> None:
        writer = JsonlErrorLogger(log_dir=tmp_path)
        lg = Logger()
        lg.logger.addHandler(ErrorLogHandler(writer))
        lg.error("from haashi")
        assert entries(writer)[0]["message"] == "from haashi"
