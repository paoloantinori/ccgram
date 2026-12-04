"""Orphan sweeper: promote stale ledger entries into the retired drain.

An orphan is a ledger topic with no binding, no provisioning claim, no
pause, not the General topic, silent longer than the configured TTL. The
sweeper never deletes anything itself: it records RetiredTopic records
(reason ``orphan_ledger``) and the existing retired-topics drain performs
the paced, guarded deletion.
"""

from __future__ import annotations

import time

import structlog

from ...config import config
from ...thread_router import ThreadRouter, thread_router

logger = structlog.get_logger()


def sweep_orphan_topics(
    router: ThreadRouter = thread_router,
    *,
    now: float | None = None,
    ttl_days: float | None = None,
    user_id: int | None = None,
) -> int:
    """Promote due orphans; returns how many entered the drain.

    Pure with respect to Telegram: the only effects are router state
    writes (retired records and ledger promotion stamps).
    """
    if not config.orphan_ledger_enabled:
        return 0
    if not config.autodelete_dead_topics:
        # The drain excludes this reason when autodelete is off; promoting
        # anyway would stamp entries permanently skipped by their own
        # promoted_at guard. One source of truth with the drain's gate.
        return 0
    stamp = time.time() if now is None else now
    ttl_s = (config.orphan_ttl_days if ttl_days is None else ttl_days) * 86400.0
    owner = user_id if user_id is not None else _SYSTEM_USER_ID
    bound = {
        (chat, tid) for _uid, chat, tid, _wid in router.iter_thread_bindings_with_chat()
    }
    claims = {
        (claim.chat_id, claim.thread_id) for claim in router.iter_topic_provisionings()
    }
    paused = {
        (pause.chat_id, pause.thread_id) for pause in router.topic_pauses.values()
    }
    promoted = 0
    for entry in list(router.topic_ledger.values()):
        if entry.promoted_at is not None:
            continue
        if entry.thread_id == 1:
            continue
        if stamp - entry.last_seen_at <= ttl_s:
            continue
        key = (entry.chat_id, entry.thread_id)
        if key in bound or key in claims or key in paused:
            continue
        router.retire_orphan_topic(owner, entry.chat_id, entry.thread_id)
        promoted += 1
    if promoted:
        logger.info(
            "Orphan sweeper promoted ledger topics to the deletion drain",
            promoted=promoted,
            ttl_days=ttl_s / 86400.0,
        )
    return promoted


_SYSTEM_USER_ID = 0
"""Attribution sentinel for system-initiated retirement records: no real
user caused them, and deletion rides the bot's admin rights regardless."""
