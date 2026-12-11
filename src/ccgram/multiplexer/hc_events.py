"""hc push-event stream: socket transport plus pure translation.

``HcManager`` is otherwise strictly request/response. ``events.subscribe``
needs a persistent connection, so the socket I/O lives here, injected into
``HcManager`` for unit tests (canned event lines, no socket), mirroring
``herdr_events``.

Wire protocol (verified live against hc 0.1.22): newline-delimited JSON-RPC
over the daemon unix socket. ``events.subscribe`` returns one ack envelope
whose result is ``{seq, terminals, channel?}``, then pushes
``{"jsonrpc":"2.0","method":"event","params":{"type":<kind>,"terminal":
<address>,"seq":N,"data":{...}}}`` lines and ``method:"heartbeat"`` every
15 s. The subscription is deliberately unfiltered: hc allows one terminal
filter per subscription and watched windows may lack any shared label, so
with more than one watched address the firehose plus client-side filtering in
``translate_event`` is the only shape that scales; foreign addresses never
escape this module. A ``missed`` notification means the subscriber fell
behind; the fresh snapshot that follows re-primes the seq floor, and events
whose seq is not strictly above the floor are dropped.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator, Mapping, MutableMapping
from typing import Literal

import structlog

from .base import AgentStatus, MuxEvent
from .jsonrpc_socket import MAX_FRAME_BYTES

logger = structlog.get_logger()

_SUBSCRIBED_KEY = "__hc_subscribed__"
HC_SUBSCRIBED: dict = {_SUBSCRIBED_KEY: True}

# Event kinds that end or replace the program a binding was made to. ``keep``
# is deliberately absent: it is the flag toggling, not the recovery; the
# recovery moment is ``restarted``, and the consumer's liveness guard
# neutralizes a death notification while the terminal still lives.
_EVT_TERMINAL_DIED = frozenset({"finished", "removed", "lost", "restarted"})
_EVT_BLOCKED_KINDS = frozenset({"permission", "question", "auth"})
_KNOWN_STATUS_WORDS = frozenset({"idle", "working", "done", "blocked", "error"})

StatusWordPolicy = Literal["verbatim", "collapse-unknown"]


def is_hc_subscribed_sentinel(obj: Mapping[str, object]) -> bool:
    """True when *obj* is the post-subscribe sentinel from the opener."""
    return bool(obj.get(_SUBSCRIBED_KEY))


def _seq_of(params: Mapping[str, object]) -> int | None:
    seq = params.get("seq")
    # JSON booleans are ints in Python; exclude them explicitly.
    if isinstance(seq, bool) or not isinstance(seq, int):
        return None
    return seq


async def open_event_stream(socket_path: str) -> AsyncGenerator[dict, None]:
    """Subscribe unfiltered and yield the sentinel, then one params dict per event.

    The ack must carry a ``result`` with an int ``seq``; anything else never
    establishes a subscription (no sentinel, the caller backs off). Heartbeats
    and non-JSON lines are dropped here. A ``missed`` notification, or a raw
    re-snapshot line (the CLI wire shape), yields the sentinel again (the
    caller reprimes its watched statuses from a fresh listing) and adopts
    that snapshot's seq as the new floor. Returns on EOF; ``OSError`` and
    ``ValueError`` (an over-limit line) propagate for the caller's backoff
    loop. The writer is closed on every exit, cancellation included. The
    connection shares the request transport's frame budget
    (``MAX_FRAME_BYTES``) so an oversized re-snapshot line is the backoff
    path's failure, not an escape.
    """
    reader, writer = await asyncio.open_unix_connection(
        socket_path, limit=MAX_FRAME_BYTES
    )
    try:
        request = json.dumps(
            {"id": "ccgram-hc-events", "method": "events.subscribe", "params": {}}
        )
        writer.write((request + "\n").encode())
        await writer.drain()

        result = _validated_ack(await reader.readline())
        if result is None:
            return
        floor = _seq_of(result)
        assert floor is not None
        yield HC_SUBSCRIBED

        while True:
            line = await reader.readline()
            if not line:  # EOF: the daemon closed the stream
                return
            obj = _decode_line(line)
            if obj is None:
                continue
            tag, payload = _classify_line(obj)
            if tag == "resentinel":
                snapshot_seq = _seq_of(payload)
                if snapshot_seq is not None:
                    floor = snapshot_seq
                yield HC_SUBSCRIBED
            elif tag == "event":
                seq = _seq_of(payload)
                if seq is not None:
                    if seq <= floor:
                        continue
                    floor = seq
                yield dict(payload)
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


def _decode_line(line: bytes) -> Mapping[str, object] | None:
    """Decode one stream line; None for blank, non-JSON, or non-object lines."""
    text = line.strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
    except ValueError:
        logger.debug("hc event stream: non-JSON line")
        return None
    return obj if isinstance(obj, dict) else None


def _validated_ack(ack: bytes) -> Mapping[str, object] | None:
    """Return the ack's result when it establishes a live subscription."""
    try:
        payload = json.loads(ack) if ack else None
    except ValueError:
        payload = None
    if not isinstance(payload, dict) or "error" in payload:
        logger.warning("hc events.subscribe rejected subscription: %r", payload)
        return None
    result = payload.get("result")
    if not isinstance(result, Mapping) or _seq_of(result) is None:
        logger.warning("hc events.subscribe returned an invalid acknowledgement")
        return None
    return result


def _classify_line(obj: Mapping[str, object]) -> tuple[str, Mapping[str, object]]:
    """Sort one decoded stream line into a tag plus its payload.

    ``event`` lines carry a params mapping (a ``missed`` one is a re-sentinel);
    a raw snapshot object (the CLI's first-line shape, no ``method`` wrapper)
    arriving mid-stream re-primes the subscription the same way. Everything
    else, heartbeats included, is skipped.
    """
    method = obj.get("method")
    if method == "heartbeat":
        return "skip", {}
    if method == "event":
        params = obj.get("params")
        if not isinstance(params, Mapping):
            return "skip", {}
        if params.get("type") == "missed":
            return "resentinel", params
        return "event", params
    if _seq_of(obj) is not None and isinstance(obj.get("terminals"), list):
        return "resentinel", obj
    return "skip", {}


def translate_event(
    params: Mapping[str, object],
    watched: frozenset[str],
    provider_cache: MutableMapping[tuple[str, tuple[str, ...]], str],
) -> tuple[MuxEvent, ...]:
    """Map one ``event`` params dict to neutral events for watched addresses.

    ``status`` passes the program's own word through verbatim (the five
    documented words stay raw; an unknown word becomes ``"unknown"`` so the
    status cache always learns); the four death kinds map to ``window_died``;
    ``foreground`` only evicts the classified provider memo (the argv
    changed, the memo for the old argv is dead weight). The eviction runs
    before the watched filter so unwatched terminals evict too: the memo is
    keyed by ``(address, argv)`` and self-corrects on the next listing
    either way, so this stays memory hygiene. Unknown kinds and foreign
    addresses never escape this function: the wire emits kinds the schema
    does not list (``foreground`` was observed live), so additive kinds must
    stay inert.
    """
    address = params.get("terminal")
    if not isinstance(address, str):
        return ()
    kind = params.get("type")
    if kind == "foreground":
        for stale in [key for key in provider_cache if key[0] == address]:
            del provider_cache[stale]
        return ()
    if address not in watched:
        return ()
    if kind == "status":
        data = params.get("data")
        status = _status_from_event(data if isinstance(data, Mapping) else {})
        if status is None:
            return ()
        return (MuxEvent(kind="agent_status", window_id=address, status=status),)
    if kind in _EVT_TERMINAL_DIED:
        return (MuxEvent(kind="window_died", window_id=address),)
    return ()


def _status_from_event(data: Mapping[str, object]) -> AgentStatus | None:
    """Build an ``AgentStatus`` from a status event's data record.

    A bare string is accepted so a shape change degrades to a word
    passthrough instead of dropping the event.
    """
    record: Mapping[str, object] = (
        {"state": data} if isinstance(data, str) else data
    )
    return status_from_record(record, word_policy="collapse-unknown")


def status_from_record(
    status: Mapping[str, object], *, word_policy: StatusWordPolicy
) -> AgentStatus | None:
    """Project one OSC 7501 status record into an ``AgentStatus``.

    The single status decode for both consumers. ``word_policy`` is explicit
    per path: the cold path (``terminal.get``) passes the program's own word
    through verbatim, the push path collapses an unrecognized word to
    ``"unknown"`` so the status cache always learns a fresh state instead of
    trusting a word no consumer recognizes. Returns None when the record
    carries no usable state word.
    """
    state = status.get("state")
    if not isinstance(state, str) or not state.strip():
        return None
    word = state.strip()
    if word_policy == "collapse-unknown" and word not in _KNOWN_STATUS_WORDS:
        word = "unknown"
    return AgentStatus(
        state=word,
        custom_status=_custom_status(word, status.get("kind"), status.get("msg")),
    )


def _custom_status(word: str, kind: object, msg: object) -> str:
    """A blocked status naming a dialog kind surfaces the kind, else the message."""
    if word == "blocked" and isinstance(kind, str) and kind in _EVT_BLOCKED_KINDS:
        return kind
    if isinstance(msg, str) and msg.strip():
        return msg.strip()
    return ""
