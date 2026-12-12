"""Poll-lane liveness clocks for the Telegram updater.

Task-75 (2026-12-11): the PTB polling loop can wedge with no log line at
all (a silent RetryAfter sleep was the incident's terminal state), so the
poll lane stamps two monotonic clocks per cycle: activity (a getUpdates
request finished, success or failure) and success (a getUpdates request
returned updates). The periodic liveness check warns only when both clocks
age past the stall threshold, which distinguishes a wedged updater (no
cycles at all) from a healthy retry loop during an outage (failing cycles
keep activity fresh and already log reset warnings).

These clocks live core-side, not next to the checker in
handlers/polling/, because telegram_request.py stamps them and must not
import handlers.
"""

import time

_last_activity_monotonic: float | None = None
_last_success_monotonic: float | None = None


def record_poll_activity() -> None:
    """Stamp that a getUpdates cycle completed, success or failure."""
    global _last_activity_monotonic
    _last_activity_monotonic = time.monotonic()


def record_poll_success() -> None:
    """Stamp that a getUpdates cycle returned updates."""
    global _last_success_monotonic
    _last_success_monotonic = time.monotonic()


def seconds_since_poll_activity() -> float | None:
    """Seconds since the last completed getUpdates cycle; None before the first."""
    if _last_activity_monotonic is None:
        return None
    return time.monotonic() - _last_activity_monotonic


def seconds_since_poll_success() -> float | None:
    """Seconds since the last successful getUpdates; None before the first."""
    if _last_success_monotonic is None:
        return None
    return time.monotonic() - _last_success_monotonic


def reset_for_testing() -> None:
    global _last_activity_monotonic, _last_success_monotonic
    _last_activity_monotonic = None
    _last_success_monotonic = None
