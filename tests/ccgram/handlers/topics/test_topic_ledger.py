"""Topic ledger: observation, learning, and promotion withdrawal.

The ledger decouples the set of known topics from the set of bound topics
(the Bot API cannot enumerate a chat's topics). These tests pin the router
APIs and the service-message handler without any Telegram traffic.
"""

from __future__ import annotations

from types import SimpleNamespace

from ccgram.handlers.topics.topic_ledger_handler import observe_topic_ledger
from ccgram.thread_router import ThreadRouter


def _router() -> ThreadRouter:
    return ThreadRouter(
        schedule_save=lambda: None,
        has_window_state=lambda _wid: False,
    )


def _message(**fields):
    base = dict(
        message_id=500,
        message_thread_id=None,
        chat=SimpleNamespace(id=-1001, type="supergroup"),
        forum_topic_created=None,
        forum_topic_edited=None,
        forum_topic_closed=None,
        forum_topic_reopened=None,
    )
    base.update(fields)
    return SimpleNamespace(**base)


def _update_plus_ctx(message):
    return SimpleNamespace(message=message), SimpleNamespace()


class TestRouterLedgerApi:
    def test_observe_upserts_and_refreshes(self):
        router = _router()
        router.observe_topic(-1001, 42, name="prova", source="service", now=100.0)
        entry = router.topic_ledger["-1001:42"]
        assert (entry.name, entry.source, entry.created_at, entry.last_seen_at) == (
            "prova",
            "service",
            100.0,
            100.0,
        )
        router.observe_topic(-1001, 42, source="message", now=200.0)
        entry = router.topic_ledger["-1001:42"]
        assert entry.name == "prova"
        assert entry.last_seen_at == 200.0
        assert entry.created_at == 100.0

    def test_general_topic_is_immune(self):
        router = _router()
        router.observe_topic(-1001, 1, name="General", source="service")
        assert router.topic_ledger == {}

    def test_serialization_roundtrip_drops_invalid_rows(self):
        router = _router()
        router.observe_topic(-1001, 42, name="a", source="create", now=1.0)
        router.observe_topic(-1001, 43, name="b", source="message", now=2.0)
        data = router.to_dict()
        rebuilt = _router()
        rebuilt.from_dict(
            {**data, "topic_ledger": {**data["topic_ledger"], "bad": {"no": "rows"}}}
        )
        assert set(rebuilt.topic_ledger) == {"-1001:42", "-1001:43"}
        assert rebuilt.topic_ledger["-1001:42"].name == "a"

    def test_activity_withdraws_promotion(self):
        router = _router()
        router.observe_topic(-1001, 42, name="a", source="create", now=1.0)
        router.retire_orphan_topic(7, -1001, 42)
        assert router.topic_ledger["-1001:42"].promoted_at is not None
        assert any(t.reason == "orphan_ledger" for t in router.iter_retired_topics())
        # The topic comes back to life: the pending deletion is withdrawn.
        router.observe_topic(-1001, 42, source="message", now=99.0)
        assert router.topic_ledger["-1001:42"].promoted_at is None
        assert not any(
            t.reason == "orphan_ledger" for t in router.iter_retired_topics()
        )

    def test_discard_retired_drops_ledger_entry(self):
        router = _router()
        router.observe_topic(-1001, 42, name="a", source="create", now=1.0)
        router.retire_orphan_topic(7, -1001, 42)
        record = next(
            t for t in router.iter_retired_topics() if t.reason == "orphan_ledger"
        )
        assert router.discard_retired_topic(record) is True
        assert "-1001:42" not in router.topic_ledger


class TestLedgerHandler:
    async def test_service_created_uses_message_id(self, monkeypatch):
        router = _router()
        monkeypatch.setattr(
            "ccgram.handlers.topics.topic_ledger_handler.thread_router", router
        )
        monkeypatch.setattr(
            "ccgram.handlers.topics.topic_ledger_handler.config",
            SimpleNamespace(orphan_ledger_enabled=True),
        )
        created = SimpleNamespace(name="nuovo")
        update, context = _update_plus_ctx(
            _message(message_id=777, forum_topic_created=created)
        )
        await observe_topic_ledger(update, context)
        entry = router.topic_ledger["-1001:777"]
        assert entry.source == "service"
        assert entry.name == "nuovo"

    async def test_ordinary_message_learns_thread(self, monkeypatch):
        router = _router()
        monkeypatch.setattr(
            "ccgram.handlers.topics.topic_ledger_handler.thread_router", router
        )
        monkeypatch.setattr(
            "ccgram.handlers.topics.topic_ledger_handler.config",
            SimpleNamespace(orphan_ledger_enabled=True),
        )
        update, context = _update_plus_ctx(
            _message(message_thread_id=555, message_id=556)
        )
        await observe_topic_ledger(update, context)
        assert router.topic_ledger["-1001:555"].source == "message"

    async def test_general_message_is_ignored(self, monkeypatch):
        router = _router()
        monkeypatch.setattr(
            "ccgram.handlers.topics.topic_ledger_handler.thread_router", router
        )
        monkeypatch.setattr(
            "ccgram.handlers.topics.topic_ledger_handler.config",
            SimpleNamespace(orphan_ledger_enabled=True),
        )
        update, context = _update_plus_ctx(_message(message_id=900))
        await observe_topic_ledger(update, context)
        assert router.topic_ledger == {}

    async def test_disabled_flag_skips_all(self, monkeypatch):
        router = _router()
        monkeypatch.setattr(
            "ccgram.handlers.topics.topic_ledger_handler.thread_router", router
        )
        monkeypatch.setattr(
            "ccgram.handlers.topics.topic_ledger_handler.config",
            SimpleNamespace(orphan_ledger_enabled=False),
        )
        update, context = _update_plus_ctx(
            _message(message_thread_id=555, message_id=556)
        )
        await observe_topic_ledger(update, context)
        assert router.topic_ledger == {}


def test_refresh_path_is_throttled():
    router = _router()
    router.observe_topic(-1001, 42, name="a", source="create", now=100.0)
    # Same-minute refresh: no write, no new entry object.
    before = router.topic_ledger["-1001:42"]
    router.observe_topic(-1001, 42, source="message", now=130.0)
    assert router.topic_ledger["-1001:42"] is before
    # Past the window: the refresh lands.
    router.observe_topic(-1001, 42, source="message", now=200.0)
    assert router.topic_ledger["-1001:42"].last_seen_at == 200.0


def test_rebinding_clears_the_promotion_stamp():
    router = _router()
    router.observe_topic(-1001, 42, name="a", source="create", now=1.0)
    router.retire_orphan_topic(0, -1001, 42)
    assert router.topic_ledger["-1001:42"].promoted_at is not None
    # The topic is bound again by any user: the drain record is restored
    # away and the stamp must go with it.
    router.bind_thread(7, 42, "@w", chat_id=-1001)
    assert router.topic_ledger["-1001:42"].promoted_at is None


async def test_private_chat_topics_are_not_learned(monkeypatch):
    from ccgram.handlers.topics.topic_ledger_handler import observe_topic_ledger

    router = _router()
    monkeypatch.setattr(
        "ccgram.handlers.topics.topic_ledger_handler.thread_router", router
    )
    monkeypatch.setattr(
        "ccgram.handlers.topics.topic_ledger_handler.config",
        SimpleNamespace(orphan_ledger_enabled=True),
    )
    update = SimpleNamespace(
        message=SimpleNamespace(
            message_id=9,
            message_thread_id=31,
            chat=SimpleNamespace(id=90001, type="private"),
        )
    )
    await observe_topic_ledger(update, SimpleNamespace())
    assert router.topic_ledger == {}
