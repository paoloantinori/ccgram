"""Core identity pin for the hc backend (hc-private helper).

hc addresses (``t7``) are unique only within one herdr-core instance, and the
core's ``hello`` identity changes when its state is wiped, after which
addresses restart from ``t1``. A persisted ``hc:t7`` binding must therefore
never act on a terminal of a different core. The pin records the core id seen
by the bridge's first mutating contact so the backend can compare it before
every socket call other than ``hello`` itself.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from ..utils import atomic_write_json, ccgram_dir
from .jsonrpc_socket import SocketRpcError, request_sync

__all__ = [
    "CorePinError",
    "CorePinStore",
    "core_matches_pin",
    "core_mismatch_remedy",
    "extract_core_id",
    "probe_core_fence",
]

_PIN_FILENAME = "hc_core_pin.json"
_PIN_KEY = "core_id"
_HELLO_TIMEOUT_SECONDS = 5.0


class CorePinError(RuntimeError):
    """The pin file exists but cannot be trusted, or a write did not land."""


class CorePinStore:
    """File-backed pin of the first-contact core id.

    The default path is resolved on every use, never at construction, so an
    import or a test fixture never touches the operator's real directory.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path if self._path is not None else ccgram_dir() / _PIN_FILENAME

    def read(self) -> str | None:
        """The pinned core id, None when no pin exists.

        Raises:
            CorePinError: the file exists but is unreadable or malformed. A
                corrupt pin must not read as absent, or it would be silently
                re-pinned to whatever core answers next.
        """
        path = self.path
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as exc:
            raise CorePinError(f"cannot read core pin {path}: {exc}") from exc
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise CorePinError(f"core pin {path} is not valid JSON") from exc
        core_id = data.get(_PIN_KEY) if isinstance(data, dict) else None
        if not isinstance(core_id, str) or not core_id:
            raise CorePinError(f"core pin {path} carries no core id")
        return core_id

    def write(self, core_id: str) -> None:
        """Atomically pin *core_id*, then re-read to confirm it landed."""
        path = self.path
        try:
            atomic_write_json(path, {_PIN_KEY: core_id})
        except OSError as exc:
            raise CorePinError(f"cannot write core pin {path}: {exc}") from exc
        if self.read() != core_id:
            raise CorePinError(f"core pin {path} did not persist")


def core_mismatch_remedy(pin_path: Path, socket_path: str) -> str:
    """The operator remedy for a changed core, shared by the log and doctor."""
    return (
        f"First check that {socket_path} is the hc socket the bridge is meant "
        "to use. If that core's state was really reset, its terminals are "
        "gone: delete the topics bound to hc terminals, then remove "
        f"{pin_path} and restart the bridge"
    )


def core_matches_pin(socket_path: str, store: CorePinStore) -> bool:
    """Whether the core at *socket_path* may be trusted by a one-shot caller.

    True with no pin (no bridge has bound anything under hc yet). With a
    pin, True only when one ``hello`` reports the pinned id; any failure is
    False (fail closed). Never writes the pin.
    """
    try:
        pinned, observed = probe_core_fence(socket_path, store, skip_unpinned=True)
    except (CorePinError, SocketRpcError, OSError, ValueError):
        return False
    return pinned is None or pinned == observed


def extract_core_id(hello_result: object) -> str | None:
    """The ``core.id`` of a ``hello`` result, None when absent or malformed."""
    core = hello_result.get("core") if isinstance(hello_result, Mapping) else None
    core_id = core.get("id") if isinstance(core, Mapping) else None
    return core_id if isinstance(core_id, str) and core_id else None


def probe_core_fence(
    socket_path: str, store: CorePinStore, *, skip_unpinned: bool = False
) -> tuple[str | None, str | None]:
    """``(pinned, observed)`` from one ``hello``; never writes the pin.

    With *skip_unpinned* an absent pin returns ``(None, None)`` without
    touching the socket.

    Raises:
        CorePinError: the pin file is corrupt.
        SocketRpcError, OSError, ValueError: the socket call failed.
    """
    pinned = store.read()
    if pinned is None and skip_unpinned:
        return None, None
    payload = request_sync(socket_path, "hello", {}, timeout=_HELLO_TIMEOUT_SECONDS)
    return pinned, extract_core_id(payload.get("result"))
