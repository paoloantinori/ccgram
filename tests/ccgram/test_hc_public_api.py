"""hc public-API tests: a real unix socket server, wire-order pins.

The manager's default transport speaks newline JSON-RPC over the socket; these
tests drive it end to end against an in-process server so envelope handling,
the subscribe wire shape, and the request ordering of the listings are pinned
on the real bytes, not the fake transport.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from ccgram.multiplexer import hc as hc_module
from ccgram.multiplexer.hc import HcError, HcManager


def _response(payload: dict, result: object) -> dict:
    return {"id": payload["id"], "result": result}


async def _stream_subscription(reader, writer, payload, script) -> None:
    _kind, ack_result, lines = script["events.subscribe"]
    assert isinstance(ack_result, dict) and isinstance(lines, list)
    writer.write((json.dumps(_response(payload, ack_result)) + "\n").encode())
    await writer.drain()
    for chunk in lines:
        data = chunk if isinstance(chunk, bytes) else json.dumps(chunk).encode()
        writer.write(data + b"\n")
        await writer.drain()
        await asyncio.sleep(0.005)


async def _answer_once(writer, payload, script) -> None:
    entry = script.get(payload["method"])
    if entry is None:
        response = {
            "id": payload["id"],
            "error": {"message": f"no handler for {payload['method']}", "code": -32000},
        }
    elif entry[0] == "error":
        response = {
            "id": payload["id"],
            "error": {"message": entry[1], "code": -32000},
        }
    else:
        result = entry[1]
        if callable(result):
            result = result(payload)
        response = _response(payload, result)
    writer.write((json.dumps(response) + "\n").encode())
    await writer.drain()


def _hello() -> dict:
    return {"core": {"id": "core-1", "name": "bird"}, "generation": 1}


def _term(address: str = "t1", **extra: object) -> dict:
    record: dict[str, object] = {
        "address": address,
        "name": "agent",
        "cwd": "/repo/project",
        "cols": 200,
        "rows": 120,
        "argv": ["claude"],
        "foreground": {
            "pid": 123,
            "name": "claude",
            "argv": ["claude"],
            "cwd": "/repo/project",
        },
        "labels": {},
        "state": "live",
        "reported": False,
        "status": None,
    }
    record.update(extra)
    return record


@pytest.fixture
async def hc_server():
    socket_dir = TemporaryDirectory(prefix="ccgram-hc-api-", dir="/tmp")
    socket_path = Path(socket_dir.name) / "hc.sock"
    requests: list[dict[str, object]] = []
    handlers: set[asyncio.Task] = set()
    servers: list[asyncio.AbstractServer] = []
    # method -> ("result", obj) | ("error", message); "events.subscribe" is
    # special-cased to hold the connection open and stream the given lines.
    script: dict[str, tuple[str, object] | tuple[str, object, list]] = {}

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        task = asyncio.current_task()
        if task is not None:
            handlers.add(task)
        try:
            line = await reader.readline()
            if not line:
                return
            payload = json.loads(line)
            assert isinstance(payload, dict)
            requests.append(payload)
            if payload["method"] == "events.subscribe":
                # Stream the scripted lines, then close: the manager sees EOF,
                # exercises its reconnect, and re-subscribes on a new connection.
                await _stream_subscription(reader, writer, payload, script)
            else:
                await _answer_once(writer, payload, script)
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            if task is not None:
                handlers.discard(task)

    server = await asyncio.start_unix_server(serve, path=socket_path)
    servers.append(server)
    yield socket_path, requests, script
    # Cancel the connection handlers before awaiting the servers: since
    # Python 3.12 wait_closed also waits for live handlers, so closing first
    # would wait on handlers that idle forever.
    pending = list(handlers)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    for running in servers:
        running.close()
        await running.wait_closed()
    socket_path.unlink(missing_ok=True)
    socket_dir.cleanup()


def _manager(socket_path: Path) -> HcManager:
    return HcManager(socket_path=str(socket_path), binary="forbidden-hc")


async def test_hello_over_the_socket_and_cached_core_identity(hc_server) -> None:
    socket_path, requests, script = hc_server
    script["hello"] = ("result", _hello())
    manager = _manager(socket_path)
    await manager.ensure_session()
    assert [payload["method"] for payload in requests] == ["hello"]
    assert requests[0]["params"] == {}

    script["terminal.list"] = ("result", {"terminals": [_term()]})
    windows = await manager.list_windows()
    assert [window.window_id for window in windows] == ["t1"]
    # The listing is one terminal.list behind the fence's own hello.
    assert [payload["method"] for payload in requests] == [
        "hello",
        "hello",
        "terminal.list",
    ]


async def test_error_envelopes_answer_unknown(hc_server) -> None:
    socket_path, _requests, script = hc_server
    script["terminal.list"] = ("error", 'no terminal "t1"')
    script["hello"] = ("result", _hello())
    manager = _manager(socket_path)
    assert await manager.list_windows_for_reconciliation() is None


async def test_unreachable_socket_fails_actionable(hc_server, monkeypatch) -> None:
    socket_path, _requests, _script = hc_server
    monkeypatch.delenv("CCGRAM_HC_SOCKET", raising=False)
    monkeypatch.delenv("HC_TERMINAL_SOCKET", raising=False)
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    manager = HcManager(socket_path="", binary="forbidden-hc")
    assert await manager.list_windows_for_reconciliation() is None
    with pytest.raises(HcError, match="CCGRAM_HC_SOCKET"):
        await manager.ensure_session()


async def test_watch_events_end_to_end_and_reconnects(hc_server, monkeypatch) -> None:
    socket_path, requests, script = hc_server
    monkeypatch.setattr(hc_module, "_STREAM_BACKOFF_BASE", 0.01)
    monkeypatch.setattr(hc_module, "_STREAM_BACKOFF_MAX", 0.05)
    script["hello"] = ("result", _hello())
    # The reprime is ONE listing: every watched terminal's current status is
    # projected from a single terminal.list, not per-window terminal.get.
    script["terminal.list"] = (
        "result",
        {
            "terminals": [
                _term("t1", reported=True, status={"state": "working"}),
                _term("t9", reported=True, status={"state": "idle"}),
            ]
        },
    )
    # Every subscription: ack snapshot, one status event for t1, one for a
    # foreign terminal (filtered client-side), then EOF to force a reconnect.
    script["events.subscribe"] = (
        "stream",
        {"seq": 1, "terminals": []},
        [
            {
                "jsonrpc": "2.0",
                "method": "event",
                "params": {
                    "type": "status",
                    "terminal": "t1",
                    "seq": 2,
                    "data": {"state": "idle"},
                },
            },
            {"jsonrpc": "2.0", "method": "heartbeat", "params": {"seq": 3}},
            {
                "jsonrpc": "2.0",
                "method": "event",
                "params": {"type": "finished", "terminal": "t9", "seq": 4},
            },
        ],
    )
    manager = _manager(socket_path)
    events = []
    stream = manager.watch_events(["t1"])
    try:
        for _ in range(4):
            event = await asyncio.wait_for(anext(stream), 2.0)
            events.append(
                (
                    event.kind,
                    event.window_id,
                    event.status.state if event.status else None,
                )
            )
    finally:
        await stream.aclose()
    # First pass: reprime (sentinel) + the t1 status event; EOF then reconnect
    # delivers the same pair again, proving the loop re-subscribed and
    # reprimeed rather than dying on the dropped connection. The unwatched
    # t9 in the listing never surfaces.
    assert events == [
        ("agent_status", "t1", "working"),
        ("agent_status", "t1", "idle"),
        ("agent_status", "t1", "working"),
        ("agent_status", "t1", "idle"),
    ]
    assert [payload["method"] for payload in requests].count("events.subscribe") >= 2
    subscribe = next(
        payload for payload in requests if payload["method"] == "events.subscribe"
    )
    assert subscribe["params"] == {}


async def test_mark_write_arms_the_guard_before_dispatch_and_settles_after(
    hc_server, monkeypatch
) -> None:
    """The guarded mark write captures the witness at before_send.

    The guard must be armed before the request leaves (observed inside the
    server's label handler) and settle only after the verified readback.
    """
    import sys

    from _topic_mark_helpers import RecordingTopicMarkGuard
    from ccgram.hc_targets import decode_topic_label
    from ccgram.multiplexer import native_process

    socket_path, requests, script = hc_server
    platform = sys.platform
    namespace = "darwin-local" if platform == "darwin" else "linux:1:2:3:4"
    start = "darwin:100:200" if platform == "darwin" else "linux:100"
    kind, width = ("cdhash", 40) if platform == "darwin" else ("sha256", 64)
    token = native_process._attested_token("hc")
    identity = native_process.NativeProcessIdentity(
        "11111111-1111-4111-8111-111111111111",
        "22222222-2222-4222-8222-222222222222",
        namespace,
        123,
        start,
        f"{platform}:hc:{token}:{kind}:" + "a" * width,
    )
    monkeypatch.setattr(
        native_process, "capture_native_process", lambda *_a, **_k: identity
    )
    store: dict[str, dict] = {"t1": _term("t1")}
    script["hello"] = ("result", _hello())
    script["terminal.list"] = (
        "result",
        lambda _payload: {"terminals": list(store.values())},
    )
    guard = RecordingTopicMarkGuard()
    observed: dict[str, object] = {}

    def apply_label(payload: dict) -> dict:
        observed["armed_at_write"] = len(guard.armed)
        observed["settled_at_write"] = len(guard.terminal_ids)
        record = store[payload["params"]["terminal"]]
        record["labels"] = {**record["labels"], **payload["params"]["labels"]}
        return record

    script["terminal.label"] = ("result", apply_label)

    manager = _manager(socket_path)
    assert await manager.set_topic_mark("t1", True, write_guard=guard)
    assert observed == {"armed_at_write": 1, "settled_at_write": 0}
    label_requests = [p for p in requests if p["method"] == "terminal.label"]
    assert len(label_requests) == 1
    owner, marked = decode_topic_label(label_requests[0]["params"]["labels"])
    assert marked is True
    assert owner is not None
    assert guard.terminal_ids == [guard.armed[0].dispatch_id]
    windows = await manager.list_windows()
    assert windows[0].topic_marked is True
    assert windows[0].topic_mark_owner == owner
