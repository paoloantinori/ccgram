"""Periodic task orchestration for the polling subsystem.

Orchestrates time-gated tasks within the poll loop: topic lifecycle management,
live view ticking, and state pruning.

Key components:
  - run_periodic_tasks: time-gated live view tick and topic check
  - run_lifecycle_tasks: per-tick unbound window management
"""

import time
from typing import TYPE_CHECKING

import structlog

from ...config import config
from ..topic_pause import reconcile_topic_pauses
from ...topic_selection import recover_topic_selections
from ...telegram_client import TelegramClient
from ...utils import log_throttle_sweep
from ...session_protocol.telegram import TelegramSessionAdapter
from ..live.live_view import tick_live_views
from .delivery_watch import check_delivery_wedges
from .namespace_watch import check_foreign_namespace_bindings
from .orphan_watch import check_orphan_bindings
from .updater_liveness import check_updater_liveness
from ..topics.topic_deletion import cleanup_retired_topics
from ..topics.topic_provisioning_recovery import recover_topic_provisioning
from ..topics.topic_lifecycle import (
    check_unbound_window_ttl,
    probe_topic_existence,
    prune_stale_state,
)

if TYPE_CHECKING:
    from ...multiplexer.base import WindowRef as TmuxWindow

# Orphan promotion pass cadence (the drain still runs every gate).
_ORPHAN_SWEEP_INTERVAL_S = 3600.0

logger = structlog.get_logger()

# ── Timing constants ──────────────────────────────────────────────────────

TOPIC_CHECK_INTERVAL = 60.0  # seconds


# ── Orchestration ──────────────────────────────────────────────────────────


async def run_periodic_tasks(
    client: TelegramClient,
    all_windows: list["TmuxWindow"],
    timers: dict[str, float],
    adapter: TelegramSessionAdapter,
) -> None:
    """Run time-gated periodic tasks (topic check, live view)."""
    await reconcile_topic_pauses(client, all_windows)
    now = time.monotonic()

    if now - timers["live_view"] >= config.live_view_interval:
        timers["live_view"] = now
        await tick_live_views(client)

    if now - timers["topic_check"] >= TOPIC_CHECK_INTERVAL:
        timers["topic_check"] = now
        await recover_topic_selections()
        recovery = await recover_topic_provisioning(client, adapter=adapter)
        await prune_stale_state(all_windows)
        if not recovery.get("rate_limited"):
            await probe_topic_existence(client, adapter)
            # The drain retries failed deletions from ANY retire path
            # (explicit unbind --delete, failed provisioning, system
            # replacement), not only dead-session retention. With the
            # knob off it still skips records the AUTOMATIC dead-session
            # path left behind (reason dead_session): the operator
            # turned that deletion off, and those topics stay.
            await cleanup_retired_topics(
                client,
                exclude_reasons=(
                    None
                    if config.autodelete_dead_topics
                    else frozenset({"dead_session", "orphan_ledger"})
                ),
            )
            # Hourly orphan promotion, right after the drain so freshly
            # promoted orphans are picked up on the next cycle.
            now = time.monotonic()
            if now - timers.get("orphan_sweep", 0.0) >= _ORPHAN_SWEEP_INTERVAL_S:
                timers["orphan_sweep"] = now
                # Lazy: the sweeper pulls the topics package at call time.
                from ..topics.orphan_sweeper import sweep_orphan_topics

                sweep_orphan_topics()
        log_throttle_sweep()
        # Late in the block so a raise here cannot skip the peers.
        await check_delivery_wedges(client)
        # Task-73: after a backend flip the previous backend's topics are
        # mute and the bridge says nothing; this is the signal that names
        # them. It swallows its own errors so the peers below still run.
        await check_foreign_namespace_bindings(client)
        # Truly last: the orphan pass guards its own per-window errors, so
        # a raise inside it cannot skip anything that still owes a run.
        await check_orphan_bindings(client, all_windows)
        # Task-75: the updater can wedge with no log at all; this gate runs
        # on the monitor side, which survives an updater wedge, so it is the
        # only in-process witness able to raise the alarm. Kept after every
        # peer so a raise here cannot skip any of them either.
        check_updater_liveness()


async def run_lifecycle_tasks(
    _client: TelegramClient,
    all_windows: list["TmuxWindow"],
    adapter: TelegramSessionAdapter,
) -> None:
    """Run per-tick unbound window TTL management."""
    await check_unbound_window_ttl(all_windows, adapter=adapter)
