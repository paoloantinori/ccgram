"""hc (herdr-core) backend for the Multiplexer contract, via the core's socket API.

Anti-corruption layer over herdr-core's JSON-RPC unix socket. Every hc JSON
shape (``Terminal`` / ``Status`` / ``ReadResult`` / ``RunResult`` / event
params) and every ``t``-address stays **private** to this module and its two
satellites (``hc_events``, top-level ``hc_targets``); callers see only the
neutral value types from ``multiplexer.base``.

Identity: the terminal address IS the durable target. No digest is minted and
no guarded composite exists because hc has one program per terminal and
addresses are stable forever on their core (hc 0.1.22), so a second identity
would only add a reconciliation validator and a hook derivation to keep in
sync. Remote-machine addresses (``machine/t7``) are listed for completeness
but never adopted or targeted.

Operations speak the socket directly (there is no CLI-argv vocabulary to
translate; the injectable seam is the transport itself). Creation scrubs
every foreign identity var from the resolver's inventory because the core
re-injects its own environment into every terminal it spawns (probe
2026-12-10): an hc daemon started from tmux or herdr would otherwise stamp
a stale ``TMUX_PANE``/``HERDR_PANE_ID`` into every child, which the
self-identify resolver would misattribute.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import socket
import string
from collections import Counter
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Mapping,
    Sequence,
)
from dataclasses import dataclass
from pathlib import Path

import structlog

from ..utils import ccgram_dir
from ..hc_targets import (
    HC_CREATION_LABEL_KEY,
    HC_NAME_LABEL_KEY,
    HC_PROVIDER_LABEL_KEY,
    HC_TOPIC_LABEL_KEY,
    HcMalformedLabelError,
    decode_topic_label,
    derive_topic_owner,
    encode_topic_label,
    is_hc_terminal_address,
    is_topic_owner,
    resolve_socket_path,
    sanitize_terminal_name,
)
from ..topic_mark_types import TopicMarkWriteGuard, TopicMarkWriteWitness
from . import native_process, topic_mark_transport
from .self_identify import IDENTITY_ENV_VARS
from .base import (
    AgentStatus,
    CaptureResult,
    ForegroundInfo,
    MultiplexerCapabilities,
    MuxEvent,
    PaneDims,
    PaneInfo,
    TopicTargetResult,
    WindowRef,
    WorkspaceRef,
)
from .hc_core_pin import (
    CorePinError,
    CorePinStore,
    core_mismatch_remedy,
    extract_core_id,
)
from .hc_events import (
    is_hc_subscribed_sentinel,
    open_event_stream,
    status_from_record,
    translate_event,
)
from .jsonrpc_socket import SocketRpcError, request as rpc_request
from .topic_mapping import format_agent_topic_prefix

__all__ = [
    "HC_SUPPORTED_GENERATIONS",
    "HcCoreMismatchError",
    "HcError",
    "HcManager",
    "HcMalformedRecordError",
]

logger = structlog.get_logger()

# Supported hello generations. Like herdr's protocol range, the number is
# diagnostic: schemas stay checked per call and an unknown generation warns
# but continues, so a core update degrades loudly instead of gating the bot.
HC_CORE_GENERATION = 1
HC_SUPPORTED_GENERATIONS = frozenset({HC_CORE_GENERATION})

_HC_CAPABILITIES = MultiplexerCapabilities(
    name="hc",
    ids_stable_across_restart=True,
    exposes_pane_tty=False,
    native_agent_status=True,
    read_max_lines=None,
    self_identify_env="HC_TERMINAL_ID",
    supports_event_stream=True,
    native_worktrees=False,
    supports_display_name_rebind=True,
    recovers_stale_ids_by_name=False,
    supports_workspace_selection=False,
    native_topic_targets=True,
    supports_shell_prompt_markers=False,
)

# Transport contract: ``(socket_path, method, params) -> JSON-RPC envelope``,
# raising ``SocketRpcError``. Injectable for tests so every method fakes at
# the wire boundary without a socket.
HcTransport = Callable[[str, str, Mapping[str, object]], "Awaitable[dict]"]

# Stream-opener contract: ``socket_path -> async iterator of event dicts``.
HcStreamOpener = Callable[[str], "AsyncGenerator[dict, None]"]

_STREAM_BACKOFF_BASE = 1.0
_STREAM_BACKOFF_MAX = 30.0
_CALL_TIMEOUT_SECONDS = 8.0

# The address is authoritative at creation; this budget only waits for the
# holder to report the terminal live (``spawn_pending`` past budget fails).
_CREATION_LIVE_TIMEOUT_SECONDS = 5.0
_CREATION_POLL_INTERVAL_SECONDS = 0.5

# hc has no paste-without-submit primitive: a literal ``enter=False`` text is
# approximated through per-character keys and refuses beyond this cap.
_KEYS_TEXT_MAX = 256

# The core re-injects its own environment into every terminal it spawns
# (probe 2026-12-10), so every foreign identity var from the resolver's
# inventory is cleared at creation: a daemon started from tmux or herdr
# otherwise stamps a stale TMUX_PANE/HERDR_PANE_ID into ccgram's children.
# An empty string is the deletion form for env overrides (``null`` is
# invalid_params, probe 2026-12-10), and every dispatch site tests
# truthiness, so "" reads as absent downstream.
IDENTITY_SCRUB_ENV: dict[str, str] = {
    var: "" for var in IDENTITY_ENV_VARS if var != "HC_TERMINAL_ID"
}

# tmux key vocabulary (callers send these with ``literal=False``) to hc's
# lowercase names. Unmapped tokens pass through; hc refuses unknown names
# loudly, which is the honest failure for a caller sending garbage.
# ``M-Enter`` (Pi follow-ups) and ``DC`` (the public key-action grammar) are
# probed refusals as raw spellings and accepted translated (2026-12-11).
_KEY_ALIASES: Mapping[str, str] = {
    "Enter": "enter",
    "Escape": "esc",
    "Tab": "tab",
    "Space": "space",
    "BSpace": "backspace",
    "BTab": "shift+tab",
    "S-Tab": "shift+tab",
    "S-Enter": "shift+enter",
    "M-Enter": "alt+enter",
    "Up": "up",
    "Down": "down",
    "Left": "left",
    "Right": "right",
    "Home": "home",
    "End": "end",
    "PageUp": "pageup",
    "PageDown": "pagedown",
    "PPage": "pageup",
    "NPage": "pagedown",
    "Delete": "delete",
    "DC": "delete",
    "Insert": "insert",
}

# The per-character compose path (``enter=False``) bypasses ``_KEY_ALIASES``:
# the daemon refuses the raw ``" "`` and ``"\t"`` spellings and accepts the
# names ``space`` and ``tab`` (probed 2026-12-11), so characters translate
# themselves before reaching ``terminal.keys``.
_CHAR_KEY_NAMES: Mapping[str, str] = {" ": "space", "\t": "tab"}

# Characters the compose path can type, probed on hc 0.1.22: ASCII letters
# and digits, the punctuation ``- . ' ` , ; / = \ [ ]``, and the mapped
# space/tab names. Everything else probed is an ``unknown key`` refusal
# (``+``, ``_``, ``!``, ``(``, ``:``, ``?`` and accented letters), so the
# compose scan rejects such texts whole before the first key is sent.
_COMPOSE_KEY_CHARS = (
    frozenset(string.ascii_letters + string.digits)
    | frozenset("-.'`,;/=\\[]")
    | frozenset(_CHAR_KEY_NAMES)
)

_CONTROL_CHORD_LEN = 3


@dataclass(frozen=True)
class _HcTerminalRecord:
    """One parsed Terminal record; private, never leaves this module."""

    address: str
    name: str
    cwd: str
    cols: int
    rows: int
    argv: tuple[str, ...]
    fg_name: str
    fg_pid: int
    fg_cwd: str
    labels: Mapping[str, str]
    remote: bool
    state: str
    reported: bool
    status: Mapping[str, object] | None


@dataclass(frozen=True)
class _HcTopicMark:
    address: str
    owner: str
    marked: bool


class HcError(RuntimeError):
    """A hc socket call failed, or a creation transaction was rolled back."""


class HcMalformedRecordError(HcError):
    """A Terminal record is not safe to use as a session target."""


class HcCoreMismatchError(HcError):
    """The daemon answering is not the core the bridge pinned on first contact."""


# Everything a transport call can fail with: the socket transport's own error,
# an unresolvable path, and the JSON/OS failures the default transport wraps.
# One name so the seam's failure contract is spelled once.
_SOCKET_FAILURES = (SocketRpcError, HcError, ValueError, OSError)

# Methods that only read. They are fenced like every other method but never
# create the core pin: only what the bridge alone issues (sends, keys, kill,
# rm, run, label writes, the event stream, anything unknown) pins on first
# contact, so ``ccgram status`` or doctor cannot pin a core by accident.
_READ_ONLY_METHODS = frozenset({"terminal.list", "terminal.get", "terminal.read"})


def _string(value: object) -> str:
    return value if isinstance(value, str) else ""


def _labels_of(value: object) -> Mapping[str, str]:
    if not isinstance(value, Mapping):
        raise HcMalformedRecordError("terminal labels are not an object")
    labels: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, str):
            raise HcMalformedRecordError("terminal label is not key=value strings")
        labels[key] = item
    return labels


def _parse_address(entry: Mapping[str, object]) -> str:
    address = entry.get("address")
    if not isinstance(address, str) or not address:
        raise HcMalformedRecordError("terminal record has no address")
    if "/" not in address and not is_hc_terminal_address(address):
        raise HcMalformedRecordError(
            f"terminal address is not a local t-address: {address}"
        )
    return address


def _parse_foreground(
    value: object,
) -> tuple[tuple[str, ...], str, int, str]:
    """Parse the Foreground record; empty when the terminal reports none."""
    if value is None:
        return (), "", 0, ""
    if not isinstance(value, Mapping):
        raise HcMalformedRecordError("terminal foreground is not an object")
    raw_argv = value.get("argv")
    pid = value.get("pid")
    cwd = value.get("cwd")
    if (
        not isinstance(raw_argv, list)
        or not all(isinstance(part, str) for part in raw_argv)
        or not isinstance(pid, int)
        or isinstance(pid, bool)
        or not isinstance(cwd, str)
    ):
        raise HcMalformedRecordError("terminal foreground is malformed")
    return tuple(raw_argv), _string(value.get("name")), pid, cwd


def _parse_terminal(entry: object) -> _HcTerminalRecord:
    """Parse one Terminal record, raising on anything unsafe to address."""
    if not isinstance(entry, Mapping):
        raise HcMalformedRecordError("terminal record is not an object")
    address = _parse_address(entry)
    name = entry.get("name")
    if name is not None and not isinstance(name, str):
        raise HcMalformedRecordError("terminal name is not a string")
    cwd = entry.get("cwd")
    if not isinstance(cwd, str):
        raise HcMalformedRecordError("terminal cwd is not a string")
    cols, rows = entry.get("cols"), entry.get("rows")
    if not isinstance(cols, int) or isinstance(cols, bool):
        raise HcMalformedRecordError("terminal cols is not an integer")
    if not isinstance(rows, int) or isinstance(rows, bool):
        raise HcMalformedRecordError("terminal rows is not an integer")
    argv, fg_name, fg_pid, fg_cwd = _parse_foreground(entry.get("foreground"))
    state = entry.get("state")
    if state not in ("live", "finished"):
        raise HcMalformedRecordError(f"terminal state is unknown: {state!r}")
    # Absent means the terminal never reported a status (the flag is not in
    # the schema's required list); a present non-boolean is malformed.
    reported = entry.get("reported", False)
    if not isinstance(reported, bool):
        raise HcMalformedRecordError("terminal reported flag is not a boolean")
    status = entry.get("status")
    if status is not None and not isinstance(status, Mapping):
        raise HcMalformedRecordError("terminal status is not an object")
    return _HcTerminalRecord(
        address=address,
        name=name or "",
        cwd=cwd,
        cols=cols,
        rows=rows,
        argv=argv,
        fg_name=fg_name,
        fg_pid=fg_pid,
        fg_cwd=fg_cwd,
        labels=_labels_of(entry.get("labels")),
        remote="/" in address,
        state=state,
        reported=reported,
        status=status,
    )


def _classify_argv(argv: tuple[str, ...]) -> str:
    # Lazy: providers reach back into the multiplexer seam, so a module-level
    # import here would close the loop.
    from ..providers.process_detection import classify_provider_from_argv

    return classify_provider_from_argv(list(argv))


def _error_kind(exc: BaseException) -> str | None:
    """The remote error's ``data.kind``, when the transport carried one."""
    data = getattr(exc, "data", None)
    if isinstance(data, Mapping):
        kind = data.get("kind")
        if isinstance(kind, str):
            return kind
    return None


def _refusal_blames_the_name(exc: BaseException, name: str) -> bool:
    """Whether a ``terminal.run`` refusal blames *name* (retry unnamed).

    Both probed refusal shapes quote the offending name: kind
    ``name_taken`` means a live terminal holds it, kind ``invalid_params``
    with ``bad name "x"`` means the core's name grammar refuses it. Any
    other invalid_params (line, cwd, env) never quotes the name, so it
    fails without a retry.
    """
    if _error_kind(exc) == "name_taken" or "already named" in str(exc):
        return True
    return "bad name" in str(exc) and f'"{name}"' in str(exc)


def _names_absence(exc: BaseException, address: str) -> bool:
    """Whether *exc* is hc's refusal for *address* already gone.

    Design D14: the refusal must name THIS address. ``data.kind ==
    "not_found"`` is necessary but not sufficient, so the address must also
    appear quoted in the message (probed 2026-12-11: ``terminal.get`` on a
    never-known or fully removed terminal answers ``no terminal "t1d"``;
    the refusal's ``data`` carries no address field). A refusal that does
    not name the address quoted (``t2`` is a prefix of ``t2c`` in message
    text) stays unknown: the caller's None path.
    """
    message = getattr(exc, "message", "")
    if not isinstance(message, str):
        return False
    named = f'"{address}"' in message
    if _error_kind(exc) == "not_found":
        return named
    return named and "no terminal" in message


def _key_names(tokens: Sequence[str]) -> list[str]:
    """Translate tmux key tokens to hc key names (chords included)."""
    names: list[str] = []
    for token in tokens:
        if not token:
            continue
        mapped = _KEY_ALIASES.get(token)
        if mapped is not None:
            names.append(mapped)
        elif token.startswith("C-") and len(token) == _CONTROL_CHORD_LEN:
            names.append("ctrl+" + token[2].lower())
        elif token.startswith("M-") and len(token) == _CONTROL_CHORD_LEN:
            names.append("alt+" + token[2].lower())
        else:
            names.append(token)
    return names


class HcManager:
    """hc backend satisfying the ``Multiplexer`` Protocol.

    Returns the neutral value types and exposes ``capabilities``. All hc JSON
    parsing is private; methods return ``None``/``[]``/``False`` on failure
    exactly like the tmux and herdr backends, so callers gate on the result,
    never on an hc-specific error type.
    """

    @property
    def capabilities(self) -> MultiplexerCapabilities:
        """Return the static capability declaration for the hc backend."""
        return _HC_CAPABILITIES

    def __init__(
        self,
        *,
        socket_path: str | None = None,
        binary: str = "hc",
        transport: HcTransport | None = None,
        stream_opener: HcStreamOpener | None = None,
        own_terminal_id: str | None = None,
        core_pin: CorePinStore | None = None,
    ) -> None:
        """Build the backend without touching the socket (I/O-free).

        Args:
            socket_path: hc daemon socket; resolved at call time from
                ``$CCGRAM_HC_SOCKET`` / ``$HC_TERMINAL_SOCKET`` / the
                conventional runtime path when unset.
            binary: the ``hc`` executable, for native-write attestation.
            transport: async ``(socket_path, method, params) -> envelope``
                override for tests.
            stream_opener: event-stream opener override for tests; defaults to
                the live unix-socket reader (``open_event_stream``).
            own_terminal_id: the terminal the bridge itself runs in, excluded
                from listings; defaults to ``$HC_TERMINAL_ID``.
            core_pin: the core identity pin; defaults to
                ``$CCGRAM_DIR/hc_core_pin.json`` (resolved at first use).
        """
        self._socket_path = socket_path or ""
        # Absolute when resolvable so native attestation subprocesses take the
        # fork-free posix_spawn path (same rationale as the herdr backend).
        self._binary = shutil.which(binary) or binary
        self._transport: HcTransport = transport or self._socket_transport
        self._open_stream: HcStreamOpener = stream_opener or open_event_stream
        self._own_terminal_id = (
            own_terminal_id
            if own_terminal_id is not None
            else os.environ.get("HC_TERMINAL_ID", "")
        ).casefold()
        self._provider_cache: dict[tuple[str, tuple[str, ...]], str] = {}
        self._owner_cache: dict[tuple[str, str], str] = {}
        self._core_pin = core_pin or CorePinStore()
        # The core id of the last successful pin check, None while unverified.
        self._verified_core: str | None = None
        self._logged_mismatch: tuple[str, str] | None = None

    # ── transport plumbing (private) ───────────────────────────────────

    async def _resolve_socket_path(self) -> str:
        if not self._socket_path:
            self._socket_path = resolve_socket_path(os.environ)
        return self._socket_path

    async def _socket_transport(
        self, socket_path: str, method: str, params: Mapping[str, object]
    ) -> dict:
        return await rpc_request(
            socket_path, method, params, timeout=_CALL_TIMEOUT_SECONDS
        )

    async def _call(self, method: str, params: Mapping[str, object]) -> dict | None:
        """One socket method; the ``result`` dict, or None on failure.

        None on a transport failure, an error envelope, or a non-object
        result; logged at debug. Callers gate on the result, never on hc
        error types (the tmux/herdr contract).
        """
        try:
            payload = await self._guarded(method, params)
        except _SOCKET_FAILURES as exc:
            logger.debug("hc call failed", method=method, err=str(exc))
            return None
        result = payload.get("result")
        return result if isinstance(result, dict) else None

    async def _hello(self) -> dict | None:
        """One unfenced ``hello``: reachability only, never an identity."""
        return await self._call("hello", {})

    async def _guarded(self, method: str, params: Mapping[str, object]) -> dict:
        """The one door to the raw transport, behind the core identity fence.

        Every method except ``hello`` is preceded by a fresh identity check.
        There is deliberately no cached verification: each call opens its own
        connection, so a wiped core restarted between two polls fails no call
        and a cache would let it answer (a confirmed ``not_found`` from the
        new core would read as the old terminal's death). One ``hello`` costs
        about 0.2 ms on the unix socket (measured 2026-12-11).
        """
        if method != "hello":
            await self._require_pinned_core(may_pin=method not in _READ_ONLY_METHODS)
        return await self._transport(await self._resolve_socket_path(), method, params)

    async def _require_pinned_core(self, *, may_pin: bool) -> None:
        """Fail closed unless the answering core is the pinned one.

        With no pin yet, *may_pin* callers (mutations and the event stream,
        which only the bridge issues) pin the observed id; reads pass unpinned
        so a diagnostic CLI never pins.

        Raises:
            HcCoreMismatchError: the core id differs from the pin.
            HcError: no core id, an unreadable pin, or a failed hello.
        """
        self._verified_core = None
        socket_path = await self._resolve_socket_path()
        payload = await self._transport(socket_path, "hello", {})
        observed = extract_core_id(payload.get("result"))
        if observed is None:
            raise HcError("hc hello carried no core id; refusing to act")
        try:
            pinned = self._core_pin.read()
            if pinned is None and may_pin:
                self._core_pin.write(observed)
        except CorePinError as exc:
            raise HcError(f"hc core pin unusable: {exc}") from exc
        if pinned is not None and pinned != observed:
            self._log_mismatch(pinned, observed, socket_path)
            raise HcCoreMismatchError(
                f"hc core identity changed (pinned {pinned}, observed "
                f"{observed}); run ccgram doctor"
            )
        self._verified_core = observed

    def _log_mismatch(self, pinned: str, observed: str, socket_path: str) -> None:
        """Warn once per distinct mismatch; repeats stay at debug."""
        if self._logged_mismatch == (pinned, observed):
            logger.debug("hc core identity mismatch", pinned=pinned, observed=observed)
            return
        self._logged_mismatch = (pinned, observed)
        logger.warning(
            "hc core identity changed; refusing every hc call",
            remedy=core_mismatch_remedy(self._core_pin.path, socket_path),
            pinned=pinned,
            observed=observed,
        )

    async def _core_identity_or_none(self) -> str | None:
        """The pinned-and-verified core id for mark owners, None when unknown."""
        if self._verified_core is None:
            try:
                await self._require_pinned_core(may_pin=False)
            except _SOCKET_FAILURES:
                return None
        return self._verified_core

    def _derived_owner(self, core: str, address: str) -> str:
        """Memoized ``derive_topic_owner`` (deterministic per core+address)."""
        key = (core, address)
        owner = self._owner_cache.get(key)
        if owner is None:
            owner = derive_topic_owner(core, address)
            self._owner_cache[key] = owner
        return owner

    # ── Multiplexer Protocol surface ───────────────────────────────────

    async def ensure_session(self) -> None:
        """Verify the hc daemon answers; warn but do not gate on generation.

        Raises:
            HcError: the socket is unreachable or hello is malformed.
        """
        result = await self._hello()
        if result is None:
            raise HcError(
                "cannot reach the hc daemon; set CCGRAM_HC_SOCKET (or "
                "HC_TERMINAL_SOCKET) to the running herdr-core socket"
            )
        generation = result.get("generation")
        if (
            not isinstance(generation, int)
            or isinstance(generation, bool)
            or generation not in HC_SUPPORTED_GENERATIONS
        ):
            logger.warning(
                "hc core generation is unverified; continuing",
                generation=generation,
                supported=sorted(HC_SUPPORTED_GENERATIONS),
            )

    async def _list_records(self) -> list[_HcTerminalRecord] | None:
        """Parse one ``terminal.list``; None means the listing is unconfirmed.

        An empty list is a valid confirmed listing. Any malformed record, or
        one address appearing twice, makes the whole listing unknown: the
        terminals that did parse are live and may hold bindings, so answering
        with the parsed subset would read those bindings as dead (the herdr
        quarantine discipline; addresses are unique per core, so a duplicate
        is a shape we do not understand).
        """
        result = await self._call("terminal.list", {})
        if result is None:
            return None
        terminals = result.get("terminals")
        if not isinstance(terminals, list):
            logger.warning("hc terminal.list returned no terminals list")
            return None
        try:
            records = [_parse_terminal(entry) for entry in terminals]
        except HcMalformedRecordError:
            logger.warning("hc terminal.list contained a malformed record")
            return None
        if len({record.address for record in records}) != len(records):
            logger.warning("hc terminal.list contained a duplicate address")
            return None
        return records

    def _classify(self, record: _HcTerminalRecord) -> str:
        """Classify (and memoize) the record's foreground provider, '' if none.

        The memo is keyed by ``(address, argv)`` so it is a pure memo of
        ``classify(argv)``: the listing that reports a changed argv recomputes
        the provider on its own (the Herdr Mobile flow: a terminal first seen
        as a shell later runs an agent). The empty classification is cached
        too, so shells stop being reclassified on every poll second;
        foreground-event eviction is memory hygiene, not correctness.
        """
        key = (record.address, record.argv)
        provider = self._provider_cache.get(key)
        if provider is None:
            provider = _classify_argv(record.argv)
            self._provider_cache[key] = provider
        return provider

    def _is_eligible(self, record: _HcTerminalRecord, provider: str) -> bool:
        """Whether unattended discovery may adopt this terminal as a topic.

        Stamped per record on purpose, never derived from a capability flag
        (``topic_mapping`` documents the two bugs that caused). Excluded:
        remote machines, the bridge's own terminal, and anything that is not
        a known agent (a shell is listed and bindable by hand but never
        adopted unattended). The ccgram creation label admits a terminal even
        before its agent's argv settles. No underscore-prefix exclusion: the
        core's name grammar refuses names that do not start with a letter or
        digit (probed 2026-12-11), so a listing can never carry one.
        """
        if record.remote:
            return False
        if self._own_terminal_id and record.address.casefold() == self._own_terminal_id:
            return False
        if record.labels.get(HC_CREATION_LABEL_KEY) == "1":
            return True
        return bool(provider) and provider != "shell"

    def _record_to_ref(
        self,
        record: _HcTerminalRecord,
        *,
        topic_marked: bool | None,
        topic_mark_owner: str | None,
    ) -> WindowRef:
        provider = self._classify(record)
        display = record.labels.get(HC_NAME_LABEL_KEY) or record.name or record.address
        cwd_basename = Path(record.cwd).name or record.cwd or "hc"
        return WindowRef(
            window_id=record.address,
            # The cwd basename rides the workspace slot so family-rebind's
            # workspace-succession evidence (topic_mapping.workspace_segment)
            # keeps working without touching that code.
            window_name=format_agent_topic_prefix(
                cwd_basename, display, provider=provider
            ),
            cwd=record.cwd,
            pane_current_command=provider or record.fg_name,
            pane_tty="",
            pane_width=record.cols,
            pane_height=record.rows,
            topic_eligible=self._is_eligible(record, provider),
            topic_marked=topic_marked,
            topic_markable=True,
            topic_mark_owner=topic_mark_owner,
        )

    async def _project_records(
        self, records: Sequence[_HcTerminalRecord]
    ) -> list[WindowRef]:
        """Project records with the topic-mark snapshot stamped per window.

        One malformed reserved label poisons the whole listing's marks (every
        ``topic_marked=None``: never an admission), and one owner appearing on
        more than one terminal nulls marked/owner on its holders. Unmarked
        healthy terminals expose the derived owner so witnesses exist before
        any write (herdr parity); the derivation needs the hello core
        identity, and when that is unavailable the owner stays None
        (unconfirmed) rather than fabricated.
        """
        marks: dict[str, _HcTopicMark] = {}
        owner_counts: Counter[str] = Counter()
        poisoned = False
        for record in records:
            try:
                owner, marked = decode_topic_label(record.labels)
            except HcMalformedLabelError:
                logger.warning("hc listing carries a malformed reserved label")
                poisoned = True
                break
            if owner is None:
                continue
            marks[record.address] = _HcTopicMark(record.address, owner, marked)
            owner_counts[owner] += 1
        core = await self._core_identity_or_none()
        refs: list[WindowRef] = []
        for record in records:
            mark = marks.get(record.address)
            if poisoned or mark is not None and owner_counts[mark.owner] > 1:
                marked, owner = None, None
            elif mark is not None:
                marked, owner = mark.marked, mark.owner
            else:
                marked = False
                owner = (
                    self._derived_owner(core, record.address)
                    if core is not None
                    else None
                )
            refs.append(
                self._record_to_ref(record, topic_marked=marked, topic_mark_owner=owner)
            )
        return refs

    async def list_windows(self) -> list[WindowRef]:
        """The picker view: eligible terminals only, [] when unknown."""
        records = await self._list_records()
        if records is None:
            return []
        refs = await self._project_records(records)
        return [ref for ref in refs if ref.topic_eligible]

    async def list_windows_for_reconciliation(self) -> list[WindowRef] | None:
        """Every live terminal (remote included, stamped ineligible), or None."""
        records = await self._list_records()
        if records is None:
            return None
        return await self._project_records(records)

    async def find_window_by_id(self, window_id: str) -> WindowRef | None:
        """Resolve one address through the same poisoned-aware listing."""
        if not is_hc_terminal_address(window_id):
            return None
        refs = await self.list_windows_for_reconciliation()
        if refs is None:
            return None
        return next((ref for ref in refs if ref.matches(window_id)), None)

    async def _probe_transport(
        self, method: str, address: str
    ) -> tuple[dict | None, bool]:
        """One raw per-terminal call; ``(payload, confirmed_absent)``.

        The shared refusal block for the two single-terminal probes
        (``terminal.get`` / ``terminal.kill``): a refusal that confirms the
        terminal gone (``_names_absence``) reports ``confirmed_absent``, any
        other failure or refusal leaves the payload None with absence
        unconfirmed. Each caller keeps its own polarity for both outcomes.
        """
        try:
            payload = await self._guarded(method, {"terminal": address})
        except _SOCKET_FAILURES as exc:
            if _names_absence(exc, address):
                return None, True
            logger.debug("hc %s failed", method, address=address, err=str(exc))
            return None, False
        return payload, False

    async def window_exists(self, window_id: str) -> bool | None:
        """Targeted probe: True live, False gone, None when it cannot say.

        A ``not_found`` refusal naming this address quoted (probed:
        ``no terminal "t1d"``) is a confirmed absence; a transport failure,
        any other refusal, or one naming a different terminal is never one.
        """
        if not is_hc_terminal_address(window_id):
            return None
        payload, absent = await self._probe_transport("terminal.get", window_id)
        if payload is None:
            return False if absent else None
        result = payload.get("result")
        if not isinstance(result, dict):
            return None
        state = result.get("state")
        if state == "live":
            return True
        if state == "finished":
            return False
        return None

    async def _get_parsed(self, window_id: str) -> _HcTerminalRecord | None:
        """One ``terminal.get`` parsed; None on failure or malformed shape."""
        result = await self._call("terminal.get", {"terminal": window_id})
        if result is None:
            return None
        try:
            return _parse_terminal(result)
        except HcMalformedRecordError:
            return None

    # ── reads ──────────────────────────────────────────────────────────

    async def _read(self, window_id: str, lines: int) -> CaptureResult | None:
        result = await self._call(
            "terminal.read", {"terminal": window_id, "lines": lines}
        )
        if result is None:
            return None
        text = result.get("text")
        complete = result.get("complete")
        if not isinstance(text, str) or not isinstance(complete, bool):
            return None
        return CaptureResult(text=text, truncated=not complete)

    async def capture_scrollback(
        self, window_id: str, lines: int = 200
    ) -> CaptureResult | None:
        """Read the screen plus history; hc history is unclamped."""
        if not is_hc_terminal_address(window_id):
            return None
        return await self._read(window_id, lines)

    async def capture_pane(self, window_id: str, with_ansi: bool = False) -> str | None:
        """Read the visible screen (ANSI is stripped by hc; flag ignored)."""
        del with_ansi
        if not is_hc_terminal_address(window_id):
            return None
        result = await self._read(window_id, 0)
        return result.text.strip() or None if result is not None else None

    async def capture_pane_scrollback(
        self, window_id: str, history: int = 200
    ) -> str | None:
        result = await self.capture_scrollback(window_id, lines=history)
        return result.text.strip() or None if result is not None else None

    async def capture_pane_by_id(
        self,
        pane_id: str,
        *,
        with_ansi: bool = False,
        window_id: str | None = None,
    ) -> str | None:
        """Reject raw pane locators; only a terminal address may authorize a read."""
        if window_id is None or pane_id != window_id:
            logger.warning("Rejected raw hc pane read")
            return None
        return await self.capture_pane(window_id, with_ansi=with_ansi)

    async def pane_dims(self, window_id: str) -> PaneDims | None:
        if not is_hc_terminal_address(window_id):
            return None
        record = await self._get_parsed(window_id)
        if record is None:
            return None
        return PaneDims(width=record.cols, height=record.rows)

    async def foreground(self, window_id: str) -> ForegroundInfo | None:
        """The terminal's foreground process; the capability declares no tty."""
        if not is_hc_terminal_address(window_id):
            return None
        record = await self._get_parsed(window_id)
        if record is None or record.state != "live" or not record.argv:
            return None
        # hc's pid is the foreground process group's leader, so pgid mirrors it.
        return ForegroundInfo(
            pid=record.fg_pid,
            pgid=record.fg_pid,
            argv=list(record.argv),
            cwd=record.fg_cwd,
            tty="",
        )

    async def agent_status(self, window_id: str) -> AgentStatus | None:
        """The program's own OSC 7501 word, or None to fall back to scraping.

        The word passes through verbatim (hc's own vocabulary, ``error``
        included); the derivation itself is the single status decode in
        ``hc_events.status_from_record``.
        """
        if not is_hc_terminal_address(window_id):
            return None
        record = await self._get_parsed(window_id)
        if record is None:
            return None
        return self._status_of_record(record)

    def _status_of_record(self, record: _HcTerminalRecord) -> AgentStatus | None:
        """The record's own OSC 7501 word projected with the classified agent."""
        if record.state != "live" or not record.reported or record.status is None:
            return None
        status = status_from_record(record.status, word_policy="verbatim")
        if status is None:
            return None
        return AgentStatus(
            state=status.state,
            agent=self._classify(record),
            custom_status=status.custom_status,
        )

    async def get_pane_title(self, window_id: str) -> str:
        """Return ``ccgram:<provider>`` from the provider label, or ''."""
        if not is_hc_terminal_address(window_id):
            return ""
        record = await self._get_parsed(window_id)
        if record is None:
            return ""
        stamped = record.labels.get(HC_PROVIDER_LABEL_KEY, "")
        return f"ccgram:{stamped}" if stamped else ""

    async def stamp_pane_title(self, window_id: str, provider_name: str) -> None:
        """Record the provider on a reserved label (hc titles are the program's own)."""
        if not is_hc_terminal_address(window_id):
            return
        await self._call(
            "terminal.label",
            {"terminal": window_id, "labels": {HC_PROVIDER_LABEL_KEY: provider_name}},
        )

    # ── input ──────────────────────────────────────────────────────────

    async def send(
        self,
        window_id: str,
        text: str,
        *,
        enter: bool = True,
        literal: bool = True,
        raw: bool = False,
    ) -> bool:
        """Paste text (force), press named keys, or both.

        ``force: true`` on every literal submit is a decision: ccgram's
        interactive answering is blocked-program input by definition, hc's
        own ``--force`` help names that dialog case, and Status.kind is
        nullable so kind-gating would refuse unclassified prompts. A person's
        draft still holds the send up to hc's draft_wait. ``raw`` is deleted:
        hc's paste+Enter is native, so no ccgram-side TUI workaround exists
        to bypass.

        ``enter=False`` composes per-character key names, which the daemon
        accepts only for the ASCII key-name charset (``_COMPOSE_KEY_CHARS``,
        probed): the first untypable character (accented letters, ``+``,
        ``_``, ...) fails the whole call up front, before anything is sent.
        Full text needs ``enter=True``.
        """
        del raw
        if not is_hc_terminal_address(window_id):
            return False
        if literal:
            return await self._send_literal(window_id, text, enter=enter)
        keys = _key_names(text.split())
        if enter:
            keys.append("enter")
        return bool(keys) and await self._press_keys(window_id, keys)

    async def _send_literal(self, window_id: str, text: str, *, enter: bool) -> bool:
        if enter:
            result = await self._call(
                "terminal.send",
                {"terminal": window_id, "text": text, "force": True},
            )
            return result is not None
        if not text or len(text) > _KEYS_TEXT_MAX or "\n" in text:
            # hc has no paste-without-submit primitive; keys approximate the
            # compose path and refuse honestly beyond the cap or on newlines.
            return False
        unsupported = next(
            (i for i, ch in enumerate(text) if ch not in _COMPOSE_KEY_CHARS),
            None,
        )
        if unsupported is not None:
            logger.warning(
                "hc compose path cannot type a character; use enter=True",
                window_id=window_id,
                index=unsupported,
                char=repr(text[unsupported]),
            )
            return False
        return await self._press_keys(
            window_id, [_CHAR_KEY_NAMES.get(ch, ch) for ch in text]
        )

    async def _press_keys(self, window_id: str, keys: Sequence[str]) -> bool:
        result = await self._call(
            "terminal.keys", {"terminal": window_id, "keys": list(keys)}
        )
        return result is not None

    async def send_to_pane(
        self,
        pane_id: str,
        text: str,
        *,
        enter: bool = True,
        literal: bool = True,
        window_id: str | None = None,
        raw: bool = True,
    ) -> bool:
        """Reject raw pane locators; only a terminal address may authorize a write."""
        if window_id is None or pane_id != window_id:
            logger.warning("Rejected raw hc pane write")
            return False
        return await self.send(window_id, text, enter=enter, literal=literal, raw=raw)

    async def send_keys(
        self,
        window_id: str,
        text: str,
        enter: bool = True,
        literal: bool = True,
        *,
        raw: bool = False,
    ) -> bool:
        """Legacy alias of ``send``."""
        return await self.send(window_id, text, enter=enter, literal=literal, raw=raw)

    async def send_keys_to_pane(
        self,
        pane_id: str,
        text: str,
        *,
        enter: bool = True,
        literal: bool = True,
        window_id: str | None = None,
    ) -> bool:
        """Legacy alias of ``send_to_pane``."""
        return await self.send_to_pane(
            pane_id, text, enter=enter, literal=literal, window_id=window_id
        )

    # ── lifecycle ──────────────────────────────────────────────────────

    async def kill_window(self, window_id: str) -> bool:
        """Kill the terminal; a refusal confirming it gone counts as success.

        ccgram-created terminals carry ``rm: true`` and self-remove on exit.
        ``terminal.get`` after that race answers the quoted ``not_found``
        spelling, which still confirms absence; the unquoted kill-response
        spelling (``t2k was removed``, probed) does not name the address
        quoted, so that race reports failure and the poll's liveness
        backstop owns the cleanup instead.
        """
        if not is_hc_terminal_address(window_id):
            return False
        payload, absent = await self._probe_transport("terminal.kill", window_id)
        if payload is None:
            return absent
        return isinstance(payload.get("result"), dict)

    async def rename_window(self, window_id: str, new_name: str) -> bool:
        """Write the display rename on the reserved label, not the native name.

        Native names are unique among live terminals, so a rename through
        them could collide; the label is free-form and collision-free, and
        the listing projection prefers it over the stable creation slug.
        """
        if not is_hc_terminal_address(window_id):
            return False
        name = sanitize_terminal_name(new_name)
        if name is None:
            return False
        result = await self._call(
            "terminal.label",
            {"terminal": window_id, "labels": {HC_NAME_LABEL_KEY: name}},
        )
        return result is not None

    async def list_panes(self, window_id: str) -> list[PaneInfo]:
        """No pane handles: hc has one program per terminal, no sibling surface."""
        del window_id
        return []

    async def split_window(self, window_id: str) -> str | None:
        """Always None: hc exposes no sibling terminal handle (Protocol rule)."""
        del window_id
        return None

    async def list_workspaces(self) -> list[WorkspaceRef]:
        """hc has no workspace concept."""
        return []

    # ── creation ───────────────────────────────────────────────────────

    async def create_window(
        self,
        work_dir: str,
        window_name: str | None = None,
        start_agent: bool = True,
        agent_args: str = "",
        launch_command: str | None = None,
        *,
        workspace_id: str | None = None,
    ) -> tuple[bool, str, str, str]:
        """Compatibility tuple wrapper over ``create_topic_target``."""
        if not start_agent or not launch_command:
            return (False, "hc topic creation requires a sessionful agent", "", "")
        try:
            target = await self.create_topic_target(
                work_dir,
                launch_command=launch_command,
                workspace_id=workspace_id,
                window_name=window_name,
                agent_args=agent_args,
            )
        except HcError as exc:
            return (False, str(exc), "", "")
        return (
            True,
            f"Created hc terminal '{target.label}'",
            target.label,
            target.target_id,
        )

    async def create_topic_target(
        self,
        work_dir: str,
        *,
        launch_command: str | None,
        workspace_id: str | None,
        window_name: str | None = None,
        agent_args: str = "",
    ) -> TopicTargetResult:
        """Create one terminal and return its address as the durable target.

        The run response's address IS the identity, so there is no herdr-style
        identity wait; what is still verified is liveness (a bounded poll for
        ``state == "live"`` past ``spawn_pending``). Every failure after the
        address exists rolls back exactly that terminal (kill then rm), never
        anything else: hc has no owned workspaces or tabs to nest.
        """
        if workspace_id is not None:
            raise HcError("hc has no workspaces; workspace_id must be None")
        path = Path(work_dir).expanduser()
        if not path.is_dir():
            raise HcError(f"Directory does not exist: {work_dir}")
        if not launch_command:
            raise HcError("hc topic creation requires a launch command")
        line = f"{launch_command} {agent_args}".strip()
        name = sanitize_terminal_name(window_name)
        address, named = await self._spawn_terminal(line, str(path), name)
        try:
            if not await self._await_live(address):
                raise HcError("hc terminal did not reach the live state")
        except BaseException:
            await self._rollback_terminal(address)
            raise
        label = named or address
        return TopicTargetResult(
            target_id=address, label=label, window_id=address, pane_id=""
        )

    async def _spawn_terminal(
        self, line: str, cwd: str, name: str | None
    ) -> tuple[str, str | None]:
        """Run ``terminal.run`` once (retrying a name-blaming refusal unnamed)."""

        def params(named: str | None) -> dict[str, object]:
            # TASK-72 gate 8 bis: carry this bridge's CCGRAM_DIR into every
            # terminal it creates, so the hooks inside write to THIS bridge's
            # session map regardless of the daemon's own environment. The
            # env passed to terminal.run prevails over the daemon's
            # re-injected environment for new keys (verified live 2026-12-27).
            request: dict[str, object] = {
                "line": line,
                "cwd": cwd,
                "labels": {HC_CREATION_LABEL_KEY: "1"},
                "no_notify": True,
                "rm": True,
                "env": {
                    **IDENTITY_SCRUB_ENV,
                    "CCGRAM_DIR": str(ccgram_dir()),
                },
            }
            if named:
                request["name"] = named
            return request

        result, name_refused = await self._try_run(params(name))
        if result is None and name is not None and name_refused:
            result, _refused = await self._try_run(params(None))
            name = None
        address = result.get("address") if result else None
        if not isinstance(address, str) or not is_hc_terminal_address(address):
            raise HcError("hc terminal.run failed or returned no terminal address")
        # The response's own name is the server truth (it echoes what it
        # assigned); the sanitized request is the fallback, the address last.
        assigned = result.get("name") if result else None
        return address, assigned if isinstance(assigned, str) and assigned else name

    async def _try_run(self, params: Mapping[str, object]) -> tuple[dict | None, bool]:
        """One ``terminal.run``; (result, whether the refusal blamed the name).

        Confirmed signals (probed 2026-12-11): ``data.kind == "name_taken"``
        with message ``a live terminal is already named "x"``, and
        ``data.kind == "invalid_params"`` with message ``bad name "_x": use
        1-32 of a-z 0-9 - _ . starting with a letter or digit, not shaped
        like an id (t7)``; the prose matches are fallbacks for refusal kinds
        not yet probed on the wire.
        """
        name = params.get("name")
        try:
            payload = await self._guarded("terminal.run", params)
        except HcCoreMismatchError:
            raise
        except _SOCKET_FAILURES as exc:
            blamed = _refusal_blames_the_name(
                exc, name if isinstance(name, str) else ""
            )
            if not blamed:
                logger.debug("hc terminal.run failed", err=str(exc))
            return None, blamed
        result = payload.get("result")
        return (result if isinstance(result, dict) else None), False

    async def _await_live(self, address: str) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _CREATION_LIVE_TIMEOUT_SECONDS
        while True:
            result = await self._call("terminal.get", {"terminal": address})
            if result is not None:
                state = result.get("state")
                if state == "live" and result.get("reason") != "spawn_pending":
                    return True
                if state == "finished":
                    return False
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(_CREATION_POLL_INTERVAL_SECONDS)

    async def _rollback_terminal(self, address: str) -> None:
        """Best-effort kill then rm of exactly the created terminal."""
        for method in ("terminal.kill", "terminal.rm"):
            with contextlib.suppress(Exception):
                await self._guarded(method, {"terminal": address})

    async def create_worktree_window(
        self,
        repo_path: str,
        worktree_path: str,
        branch: str,
        *,
        window_name: str | None = None,
        launch_command: str | None = None,
    ) -> tuple[bool, str, str, str]:
        """Not supported on hc (``native_worktrees`` is False)."""
        del repo_path, worktree_path, branch, window_name, launch_command
        return (False, "hc has no native worktrees", "", "")

    # ── events ─────────────────────────────────────────────────────────

    async def watch_events(
        self, window_ids: Sequence[str]
    ) -> AsyncGenerator[MuxEvent, None]:
        """Stream push events for *window_ids* (see ``Multiplexer.watch_events``).

        The sentinel resets the backoff and reprimes every watched terminal's
        current status once the subscription is live, from one listing
        (events arriving during the reprime are buffered by the socket). No
        herdr-style 5s locator reprime timer: hc addresses never move, and
        the subscription is address-keyed. The watched set is fixed per call;
        the consumer restarts this iterator when bindings change.
        """
        watched = frozenset(window_ids)
        backoff = _STREAM_BACKOFF_BASE
        while True:
            try:
                path = await self._resolve_socket_path()
                await self._require_pinned_core(may_pin=True)
                async with contextlib.aclosing(self._open_stream(path)) as stream:
                    async for obj in stream:
                        if is_hc_subscribed_sentinel(obj):
                            backoff = _STREAM_BACKOFF_BASE
                            for event in await self._reprime_statuses(watched):
                                yield event
                            continue
                        for event in translate_event(
                            obj, watched, self._provider_cache
                        ):
                            yield event
            except (OSError, SocketRpcError, HcError, ValueError) as exc:
                # ValueError mirrors _SOCKET_FAILURES: an unresolvable socket
                # path (HcUnresolvedSocketError) and an over-limit stream line
                # both land here so the backoff path owns the retry.
                logger.debug("hc event stream error: %s", exc)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, _STREAM_BACKOFF_MAX)

    async def _reprime_statuses(self, watched: frozenset[str]) -> list[MuxEvent]:
        """One listing projecting every watched terminal's current status.

        A failed or unconfirmable listing skips the reprime silently: the
        backoff path owns retries, and the status cache keeps its last-known
        words until a fresh listing or push event lands.
        """
        records = await self._list_records()
        if records is None:
            return []
        return [
            MuxEvent(kind="agent_status", window_id=record.address, status=status)
            for record in records
            if record.address in watched
            and (status := self._status_of_record(record)) is not None
        ]

    # ── topic marks ────────────────────────────────────────────────────

    async def set_topic_mark(
        self,
        window_id: str,
        marked: bool,
        *,
        owner: str | None = None,
        write_guard: TopicMarkWriteGuard | None = None,
    ) -> bool:
        """Set selection by exact owner on the reserved per-terminal label.

        The mark snapshot is the listing itself (labels ride every Terminal
        record), so owner resolution, duplicate detection and poisoning share
        one atomic answer. A desired state that already matches returns True
        without arming the guard: a no-op never settles a journal attempt.
        """
        if not is_hc_terminal_address(window_id) or (
            owner is not None and not is_topic_owner(owner)
        ):
            return False
        marks = await self._mark_snapshot()
        if marks is None:
            return False
        if owner is None:
            current = [mark for mark in marks if mark.address == window_id]
            if len(current) != 1 or current[0].owner is None:
                return False
            owner = current[0].owner
        matches = [mark for mark in marks if mark.owner == owner]
        if not matches:
            # A complete validated absence can confirm clear, never mark-on.
            return not marked
        if len(matches) != 1:
            return False
        mark = matches[0]
        if mark.marked == marked:
            return True
        return write_guard is not None and await self._write_topic_label(
            mark, marked, write_guard
        )

    async def _mark_snapshot(self) -> list[_HcTopicMark] | None:
        """Every terminal's owner (labelled or derived); None when unconfirmed.

        Duplicate addresses never reach here: ``_list_records`` already
        answers None for them.
        """
        records = await self._list_records()
        if records is None:
            return None
        core = await self._core_identity_or_none()
        marks: list[_HcTopicMark] = []
        for record in records:
            try:
                labelled, marked = decode_topic_label(record.labels)
            except HcMalformedLabelError:
                return None
            owner = labelled or (
                self._derived_owner(core, record.address) if core is not None else None
            )
            if owner is None:
                return None
            marks.append(_HcTopicMark(record.address, owner, marked))
        return marks

    async def _write_topic_label(
        self, mark: _HcTopicMark, marked: bool, write_guard: TopicMarkWriteGuard
    ) -> bool:
        """One guarded ``terminal.label`` write with verified readback.

        The inputs are closed-grammar (address regex, 32-hex owner, bounded
        label value) and the transport enforces ``MAX_FRAME_BYTES`` at
        encode, so no size guard runs here.
        """
        value = encode_topic_label(mark.owner, marked)
        params: Mapping[str, object] = {
            "terminal": mark.address,
            "labels": {HC_TOPIC_LABEL_KEY: value},
        }
        witness: TopicMarkWriteWitness | None = None
        try:
            path = await self._resolve_socket_path()
            await self._require_pinned_core(may_pin=True)

            def before_send(connection: socket.socket) -> None:
                nonlocal witness
                witness = topic_mark_transport.witness_for_connection(
                    connection, backend="hc", binary=self._binary, socket_path=path
                )
                if witness is None:
                    raise SocketRpcError("Native hc executor is unproved")
                write_guard.arm(witness)

            payload = await rpc_request(
                path,
                "terminal.label",
                params,
                timeout=_CALL_TIMEOUT_SECONDS,
                before_send=before_send,
            )
        except _SOCKET_FAILURES:
            return False
        result = payload.get("result")
        labels = result.get("labels") if isinstance(result, dict) else None
        echoed = labels.get(HC_TOPIC_LABEL_KEY) if isinstance(labels, dict) else None
        if (
            witness is None
            or echoed != value
            or not topic_mark_transport.cleanup_pin(witness)
        ):
            return False
        write_guard.terminal(witness.dispatch_id)
        fresh = await self._mark_snapshot()
        if fresh is None:
            return False
        holders = [entry for entry in fresh if entry.owner == mark.owner]
        return len(holders) == 1 and holders[0].marked == marked

    async def topic_mark_endpoint_scope(self) -> str | None:
        try:
            path = await self._resolve_socket_path()
        except HcError, ValueError:
            return None
        return native_process.inspect_endpoint_scope(
            path, backend="hc", binary=self._binary
        )

    async def recover_topic_mark_write(
        self, witness: TopicMarkWriteWitness
    ) -> bool | None:
        return topic_mark_transport.recover_write(witness, backend="hc")
