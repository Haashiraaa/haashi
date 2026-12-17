
import io
import json
import logging
import multiprocessing
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from haashi.utility import Colors, ErrorLogger, FileHandler, JsonlErrorLogger, Logger, LoggingError

# fmt: off
from haashi.utility._filelock import file_lock  # pyright: ignore[reportPrivateUsage]

# fmt: on
from haashi.utility.logger import _iter_lines_reverse
from tests.utility.helpers import FakeTTY, boom, get_handler, messages, worker

# ---- Logger: isolation --------------------------------------------------------

class TestLoggerIsolation:
    def test_instances_have_independent_levels(self) -> None:
        quiet = Logger(level=logging.ERROR)
        loud = Logger(level=logging.DEBUG)
        assert quiet.logger.level == logging.ERROR
        assert loud.logger.level == logging.DEBUG

    def test_library_does_not_touch_root_logging(self) -> None:
        root = logging.getLogger()
        handlers, level = list(root.handlers), root.level
        from haashi.utility import Benchmark

        Logger()
        ErrorLogger()
        FileHandler()
        Benchmark()
        assert root.handlers == handlers
        assert root.level == level

    def test_each_logger_gets_a_distinct_underlying_logger(self) -> None:
        names = {Logger().logger.name for _ in range(5)}
        assert len(names) == 5


# ---- Logger: colors -----------------------------------------------------------

class TestLoggerColors:
    def test_warning_has_no_ansi_codes_when_not_a_tty(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        Logger().warning("careful")
        err = capsys.readouterr().err
        assert "careful" in err
        assert "\033[" not in err

    @pytest.mark.parametrize(
        ("method", "painter"),
        [
            ("debug", Colors.debug),
            ("info", Colors.info),
            ("warning", Colors.warning),
            ("error", Colors.error),
        ],
    )
    def test_forced_color_uses_the_colors_class(
        self, method: str, painter: Callable[[str], str],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        lg = Logger(logging.DEBUG, color=True)
        getattr(lg, method)("msg")
        assert capsys.readouterr().err == painter(
            f"[{method.upper()}] msg") + "\n"

    @pytest.mark.parametrize("method", ["debug", "info", "warning", "error"])
    def test_color_false_never_emits_ansi(
        self, method: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lg = Logger(logging.DEBUG, color=False)
        # a real terminal, but color is forced off
        get_handler(lg).setStream(FakeTTY())
        getattr(lg, method)("msg")
        # type: ignore[attr-defined]
        assert "\033[" not in get_handler(lg).stream.getvalue()

    def test_auto_color_is_off_when_not_a_terminal(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        Logger(logging.DEBUG).error("plain")
        assert capsys.readouterr().err == "[ERROR] plain\n"

    def test_auto_color_is_on_for_a_terminal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("NO_COLOR", raising=False)
        lg = Logger(logging.DEBUG)
        stream = FakeTTY()
        get_handler(lg).setStream(stream)
        lg.error("boom")
        assert stream.getvalue() == Colors.error("[ERROR] boom") + "\n"

    def test_no_color_env_overrides_terminal_detection(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("NO_COLOR", "1")
        lg = Logger(logging.DEBUG)
        stream = FakeTTY()
        get_handler(lg).setStream(stream)
        lg.error("boom")
        assert stream.getvalue() == "[ERROR] boom\n"

    def test_explicit_color_true_beats_no_color_env(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("NO_COLOR", "1")
        Logger(logging.DEBUG, color=True).info("hi")
        assert "\033[" in capsys.readouterr().err

    def test_closed_stream_does_not_crash_color_detection(self) -> None:
        lg = Logger(logging.DEBUG)
        stream = io.StringIO()
        get_handler(lg).setStream(stream)
        stream.close()
        # isatty() on a closed stream raises ValueError; detection must swallow it.
        # pyright: ignore[reportPrivateUsage]
        from haashi.utility._console import _color_enabled  # pyright: ignore[reportPrivateUsage]

        assert _color_enabled(stream, None) is False

    def test_exception_traceback_is_colored_as_error(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        lg = Logger(logging.INFO, color=True)
        try:
            raise KeyError("k")
        except KeyError:
            lg.exception("lookup failed")
        err = capsys.readouterr().err
        assert err.startswith(Colors.BOLD + Colors.RED)
        assert "KeyError" in err and err.rstrip("\n").endswith(Colors.RESET)


# ---- Logger: persisting errors ------------------------------------------------

class TestLoggerPersistence:
    def test_error_persists_when_asked(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        log = tmp_path / "l.json"
        exc = boom()
        Logger(logging.INFO).error(
            "failed", exception=exc, save_to_json=True, path=log,
            use_script_dir=False, context="ctx",
        )
        entries = json.loads(log.read_text())
        assert entries[0]["context"] == "ctx"
        err = capsys.readouterr().err
        assert "failed" in err and str(log) in err

    def test_error_uses_supplied_error_logger(self, tmp_path: Path) -> None:
        class Spy(ErrorLogger):
            called = 0

            # type: ignore[no-untyped-def]
            def log_error(self, *args, **kwargs) -> Path:
                Spy.called += 1
                return super().log_error(*args, **kwargs)

        Logger().error("x", exception=boom(), save_to_json=True, error_logger=Spy(),
                       path=tmp_path / "s.json", use_script_dir=False)
        assert Spy.called == 1

    def test_error_save_requires_exception(self) -> None:
        with pytest.raises(LoggingError):
            Logger().error("oops", save_to_json=True)

    def test_error_without_saving_writes_nothing(self, tmp_path: Path) -> None:
        Logger().error("just console", path=tmp_path / "n.json", use_script_dir=False)
        assert not (tmp_path / "n.json").exists()

    def test_exception_outside_except_raises(self) -> None:
        with pytest.raises(LoggingError):
            Logger().exception("nothing to log")

    def test_exception_inside_except_persists(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        log = tmp_path / "x.json"
        try:
            raise KeyError("missing")
        except KeyError:
            Logger(logging.INFO).exception(
                "lookup failed", save_to_json=True, path=log, use_script_dir=False)
        assert json.loads(log.read_text())[0]["type"] == "KeyError"
        err = capsys.readouterr().err
        assert "lookup failed" in err and "KeyError" in err  # traceback is shown

    def test_uses_default_error_logger_and_call_can_override(self, tmp_path: Path) -> None:
        default = ErrorLogger(log_dir=tmp_path / "default")
        other = ErrorLogger(log_dir=tmp_path / "other")
        lg = Logger(error_logger=default)

        lg.error("a", exception=boom(), save_to_json=True)
        lg.error("b", exception=boom(), save_to_json=True, error_logger=other)

        assert (tmp_path / "default" / "errors_log.json").exists()
        assert (tmp_path / "other" / "errors_log.json").exists()

    def test_can_persist_through_jsonl_logger(self, tmp_path: Path) -> None:
        lg = Logger(error_logger=JsonlErrorLogger(log_dir=tmp_path))
        lg.error("failed", exception=boom(), save_to_json=True)
        lg.critical("fatal", exception=boom(), save_to_json=True)
        assert len((tmp_path / "errors_log.jsonl").read_text().splitlines()) == 2


# ---- Logger.critical ----------------------------------------------------------

class TestLoggerCritical:
    def test_logs_at_critical_level_styled_like_errors(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        Logger(logging.DEBUG, color=True).critical("meltdown")
        assert capsys.readouterr().err == Colors.error(
            "[CRITICAL] meltdown") + "\n"

    def test_is_plain_when_not_a_terminal(self, capsys: pytest.CaptureFixture[str]) -> None:
        Logger().critical("meltdown")
        assert capsys.readouterr().err == "[CRITICAL] meltdown\n"

    def test_shows_even_at_the_highest_level(self, capsys: pytest.CaptureFixture[str]) -> None:
        Logger(logging.CRITICAL).error("hidden")
        Logger(logging.CRITICAL).critical("shown")
        err = capsys.readouterr().err
        assert "hidden" not in err and "shown" in err

    def test_persists_when_asked(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        log = tmp_path / "c.json"
        Logger().critical(
            "fatal", exception=boom(), save_to_json=True, path=log,
            use_script_dir=False, context="boot")
        assert json.loads(log.read_text())[0]["context"] == "boot"
        err = capsys.readouterr().err
        assert "[CRITICAL] fatal" in err and str(log) in err

    def test_save_requires_exception(self) -> None:
        with pytest.raises(LoggingError):
            Logger().critical("oops", save_to_json=True)

    def test_uses_the_loggers_default_error_logger(self, tmp_path: Path) -> None:
        lg = Logger(error_logger=ErrorLogger(log_dir=tmp_path))
        lg.critical("x", exception=boom(), save_to_json=True)
        assert (tmp_path / "errors_log.json").exists()


# ---- Logger: line layout -------------------------------------------------------

class TestLoggerFormat:
    def test_default_layout_is_unchanged(self, capsys: pytest.CaptureFixture[str]) -> None:
        Logger().warning("x")
        assert capsys.readouterr().err == "[WARNING] x\n"

    def test_name_is_shown_and_used_for_records(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        lg = Logger(name="billing")
        lg.warning("x")
        assert capsys.readouterr().err == "[WARNING] billing: x\n"
        assert lg.logger.name == "billing"

    def test_show_time_prefixes_the_time(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        Logger(show_time=True, time_format="%Y").warning("x")
        err = capsys.readouterr().err
        assert re.fullmatch(r"\d{4} \[WARNING\] x\n", err), err

    def test_time_and_name_together(self, capsys: pytest.CaptureFixture[str]) -> None:
        Logger(name="api", show_time=True, time_format="T").warning("x")
        assert capsys.readouterr().err == "T [WARNING] api: x\n"

    def test_fmt_replaces_the_layout(self, capsys: pytest.CaptureFixture[str]) -> None:
        Logger(fmt="%(levelname)s|%(message)s").warning("x")
        assert capsys.readouterr().err == "WARNING|x\n"

    def test_named_loggers_are_still_independent(self) -> None:
        a, b = Logger(name="same"), Logger(name="same", level=logging.DEBUG)
        assert a.logger is not b.logger
        assert a.logger.level != b.logger.level
        assert "same" not in logging.Logger.manager.loggerDict

    def test_color_still_wraps_the_whole_line(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        Logger(name="api", color=True).warning("x")
        assert capsys.readouterr().err == Colors.warning("[WARNING] api: x") + "\n"


# ---- Logger: levels and stdlib-style calls ---------------------------------------

class TestLoggerLevelsAndArgs:
    def test_level_comes_from_log_level_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LOG_LEVEL", "debug")
        assert Logger().level == logging.DEBUG
        assert Logger(logging.ERROR).level == logging.ERROR

    def test_level_names_and_setter(self) -> None:
        lg = Logger(level="info")
        assert lg.level == logging.INFO
        lg.level = "error"
        assert lg.logger.level == logging.ERROR
        assert lg.is_enabled_for("critical")
        assert not lg.is_enabled_for(logging.WARNING)

    def test_args_are_percent_formatted(self, capsys: pytest.CaptureFixture[str]) -> None:
        Logger("debug").debug("rows=%d of %s", 3, "x")
        assert capsys.readouterr().err == "[DEBUG] rows=3 of x\n"

    def test_args_are_not_formatted_when_hidden(self) -> None:
        class Loud:
            def __str__(self) -> str:
                raise AssertionError("formatted a hidden message")

        Logger("warning").info("value: %s", Loud())

    def test_percent_without_args_is_left_alone(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        Logger().warning("100% done")
        assert capsys.readouterr().err == "[WARNING] 100% done\n"

    def test_log_takes_any_level(self, capsys: pytest.CaptureFixture[str]) -> None:
        Logger().log("error", "code %d", 7)
        assert capsys.readouterr().err == "[ERROR] code 7\n"

    @pytest.mark.parametrize("method", ["warning", "error", "critical", "log"])
    def test_location_fields_point_at_the_caller(
        self, method: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        lg = Logger(fmt="%(funcName)s %(filename)s")
        if method == "log":
            lg.log(logging.WARNING, "x")
        else:
            getattr(lg, method)("x")
        name = "test_location_fields_point_at_the_caller"
        assert capsys.readouterr().err == f"{name} test_logger.py\n"

    def test_exception_location_points_at_the_caller(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        try:
            raise ValueError("bad")
        except ValueError:
            Logger(fmt="%(funcName)s").exception("x")
        first = capsys.readouterr().err.splitlines()[0]
        assert first == "test_exception_location_points_at_the_caller"


# ---- Logger.bind ------------------------------------------------------------------

class TestLoggerBind:
    def test_fields_are_appended_to_the_line(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        Logger().bind(request_id="a1", user=7).warning("paid")
        assert capsys.readouterr().err == "[WARNING] paid request_id=a1 user=7\n"

    def test_ambiguous_values_are_quoted(self, capsys: pytest.CaptureFixture[str]) -> None:
        Logger().bind(note="two words", empty="").warning("x")
        assert capsys.readouterr().err == '[WARNING] x note="two words" empty=""\n'

    def test_parent_is_unchanged(self, capsys: pytest.CaptureFixture[str]) -> None:
        parent = Logger()
        child = parent.bind(a=1)
        parent.warning("plain")
        assert capsys.readouterr().err == "[WARNING] plain\n"
        assert parent.fields == {}
        assert child.fields == {"a": 1}

    def test_binding_again_merges_and_overrides(self) -> None:
        lg = Logger().bind(a=1, b=2).bind(b=3, c=4)
        assert lg.fields == {"a": 1, "b": 3, "c": 4}

    def test_child_shares_the_underlying_logger(self) -> None:
        parent = Logger(level=logging.INFO)
        assert parent.bind(a=1).logger is parent.logger

    def test_fields_come_before_the_traceback(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        try:
            raise ValueError("bad")
        except ValueError:
            Logger().bind(job=5).exception("failed")
        first, *rest = capsys.readouterr().err.splitlines()
        assert first == "[ERROR] failed job=5"
        assert rest[0].startswith("Traceback")

    def test_fields_are_on_the_record(self, caplog: pytest.LogCaptureFixture) -> None:
        Logger(propagate=True).bind(a=1).warning("x")
        assert getattr(caplog.records[0], "fields") == {"a": 1}  # noqa: B009

    def test_bound_context_is_used_when_persisting(self, tmp_path: Path) -> None:
        writer = JsonlErrorLogger(log_dir=tmp_path)
        lg = Logger(error_logger=writer).bind(context="job-42")
        lg.error("x", exception=boom(), save_to_json=True)
        lg.error("y", exception=boom(), save_to_json=True, context="explicit")
        contexts = [cast("dict[str, str]", e)["context"] for e in writer.view_error_entries()]
        assert contexts == ["job-42", "explicit"]


# ---- Logger: JSON console mode ---------------------------------------------------

def json_lines(err: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in err.splitlines()]


class TestLoggerJson:
    def test_one_object_per_line(self, capsys: pytest.CaptureFixture[str]) -> None:
        lg = Logger(json=True)
        lg.warning("a %s", "b")
        lg.error("c")
        first, second = json_lines(capsys.readouterr().err)
        assert first["level"] == "WARNING"
        assert first["message"] == "a b"
        assert second["message"] == "c"
        assert set(first) == {"time", "level", "message"}

    def test_time_is_utc_iso(self, capsys: pytest.CaptureFixture[str]) -> None:
        Logger(json=True).warning("x")
        [entry] = json_lines(capsys.readouterr().err)
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+00:00", str(entry["time"]))

    def test_name_and_bound_fields(self, capsys: pytest.CaptureFixture[str]) -> None:
        Logger(json=True, name="api").bind(user=7, level="x", path=Path("p")).warning("m")
        [entry] = json_lines(capsys.readouterr().err)
        assert entry["logger"] == "api"
        assert entry["user"] == 7
        assert entry["field_level"] == "x"
        assert entry["level"] == "WARNING"
        assert entry["path"] == "p"

    def test_exception_is_one_line(self, capsys: pytest.CaptureFixture[str]) -> None:
        try:
            raise ValueError("bad")
        except ValueError:
            Logger(json=True).exception("failed")
        [entry] = json_lines(capsys.readouterr().err)
        assert "ValueError: bad" in str(entry["exception"])

    def test_never_colored(self, capsys: pytest.CaptureFixture[str]) -> None:
        Logger(json=True, color=True).warning("x")
        assert "\033[" not in capsys.readouterr().err

    def test_fmt_and_json_conflict(self) -> None:
        with pytest.raises(LoggingError, match="can't be combined"):
            Logger(json=True, fmt="%(message)s")


# ---- Logger: propagation to stdlib logging -----------------------------------

class TestLoggerPropagate:
    def test_off_by_default_so_caplog_sees_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        Logger().warning("private")
        assert caplog.records == []

    def test_caplog_sees_records_when_on(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        lg = Logger(propagate=True)
        lg.warning("shared")
        assert [r.getMessage() for r in caplog.records] == ["shared"]
        assert caplog.records[0].name == lg.logger.name

    def test_own_level_still_filters(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.DEBUG)
        Logger(level=logging.ERROR, propagate=True).warning("hidden")
        assert caplog.records == []

    def test_console_output_is_unchanged(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        Logger(propagate=True).warning("both")
        assert "[WARNING] both" in capsys.readouterr().err

    def test_can_be_switched_off_again(self, caplog: pytest.LogCaptureFixture) -> None:
        lg = Logger(propagate=True)
        lg.propagate = False
        lg.warning("private again")
        assert caplog.records == []
        assert lg.logger.parent is None

    def test_does_not_register_the_logger(self) -> None:
        before = set(logging.Logger.manager.loggerDict)
        Logger(propagate=True)
        assert set(logging.Logger.manager.loggerDict) == before


# ---- ErrorLogger: writing and reading -----------------------------------------

class TestErrorLogger:
    def test_log_error_appends_across_calls(self, tmp_path: Path) -> None:
        el = ErrorLogger()
        log = tmp_path / "e.json"
        el.log_error(boom(), context="one", path=log, use_script_dir=False)
        el.log_error(boom(), context="two", path=log, use_script_dir=False)

        entries = json.loads(log.read_text())
        assert isinstance(entries, list)
        assert [e["context"] for e in entries] == ["one", "two"]
        assert entries[0]["type"] == "ValueError"
        assert "boom" in entries[0]["traceback"]

    def test_log_error_prunes_to_max_entries(self, tmp_path: Path) -> None:
        el = ErrorLogger()
        log = tmp_path / "e.json"
        for i in range(5):
            el.log_error(boom(), context=str(i), path=log,
                         use_script_dir=False, max_entries=3)
        entries = el.view_error_entries(
            path=log, use_script_dir=False, limit=None)
        # fmt: off
        assert [e["context"] for e in entries] == ["2", "3", "4"]  # type: ignore[index]
        # fmt: on

    def test_timestamp_respects_utc_offset(self, tmp_path: Path) -> None:
        el = ErrorLogger()
        log = tmp_path / "e.json"
        el.log_error(boom(), path=log, use_script_dir=False,
                     utc_offset_hours=1)
        stamp = json.loads(log.read_text())[0]["timestamp"]
        assert stamp.endswith("+01:00")

    def test_log_error_rejects_bad_arguments(self, tmp_path: Path) -> None:
        el = ErrorLogger()
        with pytest.raises(ValueError):
            el.log_error(boom(), path=tmp_path / "e.json",
                         use_script_dir=False, max_entries=0)
        with pytest.raises(ValueError):
            el.log_error(boom(), path=tmp_path / "e.json",
                         use_script_dir=False, utc_offset_hours=99)

    def test_corrupt_log_warns_and_recovers(self, tmp_path: Path) -> None:
        el = ErrorLogger()
        log = tmp_path / "e.json"
        log.write_text("{ this is not json")
        with pytest.warns(RuntimeWarning, match="Corrupted"):
            el.log_error(boom(), path=log, use_script_dir=False)
        assert len(json.loads(log.read_text())) == 1

    def test_non_list_log_warns_and_recovers(self, tmp_path: Path) -> None:
        el = ErrorLogger()
        log = tmp_path / "e.json"
        log.write_text('{"a": 1}')
        with pytest.warns(RuntimeWarning, match="not a JSON list"):
            el.log_error(boom(), path=log, use_script_dir=False)
        assert len(json.loads(log.read_text())) == 1

    def test_view_and_clear_use_the_same_file_as_log_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Default use_script_dir=True everywhere: what is written must be readable/clearable.
        import haashi.utility._paths as paths_mod

        monkeypatch.setattr(paths_mod, "detect_script_dir",
                            lambda *_a, **_k: tmp_path)
        el = ErrorLogger()
        saved = el.log_error(boom())
        assert saved == tmp_path / "logs" / "errors_log.json"
        assert len(el.view_error_entries()) == 1
        assert el.clear_errors(confirm=False) is True
        assert not saved.exists()

    def test_view_error_entries_limit_validation(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError):
            ErrorLogger().view_error_entries(
                path=tmp_path / "x.json", use_script_dir=False, limit=0)


# ---- ErrorLogger: clear_errors ------------------------------------------------

class TestErrorLoggerClear:
    def test_missing_file_returns_false(self, tmp_path: Path) -> None:
        assert ErrorLogger().clear_errors(
            tmp_path / "nope.json", False, confirm=False) is False

    def test_refuses_to_prompt_when_not_interactive(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        el = ErrorLogger()
        log = tmp_path / "e.json"
        el.log_error(boom(), path=log, use_script_dir=False)
        monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
        with pytest.raises(LoggingError):
            el.clear_errors(log, False)
        assert log.exists()

    @pytest.mark.parametrize(
        ("answer", "deleted"),
        [("y", True), ("YES", True), ("n", False), ("", False)],
    )
    def test_prompt(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str, deleted: bool
    ) -> None:
        el = ErrorLogger()
        log = tmp_path / "e.json"
        el.log_error(boom(), path=log, use_script_dir=False)
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
        monkeypatch.setattr("builtins.input", lambda _prompt="": answer)
        assert el.clear_errors(log, False) is deleted
        assert log.exists() is (not deleted)


# ---- ErrorLogger: log_dir -----------------------------------------------------

class TestErrorLoggerLogDir:
    def test_log_dir_receives_the_default_file(self, tmp_path: Path) -> None:
        el = ErrorLogger(log_dir=tmp_path / "svc")
        saved = el.log_error(boom())
        assert saved == tmp_path / "svc" / "errors_log.json"
        assert len(el.view_error_entries()) == 1
        assert el.clear_errors(confirm=False) is True

    def test_log_dir_wins_over_use_script_dir(self, tmp_path: Path) -> None:
        el = ErrorLogger(log_dir=tmp_path)
        saved = el.log_error(boom(), path="sub/e.json", use_script_dir=True)
        assert saved == tmp_path / "sub" / "e.json"

    def test_absolute_path_beats_log_dir(self, tmp_path: Path) -> None:
        target = tmp_path / "elsewhere" / "e.json"
        saved = ErrorLogger(log_dir=tmp_path /
                            "svc").log_error(boom(), path=target)
        assert saved == target and target.exists()
        assert not (tmp_path / "svc").exists()

    def test_log_dir_expands_user(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        assert ErrorLogger(log_dir="~/logs").log_dir == tmp_path / "logs"


# ---- JsonlErrorLogger: basics -------------------------------------------------

class TestJsonlErrorLogger:
    def test_default_file_and_entry_format(self, tmp_path: Path) -> None:
        el = JsonlErrorLogger(log_dir=tmp_path)
        saved = el.log_error(boom(), context="ctx", utc_offset_hours=1)
        assert saved == tmp_path / "errors_log.jsonl"
        entry = json.loads(saved.read_text().splitlines()[0])
        assert entry["type"] == "ValueError" and entry["context"] == "ctx"
        assert entry["timestamp"].endswith("+01:00")
        assert "boom" in entry["traceback"]

    def test_one_line_per_entry_even_with_newlines(self, tmp_path: Path) -> None:
        el = JsonlErrorLogger(log_dir=tmp_path)
        el.log_error(ValueError("line1\nline2"))
        lines = (tmp_path / "errors_log.jsonl").read_text().splitlines()
        assert len(lines) == 1
        assert json.loads(lines[0])["message"] == "line1\nline2"

    def test_absolute_path_beats_log_dir(self, tmp_path: Path) -> None:
        target = tmp_path / "elsewhere" / "e.jsonl"
        saved = JsonlErrorLogger(
            log_dir=tmp_path / "svc").log_error(boom(), path=target)
        assert saved == target and target.exists()
        assert not (tmp_path / "svc").exists()

    def test_bad_options_are_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError):
            JsonlErrorLogger(max_bytes=0)
        with pytest.raises(ValueError):
            JsonlErrorLogger(backups=-1)
        with pytest.raises(ValueError):
            JsonlErrorLogger(log_dir=tmp_path).view_error_entries(limit=0)

    def test_negative_lock_timeout_rejected(self) -> None:
        with pytest.raises(ValueError):
            JsonlErrorLogger(lock_timeout=-1)


# ---- JsonlErrorLogger: concurrency --------------------------------------------

class TestJsonlConcurrency:
    def test_many_processes_share_one_log_without_losing_entries(
        self, tmp_path: Path
    ) -> None:
        ctx = multiprocessing.get_context("spawn")
        procs = [ctx.Process(target=worker, args=(str(tmp_path), w, 40))
                 for w in range(4)]
        for p in procs:
            p.start()
        for p in procs:
            p.join(120)
            assert p.exitcode == 0

        entries = JsonlErrorLogger(
            log_dir=tmp_path).view_error_entries(limit=None)
        assert len(entries) == 160
        assert len(set(messages(list(entries)))) == 160

    def test_many_threads_lose_nothing(self, tmp_path: Path) -> None:
        el = JsonlErrorLogger(log_dir=tmp_path)

        def work(w: int) -> None:
            for i in range(25):
                el.log_error(ValueError(f"{w}-{i}"))

        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(el.view_error_entries(limit=None)) == 200


# ---- JsonlErrorLogger: rotation and clearing ----------------------------------

class TestJsonlRotation:
    def test_rotates_by_size_and_keeps_newest(self, tmp_path: Path) -> None:
        el = JsonlErrorLogger(log_dir=tmp_path, max_bytes=1500, backups=2)
        for i in range(60):
            el.log_error(ValueError(f"e{i}"))

        names = sorted(p.name for p in tmp_path.iterdir()
                       if not p.name.endswith(".lock"))
        assert names == ["errors_log.jsonl",
                         "errors_log.jsonl.1", "errors_log.jsonl.2"]
        entries = el.view_error_entries(limit=None)
        assert messages(list(entries))[-1] == "e59"
        assert len(entries) < 60

    def test_zero_backups_discards_on_rotation(self, tmp_path: Path) -> None:
        el = JsonlErrorLogger(log_dir=tmp_path, max_bytes=600, backups=0)
        for i in range(20):
            el.log_error(ValueError(f"e{i}"))
        names = sorted(p.name for p in tmp_path.iterdir()
                       if not p.name.endswith(".lock"))
        assert names == ["errors_log.jsonl"]

    def test_clear_removes_backups_too(self, tmp_path: Path) -> None:
        el = JsonlErrorLogger(log_dir=tmp_path, max_bytes=600, backups=2)
        for i in range(20):
            el.log_error(ValueError(f"e{i}"))
        assert el.clear_errors(confirm=False) is True
        assert el.view_error_entries(limit=None) == []
        assert el.clear_errors(confirm=False) is False


# ---- JsonlErrorLogger: reading ------------------------------------------------

class TestJsonlReading:
    def test_skips_a_torn_line(self, tmp_path: Path) -> None:
        el = JsonlErrorLogger(log_dir=tmp_path)
        el.log_error(ValueError("ok"))
        with open(tmp_path / "errors_log.jsonl", "a", encoding="utf-8") as f:
            f.write('{"torn": ')
        with pytest.warns(RuntimeWarning, match="unreadable"):
            assert len(el.view_error_entries()) == 1

    def test_viewing_a_missing_log_creates_nothing(self, tmp_path: Path) -> None:
        assert JsonlErrorLogger(
            log_dir=tmp_path / "nope").view_error_entries() == []
        assert not (tmp_path / "nope").exists()

    def test_view_limit_returns_the_newest_entries_across_backups(
        self, tmp_path: Path
    ) -> None:
        el = JsonlErrorLogger(log_dir=tmp_path, max_bytes=1500, backups=3)
        for i in range(80):
            el.log_error(ValueError(f"e{i}"))
        last = messages(list(el.view_error_entries(limit=5)))
        assert last == [f"e{i}" for i in range(75, 80)]
        everything = messages(list(el.view_error_entries(limit=None)))
        assert everything[-5:] == last and everything == sorted(
            everything, key=lambda m: int(m[1:]))

    def test_skipped_lines_do_not_count_toward_limit(self, tmp_path: Path) -> None:
        el = JsonlErrorLogger(log_dir=tmp_path)
        for i in range(3):
            el.log_error(ValueError(f"e{i}"))
        with open(tmp_path / "errors_log.jsonl", "a", encoding="utf-8") as f:
            f.write('{"torn": ')
        with pytest.warns(RuntimeWarning, match="unreadable"):
            assert messages(list(el.view_error_entries(limit=2))) == [
                "e1", "e2"]

    @pytest.mark.parametrize("chunk", [1, 3, 7, 64 * 1024])
    def test_reverse_line_reader_handles_chunk_boundaries(
        self, tmp_path: Path, chunk: int
    ) -> None:
        f = tmp_path / "x.jsonl"
        f.write_bytes("a\n\nbé\nccc\n".encode())  # blank line + multibyte char
        assert list(_iter_lines_reverse(f, chunk)) == [
            b"ccc", "bé".encode(), b"a"]


# ---- cross-process file lock --------------------------------------------------

class TestFileLock:
    def test_timeout_is_enforced(self, tmp_path: Path) -> None:
        target = tmp_path / "e.jsonl"
        with (
            file_lock(target),
            pytest.raises(LoggingError, match="Timed out"),
            file_lock(target, timeout=0.1),
        ):
            pass

    def test_is_released_after_use(self, tmp_path: Path) -> None:
        target = tmp_path / "e.jsonl"
        with file_lock(target):
            pass
        with file_lock(target, timeout=0.5):  # would raise if the first lock leaked
            pass
