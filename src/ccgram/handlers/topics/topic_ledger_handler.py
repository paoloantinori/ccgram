"""Passive topic ledger: observe forum topic lifecycle and traffic.

The Bot API cannot enumerate a chat's topics, so the set of known topics
must be built by observation: an admin bot receives every message in the
forum, including the service messages that mark topic creation and edits,
and every ordinary message carries the id of the topic it belongs to.
This handler only writes ledger state; it never sends anything and never
blocks later handler groups, so the session-creation flow is untouched.
"""

from __future__ import annotations

import structlog
from telegram import Update

from ...config import config
from ...thread_router import thread_router
from ..callback_helpers import get_thread_id

logger = structlog.get_logger()


async def observe_topic_ledger(update: Update, _context: object) -> None:
    """Ledger upsert for one update; featherweight on purpose (hot path).

    PTB calls handlers as (update, context); the two-arg signature is not
    optional (a one-arg callback raises TypeError per message in prod and
    the ledger silently learns nothing).
    """
    if not config.orphan_ledger_enabled:
        return
    message = update.message
    if message is None or message.chat is None:
        return
    chat = message.chat
    if getattr(chat, "type", None) != "supergroup":
        # Forum topics live in forum supergroups only. This gate also keeps
        # private-topic DMs out: their ids would become drain records that
        # retry a supergroup-only deletion forever.
        return
    chat_id = chat.id
    created = message.forum_topic_created
    if created is not None:
        # Creation carries its own id (the root message id); bots get no
        # update for topics the bridge itself created, so this and the
        # create-time capture in topic_orchestration are the only nets for
        # those.
        thread_router.observe_topic(
            chat_id,
            message.message_id,
            name=created.name,
            source="service",
        )
        # Rollout canary for the task-68 DoD: a topic created from the
        # phone must produce exactly this line.
        logger.info(
            "Topic ledger learned forum_topic_created",
            chat_id=chat_id,
            thread_id=message.message_id,
            name=created.name,
        )
        return
    edited = message.forum_topic_edited
    if edited is not None and message.message_thread_id is not None:
        thread_router.observe_topic(
            chat_id,
            message.message_thread_id,
            name=edited.name,
            source="service",
        )
        return
    # Learn-on-observation net: an unknown topic seen through its own
    # traffic (including close/reopen service messages) enters the ledger;
    # a known one stays fresh (the TTL can never reap a topic that is
    # still used, from any client). get_thread_id already excludes
    # General; private chats cannot reach here (the gate above).
    thread_id = get_thread_id(update)
    if thread_id is not None:
        thread_router.observe_topic(chat_id, thread_id, source="message")
