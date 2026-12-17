"""Level parsing and the LOG_LEVEL environment variable."""

from __future__ import annotations

import logging

import pytest

from haashi.utility import LoggingError
from haashi.utility._levels import parse_level, resolve_level


class TestParseLevel:
    @pytest.mark.parametrize(
        ("given", "expected"),
        [(logging.INFO, 20), ("info", 20), ("INFO", 20), (" Warn ", 30), ("15", 15),
         ("fatal", 50), ("notset", 0)],
    )
    def test_accepts_numbers_and_names(self, given: int | str, expected: int) -> None:
        assert parse_level(given) == expected

    @pytest.mark.parametrize("bad", ["loud", "", "-5", "2.5"])
    def test_rejects_anything_else(self, bad: str) -> None:
        with pytest.raises(LoggingError, match="level must be a level name"):
            parse_level(bad)


class TestResolveLevel:
    def test_explicit_level_wins_over_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LOG_LEVEL", "DEBUG")
        assert resolve_level("error") == logging.ERROR

    def test_env_is_used_when_no_level(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LOG_LEVEL", "debug")
        assert resolve_level(None) == logging.DEBUG

    @pytest.mark.parametrize("value", [None, "", "  "])
    def test_default_is_warning(
        self, value: str | None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        if value is None:
            monkeypatch.delenv("LOG_LEVEL", raising=False)
        else:
            monkeypatch.setenv("LOG_LEVEL", value)
        assert resolve_level(None) == logging.WARNING

    def test_bad_env_value_names_the_variable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LOG_LEVEL", "chatty")
        with pytest.raises(LoggingError, match=r"\$LOG_LEVEL"):
            resolve_level(None)
