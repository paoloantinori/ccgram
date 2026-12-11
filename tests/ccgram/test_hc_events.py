"""hc event-stream translation and acknowledgement regressions."""

from __future__ import annotations

import asyncio
import contextlib
import json
from unittest.mock import MagicMock, patch

import pytest

from ccgram.multiplexer.hc_events import (
    HC_SUBSCRIBED,
    is_hc_subscribed_sentinel,
    open_event_stream,
    status_from_record,
    translate_event,
)


class _LineReader:
    """Reader whose ``readline`` serves canned lines, then idles like a socket."""

    def __init__(self, *lines: bytes) -> None:
        self._lines = list(lines)

    async def readline(self) -> bytes:
        if self._lines:
            return self._lines.pop(0)
        await asyncio.sleep(3600)
        raise AssertionError("unreachable")


async def _noop(*_args: object) -> None:
    return None


def _writer() -> MagicMock:
    writer = MagicMock()
    writer.drain = _noop
    writer.wait_closed = _noop
    return writer


def _connected(reader: _LineReader, writer: MagicMock):
    async def connect(_path: str, limit: int = 0):
        return reader, writer

    return connect


@contextlib.contextmanager
def _patched_connection(reader: _LineReader, writer: MagicMock):
    """Scope the connect mock tightly.

    The patch target is the stdlib asyncio module attribute, shared by every
    later socket test in the session, so a leaked patcher would hand them all
    this canned reader instead of their own unix sockets.
    """
    with patch(
        "ccgram.multiplexer.hc_events.asyncio.open_unix_connection",
        new=_connected(reader, writer),
    ):
        yield


def _ack(seq: int, terminals: list | None = None) -> bytes:
    result: dict = {"seq": seq, "terminals": terminals or []}
    return (json.dumps({"id": "ccgram-hc-events", "result": result}) + "\n").encode()


def _event(kind: str, terminal: str, seq: int, data: dict | None = None) -> bytes:
    params: dict = {"type": kind, "terminal": terminal, "seq": seq}
    if data is not None:
        params["data"] = data
    return (
        json.dumps({"jsonrpc": "2.0", "method": "event", "params": params}) + "\n"
    ).encode()


def _heartbeat(seq: int) -> bytes:
    return (
        json.dumps({"jsonrpc": "2.0", "method": "heartbeat", "params": {"seq": seq}})
        + "\n"
    ).encode()


async def test_rejected_ack_never_yields_a_sentinel() -> None:
    reader = _LineReader(b'{"error":{"message":"no"}}\n')
    writer = _writer()
    with _patched_connection(reader, writer):
        stream = open_event_stream("/tmp/hc.sock")
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
    writer.close.assert_called_once()


async def test_ack_without_seq_never_yields_a_sentinel() -> None:
    reader = _LineReader(b'{"result":{"terminals":[]}}\n')
    writer = _writer()
    with _patched_connection(reader, writer):
        stream = open_event_stream("/tmp/hc.sock")
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
    writer.close.assert_called_once()


async def test_validated_ack_yields_sentinel_then_seq_filtered_events() -> None:
    reader = _LineReader(
        _ack(13, [{"address": "t1"}]),
        _heartbeat(14),
        b"not json\n",
        _event("status", "t1", 14, {"state": "working"}),
        _event("status", "t1", 14, {"state": "working"}),
        _event("status", "t1", 15, {"state": "idle"}),
    )
    writer = _writer()
    with _patched_connection(reader, writer):
        stream = open_event_stream("/tmp/hc.sock")
        first = await anext(stream)
        assert first is HC_SUBSCRIBED
        assert is_hc_subscribed_sentinel(first)
        second = await anext(stream)
        third = await anext(stream)
        await stream.aclose()
    assert second == {
        "type": "status",
        "terminal": "t1",
        "seq": 14,
        "data": {"state": "working"},
    }
    assert third["seq"] == 15
    writer.close.assert_called_once()


async def test_missed_notification_reprimes_and_raises_the_floor() -> None:
    reader = _LineReader(
        _ack(10),
        _event("missed", "t1", 20),
        _event("status", "t1", 15, {"state": "idle"}),
        _event("status", "t1", 21, {"state": "working"}),
    )
    writer = _writer()
    with _patched_connection(reader, writer):
        stream = open_event_stream("/tmp/hc.sock")
        await anext(stream)
        resentinel = await anext(stream)
        assert is_hc_subscribed_sentinel(resentinel)
        surviving = await anext(stream)
        await stream.aclose()
    assert surviving["seq"] == 21


async def test_raw_snapshot_line_reprimes_mid_stream() -> None:
    snapshot = json.dumps({"seq": 9, "terminals": []}) + "\n"
    reader = _LineReader(
        _ack(5),
        snapshot.encode(),
        _event("status", "t1", 7, {"state": "idle"}),
        _event("status", "t1", 10, {"state": "done"}),
    )
    writer = _writer()
    with _patched_connection(reader, writer):
        stream = open_event_stream("/tmp/hc.sock")
        await anext(stream)
        resentinel = await anext(stream)
        assert is_hc_subscribed_sentinel(resentinel)
        surviving = await anext(stream)
        await stream.aclose()
    assert surviving["seq"] == 10


async def test_closing_the_stream_closes_the_writer() -> None:
    reader = _LineReader(_ack(1))
    writer = _writer()
    with _patched_connection(reader, writer):
        stream = open_event_stream("/tmp/hc.sock")
        assert is_hc_subscribed_sentinel(await anext(stream))
        await stream.aclose()
    writer.close.assert_called_once()


def test_sentinel_key_is_distinct_from_herdr() -> None:
    assert "__subscribed__" not in HC_SUBSCRIBED
    assert HC_SUBSCRIBED == {"__hc_subscribed__": True}


# ── status_from_record (the single status decode) ──────────────────────


class TestStatusFromRecord:
    def test_verbatim_policy_passes_the_program_word(self) -> None:
        status = status_from_record({"state": "error"}, word_policy="verbatim")
        assert status is not None
        assert status.state == "error"
        assert status.custom_status == ""

    def test_verbatim_policy_keeps_unknown_words(self) -> None:
        # The cold path trusts the daemon's vocabulary; only the push path
        # collapses unknown words so the cache always learns.
        status = status_from_record({"state": "thinking"}, word_policy="verbatim")
        assert status is not None
        assert status.state == "thinking"

    def test_collapse_unknown_policy_folds_unrecognized_words(self) -> None:
        status = status_from_record(
            {"state": "thinking"}, word_policy="collapse-unknown"
        )
        assert status is not None
        assert status.state == "unknown"

    def test_blocked_dialog_kind_wins_over_the_message(self) -> None:
        status = status_from_record(
            {"state": "blocked", "kind": "auth", "msg": "token?"},
            word_policy="verbatim",
        )
        assert status is not None
        assert status.custom_status == "auth"

    def test_message_becomes_custom_status_otherwise(self) -> None:
        status = status_from_record(
            {"state": "working", "msg": " building "}, word_policy="verbatim"
        )
        assert status is not None
        assert status.custom_status == "building"

    def test_missing_or_non_string_state_is_none(self) -> None:
        for record in ({}, {"state": ""}, {"state": 7}, {"state": " "}):
            assert status_from_record(record, word_policy="verbatim") is None


# ── translate_event ────────────────────────────────────────────────────


def _translate(kind: str, terminal: str = "t1", data: dict | None = None):
    cache: dict[tuple[str, tuple[str, ...]], str] = {("t1", ("claude",)): "claude"}
    params: dict = {"type": kind, "terminal": terminal, "seq": 1}
    if data is not None:
        params["data"] = data
    return translate_event(params, frozenset({"t1"}), cache), cache


@pytest.mark.parametrize(
    "word", ["idle", "working", "done", "blocked", "error"]
)
def test_status_words_pass_through(word: str) -> None:
    events, _ = _translate("status", data={"state": word})
    assert len(events) == 1
    assert events[0].status is not None
    assert events[0].status.state == word


def test_status_unknown_word_becomes_unknown() -> None:
    events, _ = _translate("status", data={"state": "thinking"})
    assert events[0].status is not None
    assert events[0].status.state == "unknown"


def test_status_blocked_kind_becomes_custom_status() -> None:
    events, _ = _translate("status", data={"state": "blocked", "kind": "permission"})
    assert events[0].status is not None
    assert events[0].status.state == "blocked"
    assert events[0].status.custom_status == "permission"


def test_status_msg_falls_back_into_custom_status() -> None:
    events, _ = _translate("status", data={"state": "working", "msg": "building"})
    assert events[0].status is not None
    assert events[0].status.custom_status == "building"


def test_status_without_a_state_word_is_dropped() -> None:
    events, _ = _translate("status", data={"kind": "permission"})
    assert events == ()


@pytest.mark.parametrize("kind", ["finished", "removed", "lost", "restarted"])
def test_terminal_death_kinds_map_to_window_died(kind: str) -> None:
    events, _ = _translate(kind)
    assert len(events) == 1
    assert events[0].kind == "window_died"
    assert events[0].window_id == "t1"


def test_keep_is_the_flag_not_the_recovery() -> None:
    events, _ = _translate("keep")
    assert events == ()


def test_foreground_only_evicts_the_provider_cache() -> None:
    events, cache = _translate("foreground", data={"argv": ["vim"]})
    assert events == ()
    assert not any(key[0] == "t1" for key in cache)


def test_foreground_evicts_even_when_the_terminal_is_unwatched() -> None:
    # The argv-change memo invalidation must not depend on the watched set:
    # the event for a not-yet-adopted terminal still lands here.
    cache: dict[tuple[str, tuple[str, ...]], str] = {
        ("t2", ("bash",)): "",
        ("t2", ("claude",)): "claude",
        ("t3", ("claude",)): "claude",
    }
    events = translate_event(
        {"type": "foreground", "terminal": "t2", "seq": 1, "data": {"argv": ["vim"]}},
        frozenset({"t1"}),
        cache,
    )
    assert events == ()
    assert not any(key[0] == "t2" for key in cache)
    assert ("t3", ("claude",)) in cache


@pytest.mark.parametrize(
    "kind", ["created", "turn", "title", "labels", "size", "doc", "heartbeat", "surprise"]
)
def test_inert_kinds_yield_nothing(kind: str) -> None:
    events, cache = _translate(kind)
    assert events == ()
    assert cache == {("t1", ("claude",)): "claude"}


@pytest.mark.parametrize(
    ("kind", "terminal"),
    [
        ("status", "t2"),
        ("finished", "machine/t7"),
    ],
)
def test_foreign_addresses_never_translate(kind: str, terminal: str) -> None:
    cache: dict[tuple[str, tuple[str, ...]], str] = {("t1", ("claude",)): "claude"}
    events = translate_event(
        {"type": kind, "terminal": terminal, "seq": 1, "data": {"state": "idle"}},
        frozenset({"t1"}),
        cache,
    )
    assert events == ()
    assert cache == {("t1", ("claude",)): "claude"}
