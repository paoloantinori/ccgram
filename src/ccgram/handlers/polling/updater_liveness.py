"""Updater-liveness early warning for the Telegram poll lane.

Task-75 (2026-12-11): the PTB updater wedged silently after a timeout
storm and no watchdog could see it. This check rides the 60s periodic
gate and emits one structured warning per stall, in both clocks stale
form: no completed getUpdates cycle AND no successful one for longer
than ``config.updater_liveness_stall_s``. ``ccgram-watchdog.sh`` in
cc-config keys on the message text.
"""

import structlog

from ...config import config
from ...poll_liveness import seconds_since_poll_activity, seconds_since_poll_success

logger = structlog.get_logger()

_stall_reported = False


def check_updater_liveness() -> None:
    """Warn once per stall when the updater has not cycled for the threshold."""
    global _stall_reported
    stall_s = config.updater_liveness_stall_s
    if stall_s <= 0:
        return
    activity_age = seconds_since_poll_activity()
    success_age = seconds_since_poll_success()
    if activity_age is None and success_age is None:
        # No cycle ever completed; bootstrap logging covers startup failures.
        return
    stalled = (activity_age is None or activity_age >= stall_s) and (
        success_age is None or success_age >= stall_s
    )
    if not stalled:
        _stall_reported = False
        return
    if _stall_reported:
        return
    _stall_reported = True
    age = activity_age if activity_age is not None else success_age
    assert age is not None  # both-None returned above
    logger.warning(
        "telegram updater liveness: stalled %ds without getUpdates cycle",
        int(age),
    )


def reset_for_testing() -> None:
    global _stall_reported
    _stall_reported = False
