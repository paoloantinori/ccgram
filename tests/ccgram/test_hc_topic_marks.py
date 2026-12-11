"""Behavior contracts for hc reserved-label selection storage."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
from collections.abc import Mapping
from contextlib import AsyncExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from ccgram.multiplexer import native_process
from ccgram.multiplexer.hc import HcManager
from ccgram.multiplexer.jsonrpc_socket import SocketRpcError
from ccgram.hc_targets import HC_TOPIC_LABEL_KEY, encode_topic_label
from _topic_mark_helpers import RecordingTopicMarkGuard


class NativeMarkHc:
    """hc transport over an in-memory terminal store.

    ``terminal.label`` arrives over a real unix socket (the manager's guarded
    write path); everything else is served directly from this callable.
    """

    def __init__(self, *, socket_path: str, labels: dict[str, str] | None = None) -> None:
        self.core_id = "core-1"
        self.terminals: dict[str, dict] = {
            "t1": _term("t1", labels=labels or {}),
        }
        self.writes: list[dict] = []
        self.unavailable = False
        self.ignore_write = False
        self.manager = HcManager(
            socket_path=socket_path, transport=self, binary="/forbidden-hc"
        )

    async def __call__(
        self, _path: str, method: str, params: Mapping[str, object]
    ) -> dict:
        if method == "hello":
            return _envelope({"core": {"id": self.core_id}, "generation": 1})
        if method == "terminal.list":
            if self.unavailable:
                # The real transport raises SocketRpcError on a failed call.
                raise SocketRpcError("hc socket transport failed: unavailable")
            return _envelope({"terminals": list(self.terminals.values())})
        if method == "terminal.label":
            # Unguarded label writes (renames, provider stamps) ride the
            # transport; the guarded mark write opens its own socket.
            return self.apply_label(params)
        raise AssertionError(f"unexpected method on the fake transport: {method}")

    def apply_label(self, params: Mapping[str, object]) -> dict:
        """Serve one ``terminal.label`` from the socket server."""
        self.writes.append(dict(params))
        address = params["terminal"]
        assert isinstance(address, str)
        record = self.terminals.get(address)
        if record is None:
            raise SocketRpcError(f'no terminal "{address}"', -32000)
        labels = params["labels"]
        assert isinstance(labels, dict)
        if not self.ignore_write:
            record["labels"] = {**record["labels"], **labels}
        return _envelope(record)

    async def window(self, address: str = "t1"):
        windows = await self.manager.list_windows_for_reconciliation()
        assert windows is not None
        return next(window for window in windows if window.window_id == address)


def _envelope(result: object) -> dict:
    return {"id": "0", "result": result}


def _term(
    address: str,
    *,
    labels: dict[str, str] | None = None,
    argv: tuple[str, ...] = ("claude",),
) -> dict:
    return {
        "address": address,
        "name": "agent",
        "cwd": "/repo/project",
        "cols": 200,
        "rows": 120,
        "argv": list(argv),
        "foreground": {
            "pid": 123,
            "name": argv[0] if argv else "sh",
            "argv": list(argv),
            "cwd": "/repo/project",
        },
        "labels": dict(labels or {}),
        "state": "live",
        "reported": False,
        "status": None,
    }


def _patched_native_identity(monkeypatch) -> None:
    """Patch capture_native_process with a valid hc 0.1.22 identity."""
    platform = sys.platform
    namespace = "darwin-local" if platform == "darwin" else "linux:1:2:3:4"
    start = "darwin:100:200" if platform == "darwin" else "linux:100"
    kind, width = ("cdhash", 40) if platform == "darwin" else ("sha256", 64)
    identity = native_process.NativeProcessIdentity(
        "11111111-1111-4111-8111-111111111111",
        "22222222-2222-4222-8222-222222222222",
        namespace,
        123,
        start,
        f"{platform}:hc:0.1.22:{kind}:" + "a" * width,
    )
    monkeypatch.setattr(
        native_process, "capture_native_process", lambda *_a, **_k: identity
    )

    def forbidden(*_a, **_k):
        raise AssertionError("native subprocess forbidden")

    monkeypatch.setattr("subprocess.run", forbidden)


async def _serve_label(native: NativeMarkHc, reader, writer) -> None:
    """Serve one guarded ``terminal.label`` request against the store."""
    line = await reader.readline()
    if not line:
        return
    request = json.loads(line)
    assert request["method"] == "terminal.label"
    try:
        response = native.apply_label(request["params"])
    except SocketRpcError as exc:
        response = {
            "id": request["id"],
            "error": {"message": exc.message, "code": exc.code},
        }
    response["id"] = request["id"]
    writer.write(json.dumps(response).encode() + b"\n")
    await writer.drain()


@pytest.fixture
async def native_factory(monkeypatch):
    _patched_native_identity(monkeypatch)
    async with AsyncExitStack() as stack:
        directory = stack.enter_context(
            TemporaryDirectory(prefix="ccg-hcmark-", dir="/tmp")
        )
        count = 0

        async def build(labels: dict[str, str] | None = None) -> NativeMarkHc:
            nonlocal count
            count += 1
            path = Path(directory) / str(count)
            native = NativeMarkHc(socket_path=str(path), labels=labels)
            handlers: set[asyncio.Task] = set()

            async def serve(reader, writer):
                task = asyncio.current_task()
                if task is not None:
                    handlers.add(task)
                try:
                    await _serve_label(native, reader, writer)
                finally:
                    writer.close()
                    with contextlib.suppress(ConnectionError, OSError):
                        await writer.wait_closed()
                    if task is not None:
                        handlers.discard(task)

            server = await asyncio.start_unix_server(serve, path=path)

            async def close():
                pending = list(handlers)
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                server.close()
                await server.wait_closed()

            stack.push_async_callback(close)
            return native

        yield build


async def test_hc_mark_round_trip_preserves_labels_and_is_idempotent(
    native_factory,
) -> None:
    native = await native_factory()
    assert await native.manager.set_topic_mark(
        "t1", True, write_guard=RecordingTopicMarkGuard()
    )
    selected = await native.window()
    assert selected.topic_marked is True
    assert selected.topic_mark_owner
    owner = selected.topic_mark_owner
    assert native.terminals["t1"]["labels"][HC_TOPIC_LABEL_KEY] == owner
    # A second label write merges; the ccgram provenance key stays untouched.
    assert await native.manager.rename_window("t1", "renamed")
    assert native.terminals["t1"]["labels"]["ccgram-name"] == "renamed"
    assert await native.manager.set_topic_mark(
        "t1", True, owner=owner, write_guard=RecordingTopicMarkGuard()
    )
    assert len(native.writes) == 2  # one mark write + one rename
    assert await native.manager.set_topic_mark(
        "t1", False, owner=owner, write_guard=RecordingTopicMarkGuard()
    )
    assert (
        native.terminals["t1"]["labels"][HC_TOPIC_LABEL_KEY]
        == encode_topic_label(owner, False)
    )
    unselected = await native.window()
    assert unselected.topic_marked is False
    assert unselected.topic_mark_owner == owner
    # Clearing again is a no-op: no write, no guard arming.
    guard = RecordingTopicMarkGuard()
    assert await native.manager.set_topic_mark("t1", False, owner=owner, write_guard=guard)
    assert guard.armed == []
    assert len(native.writes) == 3  # + the clear write only


async def test_hc_mark_owner_is_derived_from_the_hello_core_identity(
    native_factory,
) -> None:
    native = await native_factory()
    first = await native.window()
    assert first.topic_marked is False
    assert first.topic_mark_owner
    # The manager caches the core identity, so a second manager over the same
    # store with a different hello proves the derivation input.
    native.core_id = "core-2"
    other = HcManager(
        socket_path="/tmp/another-hc.sock", transport=native, binary="/forbidden-hc"
    )
    second = await other.list_windows_for_reconciliation()
    assert second is not None
    assert second[0].topic_mark_owner != first.topic_mark_owner
    # A labelled terminal keeps its labelled owner regardless of the core id.
    owner = first.topic_mark_owner
    assert owner is not None
    native.terminals["t1"]["labels"] = {HC_TOPIC_LABEL_KEY: owner}
    native.core_id = "core-3"
    assert (await native.window()).topic_mark_owner == owner


async def test_hc_mark_owner_is_unique_per_terminal(native_factory) -> None:
    native = await native_factory()
    native.terminals["t2"] = _term("t2")
    windows = await native.manager.list_windows_for_reconciliation()
    owners = {window.window_id: window.topic_mark_owner for window in windows or []}
    assert owners["t1"] != owners["t2"]


async def test_hc_mark_absence_confirms_clear_never_mark_on(native_factory) -> None:
    native = await native_factory()
    owner = (await native.window()).topic_mark_owner
    assert owner is not None
    # An owner nobody carries: a complete validated absence.
    assert await native.manager.set_topic_mark(
        "t1", False, owner="b" * 32, write_guard=RecordingTopicMarkGuard()
    )
    assert not await native.manager.set_topic_mark(
        "t1", True, owner="b" * 32, write_guard=RecordingTopicMarkGuard()
    )
    assert native.writes == []


async def test_hc_mark_requires_a_guard_for_an_actual_write(native_factory) -> None:
    native = await native_factory()
    assert not await native.manager.set_topic_mark("t1", True, write_guard=None)
    assert native.writes == []


async def test_hc_mark_rejects_foreign_addresses_and_owner_shapes(native_factory) -> None:
    native = await native_factory()
    owner = (await native.window()).topic_mark_owner
    assert owner is not None
    assert not await native.manager.set_topic_mark(
        "w2:p1", True, owner=owner, write_guard=RecordingTopicMarkGuard()
    )
    assert not await native.manager.set_topic_mark(
        "t1", True, owner="zzz", write_guard=RecordingTopicMarkGuard()
    )
    assert native.writes == []


async def test_hc_duplicate_owner_nulls_its_holders_and_refuses_writes(
    native_factory,
) -> None:
    native = await native_factory()
    owner = (await native.window()).topic_mark_owner
    assert owner is not None
    assert await native.manager.set_topic_mark(
        "t1", True, owner=owner, write_guard=RecordingTopicMarkGuard()
    )
    copied = encode_topic_label(owner, True)
    native.terminals["t2"] = _term("t2", labels={HC_TOPIC_LABEL_KEY: copied})
    windows = await native.manager.list_windows_for_reconciliation()
    by_id = {window.window_id: window for window in windows or []}
    assert by_id["t1"].topic_marked is None
    assert by_id["t1"].topic_mark_owner is None
    assert by_id["t2"].topic_marked is None
    writes = len(native.writes)
    for marked in (True, False):
        assert not await native.manager.set_topic_mark(
            "t1", marked, owner=owner, write_guard=RecordingTopicMarkGuard()
        )
    assert len(native.writes) == writes


async def test_hc_endpoint_scope_matches_the_armed_witness(native_factory) -> None:
    native = await native_factory()
    scope = await native.manager.topic_mark_endpoint_scope()
    guard = RecordingTopicMarkGuard()
    assert scope is not None
    assert await native.manager.set_topic_mark("t1", True, write_guard=guard)
    assert guard.armed[0].endpoint_scope == scope


async def test_hc_mark_write_is_size_guarded(native_factory, monkeypatch) -> None:
    from ccgram.multiplexer import hc as hc_module

    native = await native_factory()
    monkeypatch.setattr(hc_module, "_TOPIC_MARK_REQUEST_BYTES", 0)
    assert not await native.manager.set_topic_mark(
        "t1", True, write_guard=RecordingTopicMarkGuard()
    )
    assert native.writes == []
