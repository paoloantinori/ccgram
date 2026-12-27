"""Reliable window listings for destructive state reconciliation."""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from typing import Protocol, cast

from ..hc_targets import is_hc_terminal_address
from ..herdr_targets import is_herdr_session_target
from ..window_resolver import is_window_id
from .base import WindowRef, canonical_window_id


_AGTERM_WINDOW_ID_RE = re.compile(
    r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?::split-[0-9a-f]{20})?\Z"
)


_BACKEND_WINDOW_ID_VALIDATORS: dict[str, Callable[[str], bool]] = {
    "tmux": is_window_id,
    "herdr": is_herdr_session_target,
    "agterm": lambda value: bool(
        _AGTERM_WINDOW_ID_RE.fullmatch(canonical_window_id(value))
    ),
    "hc": is_hc_terminal_address,
}
_MISSING = object()


class _ReconciliationWindowLister(Protocol):
    async def list_windows_for_reconciliation(self) -> list[WindowRef] | None:
        """Return None when a reliable window listing is unavailable."""


class _TargetedPresenceProbe(Protocol):
    async def window_exists(self, window_id: str) -> bool | None:
        """True, False, or None when the backend could not answer."""


def _declared_capabilities(backend: object) -> object:
    """Capabilities via type descriptor or instance dict, ``_MISSING`` if absent.

    ``getattr_static`` reads the type without running a proxy's ``__getattr__``:
    a facade that forwards everything would otherwise claim any attribute
    asked for, and route a real backend through a probe it does not have.
    """
    descriptor = inspect.getattr_static(type(backend), "capabilities", _MISSING)
    if descriptor is _MISSING:
        try:
            return vars(backend).get("capabilities", _MISSING)
        except TypeError:
            return _MISSING
    return getattr(backend, "capabilities", None)


def _backend_window_id_validator(backend: object) -> Callable[[str], bool] | None:
    """The id validator the backend's capability name maps to, if any."""
    name = getattr(_declared_capabilities(backend), "name", None)
    if isinstance(name, str):
        return _BACKEND_WINDOW_ID_VALIDATORS.get(name)
    return None


class _PositivePresenceLookup(Protocol):
    async def confirm_window_present(self, window_id: str) -> WindowRef | None:
        """The ref when the window is certainly live, else None (cannot say)."""


def _window_id_is_in_backend_namespace(backend: object, window_id: str) -> bool | None:
    """Return True only when a production backend recognizes *window_id*.

    A concrete backend's capability declaration is the namespace authority.
    An ID outside that namespace may belong to another backend or to a future
    ID scheme, so it is unknown and must never become proof of absence. Older
    seam fakes without a capability declaration keep their listing semantics.
    """
    validator = _backend_window_id_validator(backend)
    if validator is not None:
        return True if validator(window_id) else None
    if _declared_capabilities(backend) is _MISSING:
        return True
    return None


def is_foreign_window_id(window_id: str, backend: object | None = None) -> bool:
    """True only when the backend provably owns a DIFFERENT id namespace.

    The operator-facing twin of ``_window_id_is_in_backend_namespace``: that
    function never turns a foreign id into proof of absence (``None`` keeps
    reconciliation from killing what it cannot recognize), while this one
    certifies foreignness only when the active backend declares a validator
    and the id fails it. Warnings and user-facing "this will not recover"
    messages may claim exactly what this proves and nothing more.
    """
    backend = _resolve_backend(backend)
    validator = _backend_window_id_validator(backend)
    return validator is not None and not validator(window_id)


def backend_display_name(backend: object | None = None) -> str:
    """The backend's capability name, for operator-facing text.

    A backend that declares no name is still "another backend" to the
    operator; the fallback keeps user-facing sentences honest without
    exposing the capability object.
    """
    capabilities = _declared_capabilities(_resolve_backend(backend))
    return getattr(capabilities, "name", "another backend")


async def list_windows_for_reconciliation(
    backend: object | None = None,
) -> list[WindowRef] | None:
    """Return a confirmed window listing, or None when it is unavailable.

    ``Multiplexer.list_windows()`` remains best-effort for user-facing reads.
    State cleanup must call this stronger backend contract so a failed listing
    cannot be treated as proof that every tracked window is gone.
    """
    backend = _resolve_backend(backend)

    method = getattr(backend, "list_windows_for_reconciliation", None)
    if not callable(method):
        name = getattr(_declared_capabilities(backend), "name", "unknown")
        raise RuntimeError(
            f"Multiplexer backend {name!r} does not support reconciliation listings"
        )
    lister = cast("_ReconciliationWindowLister", backend)
    return await lister.list_windows_for_reconciliation()


def _resolve_backend(backend: object | None) -> object:
    """The concrete backend behind whatever the caller passed.

    Callers hold the module facade, whose type defines only ``__getattr__``, so
    a static lookup on it finds no methods at all. Resolving through it first
    is what lets the targeted-probe check below see the real backend instead of
    silently deciding it has none.
    """
    # Lazy: importing multiplexer package state at module load forms a cycle.
    from . import _MultiplexerProxy, get_active_multiplexer

    if backend is None or isinstance(backend, _MultiplexerProxy):
        return get_active_multiplexer()
    return backend


def _async_backend_method(backend: object, name: str) -> bool:
    """Whether the backend's type defines *name* as a coroutine method.

    getattr_static, because it reads the type without running __getattr__: a
    test double that generates attributes on demand would otherwise pass.
    """
    return inspect.iscoroutinefunction(
        inspect.getattr_static(type(backend), name, None)
    )


def _targeted_presence_probe(backend: object) -> _TargetedPresenceProbe | None:
    """Return the backend's authoritative targeted probe, when it has one."""
    if _async_backend_method(backend, "window_exists"):
        return cast("_TargetedPresenceProbe", backend)
    return None


def _positive_presence_lookup(backend: object) -> _PositivePresenceLookup | None:
    """Return the backend's lookup that can prove presence but not absence."""
    if _async_backend_method(backend, "confirm_window_present"):
        return cast("_PositivePresenceLookup", backend)
    return None


async def window_snapshot(
    window_id: str, backend: object | None = None
) -> tuple[bool, WindowRef | None]:
    """One confirmed read: ``(confirmed, window)``.

    ``confirmed`` is False when the backend could not be asked, and ``window``
    is then meaningless. When confirmed, ``window`` is the ref or ``None`` if
    it is genuinely gone.

    Callers that need to inspect the window as well as its existence take this
    instead of a presence check followed by ``find_window_by_id``: that second
    lookup is a second chance to fail, and its ``None`` is ambiguous again.
    """
    backend = _resolve_backend(backend)
    if _window_id_is_in_backend_namespace(backend, window_id) is not True:
        return False, None

    prober = _targeted_presence_probe(backend)
    if prober is not None:
        present = await prober.window_exists(window_id)
        if not isinstance(present, bool):
            return False, None
        if not present:
            return True, None

    windows = await list_windows_for_reconciliation(backend)
    if windows is None:
        # An incomplete listing cannot say a window is gone, but a backend may
        # still be able to say one is there. Without this, one ambiguous pair
        # of records makes every other window unreachable.
        lookup = _positive_presence_lookup(backend)
        present = await lookup.confirm_window_present(window_id) if lookup else None
        return present is not None, present
    window = next((w for w in windows if w.matches(window_id)), None)
    if prober is not None and window is None:
        return False, None
    return True, window


async def window_presence(window_id: str, backend: object | None = None) -> bool | None:
    """Is this window there? ``True`` yes, ``False`` gone, ``None`` cannot say.

    The tri-state form of the existence question, on the seam because every
    layer asks it. ``Multiplexer.find_window_by_id`` cannot answer it: it
    returns ``None`` both for a window that is gone and for a backend that
    could not be reached, so a caller that closes a topic, unbinds a thread or
    switches a provider on that answer does so during an outage too.

    Read it immediately before the mutation, per candidate — these loops span
    Telegram round-trips, so one verdict for a batch is stale by the second
    item.
    """
    backend = _resolve_backend(backend)
    if _window_id_is_in_backend_namespace(backend, window_id) is not True:
        return None

    # A backend that can answer about one window directly is authoritative, and
    # once it declares that, its answer is the only one taken. agterm is such a
    # backend: its listing is assembled from per-window RPCs and cannot be a
    # snapshot, while a targeted call distinguishes "no such session" from a
    # failure to ask. Falling back to the aggregate on a malformed answer would
    # reach for the listing this probe exists to avoid, so anything that is not
    # a bool becomes unknown.
    #
    # getattr_static, because it reads the type without running __getattr__: a
    # plain getattr is satisfied by any test double that generates attributes
    # on demand, which would route real backends through a probe that answers
    # nothing.
    prober = _targeted_presence_probe(backend)
    if prober is not None:
        answer = await prober.window_exists(window_id)
        return answer if isinstance(answer, bool) else None

    confirmed, window = await window_snapshot(window_id, backend)
    return window is not None if confirmed else None
