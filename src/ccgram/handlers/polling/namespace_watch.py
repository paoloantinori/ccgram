"""One-shot operator alarm for bindings foreign to the active backend.

After a backend flip (herdr -> hc), topics still bound to the previous
backend's window ids are mute in both directions while the bridge stays
perfectly silent about it (TASK-73): the watermark never resolves, so
delivery-watch skips the gap before measuring, and outbound sends answer
"try again in a moment" for a condition retrying cannot fix. This watch
is the missing signal: on the topic-check gate it enumerates bound
window ids the active backend provably does not own, journals one
WARNING, and posts ONE notice per chat, latched on the set of foreign
ids so a stable flip state alerts exactly once. The notice goes through
the direct interactive path, never the delivery queue, for the same
reason as the delivery-wedge alarm: the queue rides the very machinery
the flip has silenced.
"""

import asyncio

import structlog

from ...multiplexer.reconciliation import backend_display_name, is_foreign_window_id
from ...session_query import iter_bound_topics
from ...telegram_client import TelegramClient
from ..messaging_pipeline.message_sender import safe_send

logger = structlog.get_logger()

MIGRATION_GUIDANCE = (
    "{subject} {verb} mute until the bridge runs that backend again or "
    "the binding is migrated: archive with /unbind, then bind a live "
    "session. Retrying sends will not help."
)


def migration_guidance(subject: str, verb: str) -> str:
    """The shared TASK-73 guidance, so every surface says the same thing.

    The topic-level reply and the chat-level notice describe one
    condition; one formatter keeps them from drifting apart.
    """
    return MIGRATION_GUIDANCE.format(subject=subject, verb=verb)


NOTICE_TEXT = (
    "⚠ This chat has {count} topic {noun} pointing at window ids that "
    "this bridge's backend ({backend}) does not recognize. {guidance}"
)


def _format_notice(count: int, backend: str) -> str:
    singular = count == 1
    return NOTICE_TEXT.format(
        count=count,
        noun="binding" if singular else "bindings",
        backend=backend,
        guidance=migration_guidance(
            "That topic" if singular else "Those topics",
            "stays" if singular else "stay",
        ),
    )


# chat_id -> the foreign-id set the chat was last notified about. A chat is
# re-notified only when its set changes; chats that go fully coherent (or a
# fully coherent pass) clear the latch so a later recurrence alarms again.
_notified: dict[int, frozenset[str]] = {}
# The global foreign-id set the last pass journaled about: a stable flip
# state warns once, not once per gate tick.
_last_state: frozenset[str] | None = None
_notice_tasks: set[asyncio.Task[None]] = set()


def reset_for_testing() -> None:
    global _last_state
    _notified.clear()
    _last_state = None
    _notice_tasks.clear()


def _foreign_bindings_by_chat() -> dict[int, tuple[frozenset[str], int, int]]:
    """chat_id -> (foreign window ids, topic count, a representative thread).

    The id set is the latch state; the count is what the notice reports,
    and counts topics rather than ids because several topics can share a
    window. The representative thread carries the notice: the alarm is
    one per chat, but General can be archived or unpostable, while the
    affected topic always exists. Topics whose chat mapping is unresolved
    carry no notification target; the journal WARNING is their only
    signal, so they are skipped here rather than counted against a chat
    we cannot message.
    """
    ids_by_chat: dict[int, set[str]] = {}
    threads_by_chat: dict[int, set[int]] = {}
    for _user_id, chat_id, thread_id, window_id in iter_bound_topics():
        if chat_id is None or not is_foreign_window_id(window_id):
            continue
        ids_by_chat.setdefault(chat_id, set()).add(window_id)
        threads_by_chat.setdefault(chat_id, set()).add(thread_id)
    return {
        chat: (frozenset(ids), len(threads_by_chat[chat]), min(threads_by_chat[chat]))
        for chat, ids in ids_by_chat.items()
    }


async def check_foreign_namespace_bindings(client: TelegramClient) -> None:
    """Gate entry: warn once per state, notify once per chat per state.

    Never raises: this rides the same gate as delivery-watch, orphan
    recovery and updater liveness, and a failure here must not skip them.
    """
    try:
        await _check(client)
    except Exception:
        logger.exception("foreign-namespace watch failed; will retry next pass")


async def _check(client: TelegramClient) -> None:
    global _last_state
    foreign = _foreign_bindings_by_chat()
    state = frozenset(
        window_id for ids, _topics, _thread in foreign.values() for window_id in ids
    )
    if not foreign:
        if _notified:
            logger.info("foreign namespace bindings cleared")
        _notified.clear()
        _last_state = None
        return

    if state != _last_state:
        total_topics = sum(topics for _ids, topics, _thread in foreign.values())
        logger.warning(
            "foreign namespace bindings",
            topics=total_topics,
            chats=len(foreign),
            example=min(state),
        )
        _last_state = state

    # A chat whose bindings all resolved drops its latch too, not only on
    # a fully coherent pass: the forget mirrors DeliveryGapWatch.forget.
    for stale_chat in [chat for chat in _notified if chat not in foreign]:
        _notified.pop(stale_chat)

    backend = backend_display_name()
    for chat_id, (ids, topics, thread_id) in foreign.items():
        if _notified.get(chat_id) == ids:
            continue
        _notified[chat_id] = ids
        _spawn_notice(client, chat_id, thread_id, ids, _format_notice(topics, backend))


def _spawn_notice(
    client: TelegramClient,
    chat_id: int,
    thread_id: int,
    ids: frozenset[str],
    text: str,
) -> None:
    """Fire-and-forget one direct notice, one-shot per latch state.

    The send is decoupled from the poll loop so a flood-retried Telegram
    call can never stall a cycle; the set only holds strong references.
    """
    task = asyncio.create_task(_send_notice(client, chat_id, thread_id, ids, text))
    _notice_tasks.add(task)
    task.add_done_callback(_notice_tasks.discard)


async def _send_notice(
    client: TelegramClient,
    chat_id: int,
    thread_id: int,
    ids: frozenset[str],
    text: str,
) -> None:
    try:
        # Direct send, never the delivery queue (see module docstring).
        # safe_send returns None on non-rate-limit Telegram failures, so a
        # None answer is also a failed notice and must retry next pass.
        sent = await safe_send(client, chat_id, text, message_thread_id=thread_id)
        if sent is None:
            raise RuntimeError("namespace notice send returned None")
    except Exception:
        logger.exception(
            "foreign-namespace notice send failed; will retry next pass",
            chat_id=chat_id,
        )
        # Pop only the latch state this send was spawned for: a later pass
        # may have latched a changed set while this task was still in
        # flight, and that newer state must keep its own notice.
        if _notified.get(chat_id) == ids:
            _notified.pop(chat_id, None)
