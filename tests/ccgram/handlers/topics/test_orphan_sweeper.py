"""Orphan sweeper: promotion rules into the retired drain."""

from __future__ import annotations

from types import SimpleNamespace

from ccgram.handlers.topics.orphan_sweeper import sweep_orphan_topics
from ccgram.thread_router import ThreadRouter, TopicPause


def _router() -> ThreadRouter:
    return ThreadRouter(
        schedule_save=lambda: None,
        has_window_state=lambda _wid: False,
    )


def _entry(router, thread_id, last_seen, **kw):
    router.observe_topic(
        -1001, thread_id, name=f"t{thread_id}", source="message", now=last_seen
    )
    if kw:
        current = router.topic_ledger[f"-1001:{thread_id}"]
        from dataclasses import replace

        router.topic_ledger[current.key] = replace(current, **kw)


def _config(enabled=True, ttl=14.0, autodelete=True):
    return SimpleNamespace(
        orphan_ledger_enabled=enabled,
        orphan_ttl_days=ttl,
        autodelete_dead_topics=autodelete,
    )


def test_promotes_silent_unbound_orphans():
    import ccgram.handlers.topics.orphan_sweeper as mod

    router = _router()
    _entry(router, 42, last_seen=0.0)
    original = mod.config
    mod.config = _config()
    try:
        promoted = sweep_orphan_topics(router, now=10**7)
    finally:
        mod.config = original
    assert promoted == 1
    assert router.topic_ledger["-1001:42"].promoted_at is not None
    assert [t.thread_id for t in router.iter_retired_topics()] == [42]


def test_fresh_topics_are_left_alone():
    import ccgram.handlers.topics.orphan_sweeper as mod

    router = _router()
    _entry(router, 42, last_seen=10**7 - 100.0)
    mod.config = _config()
    try:
        assert sweep_orphan_topics(router, now=10**7) == 0
    finally:
        from ccgram.config import config

        mod.config = config


def test_bound_general_provisioned_and_paused_are_immune():
    import ccgram.handlers.topics.orphan_sweeper as mod

    router = _router()
    _entry(router, 1, last_seen=0.0)  # General
    _entry(router, 43, last_seen=0.0)  # will be bound
    _entry(router, 44, last_seen=0.0)  # provisioning claim
    _entry(router, 45, last_seen=0.0)  # paused
    router.chat_thread_bindings[(7, -1001, 43)] = "@win"
    router._topic_provisionings["c1"] = SimpleNamespace(
        claim_id="c1",
        user_id=7,
        chat_id=-1001,
        thread_id=44,
        target_id="@x",
        previous_target_id=None,
        kind="topic_for_target",
    )
    router.topic_pauses[(7, -1001, 45)] = TopicPause(
        user_id=7,
        chat_id=-1001,
        thread_id=45,
        window_id="@p",
        owner="owner",
        retry_at=0.0,
        revision="r1",
    )
    mod.config = _config()
    try:
        assert sweep_orphan_topics(router, now=10**7) == 0
    finally:
        from ccgram.config import config

        mod.config = config


def test_promoted_entries_are_not_promoted_twice():
    import ccgram.handlers.topics.orphan_sweeper as mod

    router = _router()
    _entry(router, 42, last_seen=0.0)
    mod.config = _config()
    try:
        assert sweep_orphan_topics(router, now=10**7) == 1
        assert sweep_orphan_topics(router, now=10**7) == 0
    finally:
        from ccgram.config import config

        mod.config = config


def test_disabled_flag_short_circuits():
    import ccgram.handlers.topics.orphan_sweeper as mod

    router = _router()
    _entry(router, 42, last_seen=0.0)
    mod.config = _config(enabled=False)
    try:
        assert sweep_orphan_topics(router, now=10**7) == 0
    finally:
        from ccgram.config import config

        mod.config = config


def test_autodelete_off_stops_promotion():
    import ccgram.handlers.topics.orphan_sweeper as mod

    router = _router()
    _entry(router, 42, last_seen=0.0)
    mod.config = _config(autodelete=False)
    try:
        assert sweep_orphan_topics(router, now=10**7) == 0
        assert router.topic_ledger["-1001:42"].promoted_at is None
    finally:
        from ccgram.config import config

        mod.config = config
