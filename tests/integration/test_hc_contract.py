"""Live hc contract against the running herdr-core daemon.

Requires the daemon socket (``$CCGRAM_HC_SOCKET``, ``$HC_TERMINAL_SOCKET``, or
the conventional ``$XDG_RUNTIME_DIR/herdr-core/default.sock``); every leg
skips unless ``hello`` answers. Probe terminals carry ``ccgt``-prefixed names
and are killed and removed even when a leg fails.

Not automated here, on purpose: the pre-deploy Claude-TUI probe (a real
``send`` into a live Claude Code TUI confirming the paste+Enter lands as one
submitted prompt) stays a manual gate before the first bridge deploy, per the
design contract. That probe must also MEASURE the send duration: the client
timeout is 8s, a timing-out client gets a clean failure with no late or
duplicate delivery (probed on a plain ``sh``), and on a status-reporting TUI
the core delivers within a few seconds of ``started``, so a send that hangs
past the timeout is a regression, not a slow success.
"""

from __future__ import annotations

import asyncio
import contextlib
import os

import pytest

from ccgram.hc_targets import resolve_socket_path
from ccgram.multiplexer.hc import HcError, HcManager
from ccgram.multiplexer.hc_core_pin import CorePinStore
from ccgram.multiplexer.jsonrpc_socket import SocketRpcError, request
from ccgram.topic_mark_types import TopicMarkWriteWitness

pytestmark = [pytest.mark.integration, pytest.mark.hc]

_PROBE_PREFIX = "ccgt"


class _Guard:
    """Minimal write guard for the live mark leg."""

    def __init__(self) -> None:
        self.armed: list[TopicMarkWriteWitness] = []
        self.terminal_ids: list[str] = []

    def arm(self, witness) -> None:
        self.armed.append(witness)

    def terminal(self, dispatch_id: str) -> None:
        self.terminal_ids.append(dispatch_id)


@pytest.fixture
async def hc(tmp_path):
    try:
        socket_path = resolve_socket_path(os.environ)
    except ValueError:
        pytest.skip("hc socket not resolvable (set CCGRAM_HC_SOCKET)")
    # Isolated pin: the live legs must never pin the operator's real directory.
    manager = HcManager(
        socket_path=socket_path, core_pin=CorePinStore(tmp_path / "hc_core_pin.json")
    )
    try:
        await manager.ensure_session()
    except HcError as exc:
        pytest.skip(f"hc daemon unavailable: {exc}")
    return manager


@pytest.fixture
async def probe_terminal(hc: HcManager):
    """Create probe terminals; every created address is cleaned up at the end."""
    created: list[str] = []

    async def create(line: str, *, rm: bool = True, name: str | None = None):
        params: dict[str, object] = {
            "line": line,
            "cwd": "/tmp",
            "labels": {"ccgram": "1"},
            "no_notify": True,
            "env": {
                "TMUX_PANE": "",
                "HERDR_PANE_ID": "",
                "HERDR_WORKSPACE_ID": "",
                "AGTERM_SESSION_ID": "",
            },
        }
        if rm:
            params["rm"] = True
        if name:
            params["name"] = name
        payload = await request(socket_path(hc), "terminal.run", params, timeout=10.0)
        address = payload["result"]["address"]
        created.append(address)
        await _await_live(hc, address)
        return address

    try:
        yield create
    finally:
        for address in created:
            await hc.kill_window(address)
            with contextlib.suppress(Exception):
                await request(
                    socket_path(hc), "terminal.rm", {"terminal": address}, timeout=5.0
                )


def socket_path(hc: HcManager) -> str:
    return hc._socket_path  # noqa: SLF001 (test reaches the resolved path)


async def _await_live(hc: HcManager, address: str, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if await hc.window_exists(address) is True:
            return
        await asyncio.sleep(0.2)
    raise AssertionError(f"probe terminal {address} never reached live state")


async def _read_until(
    hc: HcManager, address: str, needle: str, timeout: float = 12.0
) -> str:
    deadline = asyncio.get_running_loop().time() + timeout
    last = ""
    while asyncio.get_running_loop().time() < deadline:
        result = await hc.capture_scrollback(address, lines=200)
        if result is not None:
            last = result.text
            if needle in result.text:
                return result.text
        await asyncio.sleep(0.5)
    raise AssertionError(
        f"{needle!r} never appeared in the terminal; got: {last[-400:]!r}"
    )


async def test_live_addresses_match_the_local_grammar(hc: HcManager) -> None:
    windows = await hc.list_windows_for_reconciliation()
    assert windows is not None  # the listing is confirmed, whatever it holds
    for window in windows:
        address = window.window_id
        assert "/" in address or address.startswith("t"), address


async def test_created_terminal_carries_a_scrubbed_identity_env(
    hc: HcManager, probe_terminal
) -> None:
    address = await probe_terminal("env; sleep 30")
    text = await _read_until(hc, address, "HC_TERMINAL_ID=")
    assert f"HC_TERMINAL_ID={address}" in text
    # The daemon re-injects its own environment; the creation-time scrub is
    # what keeps the foreign identity vars empty (verified: this daemon
    # carries HERDR_PANE_ID=w2F:p1 of its creator).
    for line in text.splitlines():
        if line.startswith("HERDR_PANE_ID="):
            assert line == "HERDR_PANE_ID="
        if line.startswith("TMUX_PANE="):
            assert line == "TMUX_PANE="


async def test_send_keys_read_kill_lifecycle(hc: HcManager, probe_terminal) -> None:
    address = await probe_terminal("sh", rm=False)
    assert await hc.window_exists(address) is True

    assert await hc.send(address, "echo ccgt-$((41+2))") is True
    await _read_until(hc, address, "ccgt-43")

    from ccgram.multiplexer.jsonrpc_socket import request as rpc

    keys = await rpc(
        socket_path(hc),
        "terminal.keys",
        {"terminal": address, "keys": ["enter"]},
        timeout=10.0,
    )
    assert isinstance(keys.get("result"), dict)

    assert await hc.kill_window(address) is True
    assert await hc.window_exists(address) is False
    removed = await rpc(
        socket_path(hc), "terminal.rm", {"terminal": address}, timeout=10.0
    )
    assert isinstance(removed.get("result"), dict)
    assert await hc.window_exists(address) is False


async def test_topic_mark_round_trip_on_a_live_terminal(
    hc: HcManager, probe_terminal
) -> None:
    address = await probe_terminal("sleep 60")
    guard = _Guard()
    assert await hc.set_topic_mark(address, True, write_guard=guard)
    assert guard.armed and guard.terminal_ids == [guard.armed[0].dispatch_id]
    windows = await hc.list_windows_for_reconciliation()
    selected = next(w for w in windows or [] if w.window_id == address)
    assert selected.topic_marked is True
    owner = selected.topic_mark_owner
    assert await hc.set_topic_mark(address, False, owner=owner, write_guard=_Guard())
    cleared = next(
        w
        for w in await hc.list_windows_for_reconciliation() or []
        if w.window_id == address
    )
    assert cleared.topic_marked is False


@pytest.mark.timeout(60)
async def test_event_stream_ack_snapshot_heartbeat_and_seq_progression(
    hc: HcManager, probe_terminal
) -> None:
    """Raw-wire pins: the ack snapshot shape, a heartbeat within the 15 s
    cadence, and strictly increasing seq for the created probe terminal.

    Read on a bare socket, not through ``open_event_stream``: the opener
    deliberately drops heartbeats, so the wire's own facts are only visible
    here.
    """
    import json as json_module

    reader, writer = await asyncio.open_unix_connection(socket_path(hc))
    try:
        subscribe = json_module.dumps(
            {"id": "ccgt-integration", "method": "events.subscribe", "params": {}}
        )
        writer.write((subscribe + "\n").encode())
        await writer.drain()
        ack = json_module.loads(await asyncio.wait_for(reader.readline(), 5.0))
        snapshot = ack.get("result")
        assert isinstance(snapshot, dict)
        assert isinstance(snapshot.get("seq"), int)
        assert isinstance(snapshot.get("terminals"), list)

        address = await probe_terminal("sleep 30")
        created = None
        heartbeat = False
        floor: int = snapshot["seq"]
        deadline = asyncio.get_running_loop().time() + 25.0
        while (created is None or not heartbeat) and (
            asyncio.get_running_loop().time() < deadline
        ):
            line = await asyncio.wait_for(reader.readline(), 25.0)
            if not line:
                break
            obj = json_module.loads(line)
            method = obj.get("method")
            if method == "heartbeat":
                heartbeat = True
                continue
            if method != "event":
                continue
            params = obj.get("params")
            seq = params.get("seq")
            if isinstance(seq, int):
                assert seq > floor, f"seq regressed: {seq} <= {floor}"
                floor = seq
            if params.get("type") == "created" and params.get("terminal") == address:
                created = params
        assert created is not None, "no created event for the probe terminal"
        assert heartbeat, "no heartbeat within 25s (documented interval is 15s)"
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


async def test_error_kinds_not_found_and_name_taken_on_the_wire(
    hc: HcManager, probe_terminal
) -> None:
    """The daemon's structured refusal kinds, pinned on live wire bytes.

    ``SocketRpcError.data`` carries the error envelope's ``data`` verbatim:
    absence answers ``kind: "not_found"`` (both the never-known and the
    rm-race spellings) and a duplicate creation name answers ``kind:
    "name_taken"`` (probed 2026-12-11); a name the grammar refuses answers
    ``kind: "invalid_params"`` with the ``bad name`` message quoting it.
    """
    address = await probe_terminal("sleep 30", rm=False)
    await hc.kill_window(address)
    await request(socket_path(hc), "terminal.rm", {"terminal": address}, timeout=10.0)
    with pytest.raises(SocketRpcError) as excinfo:
        await request(
            socket_path(hc), "terminal.get", {"terminal": address}, timeout=10.0
        )
    assert isinstance(excinfo.value.data, dict)
    assert excinfo.value.data.get("kind") == "not_found"

    name = f"{_PROBE_PREFIX}-taken-{os.getpid()}"
    await probe_terminal("sleep 30", name=name)
    with pytest.raises(SocketRpcError) as excinfo:
        await request(
            socket_path(hc),
            "terminal.run",
            {
                "line": "sleep 5",
                "cwd": "/tmp",
                "name": name,
                "no_notify": True,
                "rm": True,
                "env": {
                    "TMUX_PANE": "",
                    "HERDR_PANE_ID": "",
                    "HERDR_WORKSPACE_ID": "",
                    "AGTERM_SESSION_ID": "",
                },
            },
            timeout=10.0,
        )
    assert isinstance(excinfo.value.data, dict)
    assert excinfo.value.data.get("kind") == "name_taken"

    # A refused name creates nothing, so this leg leaves no terminal behind.
    with pytest.raises(SocketRpcError) as excinfo:
        await request(
            socket_path(hc),
            "terminal.run",
            {
                "line": "sleep 5",
                "cwd": "/tmp",
                "name": "_private",
                "no_notify": True,
                "rm": True,
            },
            timeout=10.0,
        )
    assert isinstance(excinfo.value.data, dict)
    assert excinfo.value.data.get("kind") == "invalid_params"
    assert 'bad name "_private"' in str(excinfo.value)
    assert "starting with a letter or digit" in str(excinfo.value)


async def test_window_exists_against_a_finished_then_removed_terminal(
    hc: HcManager, probe_terminal
) -> None:
    address = await probe_terminal("sleep 60", rm=False)
    assert await hc.window_exists(address) is True
    assert await hc.kill_window(address) is True
    # Addressable but dead: bindings treat it as gone.
    assert await hc.window_exists(address) is False
    from ccgram.multiplexer.jsonrpc_socket import request as rpc

    await rpc(socket_path(hc), "terminal.rm", {"terminal": address}, timeout=10.0)
    # Removed: the not-found refusal naming the address is still a confirmed
    # absence, never an unknown.
    assert await hc.window_exists(address) is False


async def test_deep_history_is_unclamped_and_ansi_free(
    hc: HcManager, probe_terminal
) -> None:
    address = await probe_terminal(
        "seq 1 400; printf 'marker-\\033[31mred\\033[0m\\n'; sleep 30"
    )
    await _read_until(hc, address, "marker-", timeout=15.0)
    # read_max_lines is None: the read must not clamp deep history.
    result = await hc.capture_scrollback(address, lines=5000)
    assert result is not None
    assert result.truncated is False
    assert "\n1\n" in f"\n{result.text}\n"
    assert "\n400\n" in f"\n{result.text}\n"
    assert "\x1b" not in result.text


async def test_core_restart_address_stability(hc: HcManager, probe_terminal) -> None:
    """Operator-opt-in only: restarting the daemon kills every terminal."""
    if os.environ.get("CCGRAM_HC_RESTART_CORE") != "1":
        pytest.skip("core-restart leg needs CCGRAM_HC_RESTART_CORE=1 (operator)")
    address = await probe_terminal("sleep 300", rm=False, name=f"{_PROBE_PREFIX}-kept")
    from ccgram.multiplexer.jsonrpc_socket import request as rpc

    with contextlib.suppress(SocketRpcError, OSError):
        # The daemon may drop the connection mid-restart.
        await rpc(socket_path(hc), "server.restart", {}, timeout=10.0)
    deadline = asyncio.get_running_loop().time() + 30.0
    while asyncio.get_running_loop().time() < deadline:
        try:
            await hc.ensure_session()
            break
        except HcError:
            await asyncio.sleep(1.0)
    presence = await hc.window_exists(address)
    assert presence is True, "kept terminal address did not survive the core restart"
