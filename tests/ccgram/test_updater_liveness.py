"""Tests for the updater-liveness early warning (task-75)."""

import time
from unittest.mock import patch

import pytest

from ccgram import config as config_module
from ccgram.handlers.polling import updater_liveness
from ccgram.handlers.polling.updater_liveness import check_updater_liveness
from ccgram.poll_liveness import (
    record_poll_activity,
    record_poll_success,
    reset_for_testing,
)


@pytest.fixture(autouse=True)
def _fresh_liveness():
    reset_for_testing()
    updater_liveness.reset_for_testing()
    yield
    reset_for_testing()
    updater_liveness.reset_for_testing()


def _set_stall_threshold(monkeypatch: pytest.MonkeyPatch, value: float) -> None:
    monkeypatch.setattr(config_module.config, "updater_liveness_stall_s", value)


def _stall_lines(mock_logger) -> list:
    return [
        c
        for c in mock_logger.warning.call_args_list
        if c.args and "getUpdates cycle" in c.args[0]
    ]


async def test_no_warning_before_any_cycle(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_stall_threshold(monkeypatch, 120.0)
    with patch("ccgram.handlers.polling.updater_liveness.logger") as mock_logger:
        check_updater_liveness()

    assert _stall_lines(mock_logger) == []


async def test_warns_once_when_both_clocks_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_stall_threshold(monkeypatch, 1e-06)
    record_poll_activity()
    record_poll_success()
    time.sleep(0.01)
    with patch("ccgram.handlers.polling.updater_liveness.logger") as mock_logger:
        check_updater_liveness()
        check_updater_liveness()
        check_updater_liveness()

    lines = _stall_lines(mock_logger)
    assert len(lines) == 1
    assert lines[0].args[1] >= 0


async def test_reports_a_new_stall_after_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 50ms leaves room for a fresh stamp to read as healthy within the
    # same check call, while the sleeps read as stalled.
    _set_stall_threshold(monkeypatch, 0.05)
    record_poll_activity()
    record_poll_success()
    time.sleep(0.06)
    with patch("ccgram.handlers.polling.updater_liveness.logger") as mock_logger:
        check_updater_liveness()
        record_poll_activity()
        record_poll_success()
        check_updater_liveness()
        time.sleep(0.06)
        check_updater_liveness()

    assert len(_stall_lines(mock_logger)) == 2


async def test_failing_cycle_activity_suppresses_the_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A healthy retry loop during an outage cycles constantly; the reset
    warnings already cover it, so liveness must stay quiet."""
    _set_stall_threshold(monkeypatch, 120.0)
    record_poll_success()
    time.sleep(0.01)
    record_poll_activity()
    with patch("ccgram.handlers.polling.updater_liveness.logger") as mock_logger:
        check_updater_liveness()

    assert _stall_lines(mock_logger) == []


async def test_disabled_threshold_never_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_stall_threshold(monkeypatch, 0.0)
    record_poll_activity()
    record_poll_success()
    time.sleep(0.01)
    with patch("ccgram.handlers.polling.updater_liveness.logger") as mock_logger:
        check_updater_liveness()

    assert _stall_lines(mock_logger) == []
