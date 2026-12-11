"""Native boundary races and completeness failures for hc topic marks."""

from __future__ import annotations


from ccgram.multiplexer import native_process, topic_mark_transport
from ccgram.hc_targets import HC_TOPIC_LABEL_KEY
from _topic_mark_helpers import RecordingTopicMarkGuard

from test_hc_topic_marks import native_factory as native_factory  # noqa: F401


async def test_hc_malformed_reserved_label_poisons_the_whole_snapshot(
    native_factory,
) -> None:
    native = await native_factory()
    native.terminals["t1"]["labels"][HC_TOPIC_LABEL_KEY] = "not-an-owner"
    native.terminals["t2"] = native.terminals["t1"] | {"address": "t2"}
    windows = await native.manager.list_windows_for_reconciliation()
    assert windows is not None
    # One malformed value poisons every window's marks for that listing;
    # None never grants admission and never proves anything.
    assert all(window.topic_marked is None for window in windows)
    assert not await native.manager.set_topic_mark(
        "t1", True, write_guard=RecordingTopicMarkGuard()
    )
    assert native.writes == []


async def test_hc_witness_unavailable_refuses_and_the_journal_stands(
    native_factory, monkeypatch
) -> None:
    native = await native_factory()
    monkeypatch.setattr(
        native_process, "capture_native_process", lambda *_a, **_k: None
    )
    guard = RecordingTopicMarkGuard()
    assert not await native.manager.set_topic_mark("t1", True, write_guard=guard)
    assert native.writes == []
    # The journal attempt stands: the guard never reached terminal().
    assert guard.armed == []
    assert guard.terminal_ids == []


async def test_hc_cleanup_pin_failure_refuses_and_the_journal_stands(
    native_factory, monkeypatch
) -> None:
    native = await native_factory()
    monkeypatch.setattr(topic_mark_transport, "cleanup_pin", lambda _w: False)
    guard = RecordingTopicMarkGuard()
    assert not await native.manager.set_topic_mark("t1", True, write_guard=guard)
    assert native.writes
    assert guard.armed
    assert guard.terminal_ids == []


async def test_hc_readback_mismatch_refuses_and_the_journal_stands(
    native_factory,
) -> None:
    native = await native_factory()
    # The write lands on the wire but is not persisted: the fresh listing
    # disagrees with what was sent, so the mark is refused.
    native.ignore_write = True
    guard = RecordingTopicMarkGuard()
    assert not await native.manager.set_topic_mark("t1", True, write_guard=guard)
    assert native.writes
    assert guard.armed
    assert guard.terminal_ids == []


async def test_hc_unavailable_inventory_refuses(native_factory) -> None:
    native = await native_factory()
    native.unavailable = True
    guard = RecordingTopicMarkGuard()
    assert not await native.manager.set_topic_mark("t1", True, write_guard=guard)
    assert native.writes == []
    assert guard.armed == []


async def test_hc_endpoint_scope_is_none_on_an_unresolvable_socket(
    monkeypatch,
) -> None:
    from ccgram.multiplexer.hc import HcManager

    monkeypatch.delenv("CCGRAM_HC_SOCKET", raising=False)
    monkeypatch.delenv("HC_TERMINAL_SOCKET", raising=False)
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    manager = HcManager(socket_path="", binary="/forbidden-hc")
    assert await manager.topic_mark_endpoint_scope() is None


async def test_hc_recover_write_checks_backend_and_proof(native_factory) -> None:
    from _topic_mark_helpers import make_witness

    native = await native_factory()
    guard = RecordingTopicMarkGuard()
    assert await native.manager.set_topic_mark("t1", True, write_guard=guard)
    witness = guard.armed[0]
    # A foreign-backend witness is never recovered by the hc backend.
    foreign = make_witness(backend="herdr")
    assert await native.manager.recover_topic_mark_write(foreign) is None
    # The real witness names a host this machine is not, so retirement proof
    # is unavailable (never False: no proof, no destructive answer).
    assert await native.manager.recover_topic_mark_write(witness) is None


async def test_hc_mark_survives_a_missing_target_terminal(native_factory) -> None:
    native = await native_factory()
    owner = (await native.window()).topic_mark_owner
    del native.terminals["t1"]
    guard = RecordingTopicMarkGuard()
    assert owner is not None
    # The owner is gone with the terminal; a clear is confirmed by the
    # complete validated absence, a mark-on never.
    assert await native.manager.set_topic_mark(
        "t1", False, owner=owner, write_guard=guard
    )
    assert not await native.manager.set_topic_mark(
        "t1", True, owner=owner, write_guard=guard
    )
    assert native.writes == []
    assert guard.armed == []
