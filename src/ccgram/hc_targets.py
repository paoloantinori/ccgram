"""Pure validation and derivation for hc (herdr-core) terminal identities.

The ``herdr_targets.py`` pattern: stdlib only, importable by ``hook.py`` and
``multiplexer/reconciliation.py`` without pulling the backend package. The hc
terminal address (``t7``) is already the opaque durable target, so unlike
herdr there is no digest to mint; what belongs here is the address grammar,
the reserved topic-label codec, the terminal-name slug, and socket-path
resolution.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from pathlib import Path

# Reserved per-terminal label keys. hc labels are free-form key=value never
# interpreted by the core, so marks, display renames and provider stamps each
# get their own key and can never corrupt one another (or the native name).
HC_TOPIC_LABEL_KEY = "ccgram-topic-v1"
HC_CREATION_LABEL_KEY = "ccgram"
HC_NAME_LABEL_KEY = "ccgram-name"
HC_PROVIDER_LABEL_KEY = "ccgram-provider"

# Local terminal addresses only (``t7``, ``t1b``). Remote-machine addresses
# (``machine/t7``) are deliberately outside the persisted namespace: they are
# listed for completeness but never adopted or targeted in v1.
HC_TERMINAL_ID_RE = re.compile(r"t[0-9a-z]+\Z")

_HC_TOPIC_OWNER_RE = re.compile(r"[0-9a-f]{32}\Z")
_HC_TOPIC_OFF_PREFIX = "off:"
_HC_TERMINAL_NAME_RE = re.compile(r"[^a-z0-9._-]+")
HC_TERMINAL_NAME_MAX = 32


class HcMalformedLabelError(ValueError):
    """A reserved ``ccgram-topic-v1`` label value is not decodable."""


class HcUnresolvedSocketError(ValueError):
    """The hc daemon socket path cannot be resolved from the environment."""


def is_hc_terminal_address(value: str) -> bool:
    """Return whether *value* is a local v1 terminal address (``t7``).

    The single grammar definition; an exactly-once audit test pins it. Remote
    ``machine/t7`` addresses and every other backend's ids answer False.
    """
    return bool(HC_TERMINAL_ID_RE.fullmatch(value))


def is_topic_owner(value: str) -> bool:
    """Return whether *value* is a 32-hex topic-mark owner."""
    return bool(_HC_TOPIC_OWNER_RE.fullmatch(value))


def derive_topic_owner(core_identity: str, address: str) -> str:
    """Return the derived owner for an unmarked terminal (herdr parity).

    Derived from the hello core identity, not the socket path, so the witness
    survives a socket relocation; herdr's derivation is otherwise mirrored
    byte for byte.
    """
    witness = json.dumps(
        ["ccgram-hc-topic-v1", core_identity, address], separators=(",", ":")
    )
    return uuid.uuid5(uuid.NAMESPACE_URL, witness).hex


def decode_topic_label(labels: Mapping[str, str]) -> tuple[str | None, bool]:
    """Decode the reserved topic label of one label map.

    Returns ``(owner, marked)``: ``(None, False)`` when the key is absent or
    empty (the server's removal form), ``(owner, True)`` for ``<owner32hex>``,
    ``(owner, False)`` for ``off:<owner32hex>``. Any other value raises
    ``HcMalformedLabelError``; the caller turns that into a poisoned
    (``topic_marked=None``) snapshot, never into an admission.
    """
    value = labels.get(HC_TOPIC_LABEL_KEY)
    if value is None or value == "":
        return None, False
    if not isinstance(value, str):
        raise HcMalformedLabelError("reserved topic label is not a string")
    if _HC_TOPIC_OWNER_RE.fullmatch(value):
        return value, True
    if value.startswith(_HC_TOPIC_OFF_PREFIX):
        owner = value[len(_HC_TOPIC_OFF_PREFIX) :]
        if _HC_TOPIC_OWNER_RE.fullmatch(owner):
            return owner, False
    raise HcMalformedLabelError(f"malformed reserved topic label: {value!r}")


def encode_topic_label(owner: str, marked: bool) -> str:
    """Return the label value for *owner*: ``<owner>`` or ``off:<owner>``."""
    return owner if marked else f"{_HC_TOPIC_OFF_PREFIX}{owner}"


def sanitize_terminal_name(raw: str | None) -> str | None:
    """Slug *raw* into a name hc's terminal grammar accepts (1-32 chars).

    Probed on hc 0.1.22: names are 1-32 of ``a-z 0-9 - _ .`` and must start
    with a letter or digit, and the core refuses id-shaped names (``t7``,
    ``t1b``, ``t9z``: ``t`` plus a nonzero-digit-led suffix over an alphabet
    excluding ``a e i l o u``; ``t0``, ``t1e``, ``tz9`` are accepted). The
    slug strips leading non-alphanumerics and quarantines the whole ccgram
    address grammar, a deliberate superset of the refused shape: a false
    quarantine costs one ``-w`` suffix, a missed one fails creation. None
    when nothing survives the slug; callers then create the terminal unnamed
    and let the display fall back to the address.
    """
    if not raw:
        return None
    slug = _HC_TERMINAL_NAME_RE.sub("-", raw.casefold()).lstrip("._-")
    slug = slug.rstrip("-.")[:HC_TERMINAL_NAME_MAX].rstrip("-")
    if is_hc_terminal_address(slug):
        slug = slug[: HC_TERMINAL_NAME_MAX - 2] + "-w"
    return slug or None


def resolve_socket_path(env: Mapping[str, str]) -> str:
    """Resolve the hc daemon socket: override, terminal env, conventional.

    ``$CCGRAM_HC_SOCKET`` (ccgram-side override, the ``HERDR_SOCKET_PATH``
    analog) wins, then ``$HC_TERMINAL_SOCKET`` (set inside every hc terminal),
    then ``$XDG_RUNTIME_DIR/herdr-core/$HC_SESSION.sock`` with session default
    ``default``. Raises ``HcUnresolvedSocketError`` when nothing resolves.
    """
    override = env.get("CCGRAM_HC_SOCKET", "")
    if override:
        return override
    terminal_socket = env.get("HC_TERMINAL_SOCKET", "")
    if terminal_socket:
        return terminal_socket
    runtime_dir = env.get("XDG_RUNTIME_DIR", "")
    if runtime_dir:
        session = env.get("HC_SESSION", "") or "default"
        return str(Path(runtime_dir) / "herdr-core" / f"{session}.sock")
    raise HcUnresolvedSocketError(
        "cannot resolve the hc socket; set CCGRAM_HC_SOCKET or HC_TERMINAL_SOCKET, "
        "or run with XDG_RUNTIME_DIR"
    )
