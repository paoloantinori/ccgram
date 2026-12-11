"""Backend-neutral hook identity resolver.

The Claude Code hook runs as a separate process spawned inside a multiplexer
pane; it cannot import bot config or wire the ``multiplexer`` proxy. It only
needs to answer "which window am I?" from the environment. Each backend exposes
that differently — tmux via ``$TMUX_PANE`` + ``tmux display-message``, herdr via
``$HERDR_PANE_ID``, agterm via ``$AGTERM_SESSION_ID`` — so this module picks the
backend by which ``self_identify_env`` variable is present (never a ``name ==
"<backend>"`` conditional) and returns a neutral ``SelfIdentity``. The hc
backend answers through ``$HC_TERMINAL_ID`` plus an injected ``hc_query``
liveness probe (see ``resolve_self_identity`` for why hc is checked first).

The tmux probe (a ``display-message`` subprocess) is injected as ``tmux_query``
so this module stays I/O-free and table-testable; the hook supplies its own
``_resolve_window_id`` as the default probe. The herdr branch resolves the
``(workspace_id, pane_id)`` locator through an injected ``herdr_query``. It
never falls back to a pane or tab identifier: absent, missing, or ambiguous
live records cause the hook to skip its write.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from .base import BACKEND_IDENTITY_PRECEDENCE

# Secondary identity vars that never dispatch alone: herdr's workspace
# locator, read by the herdr branch once HERDR_PANE_ID has dispatched.
_SECONDARY_IDENTITY_VARS = ("HERDR_WORKSPACE_ID",)

# One inventory of every backend identity environment variable: the dispatch
# vars in precedence order (from the shared table) plus the secondary locator
# vars. hc derives its creation-scrub table from this inventory, so a foreign
# identity var can never exist in the resolver and miss the scrub.
IDENTITY_ENV_VARS: tuple[str, ...] = (
    *(var for var, _backend in BACKEND_IDENTITY_PRECEDENCE),
    *_SECONDARY_IDENTITY_VARS,
)

# tmux_query returns ``(session_window_key, window_id, window_name, pane_tty)``
# or None on failure — the exact shape of ``hook._resolve_window_id``.
TmuxQuery = Callable[[str], "tuple[str, str, str, str] | None"]

# herdr_query returns one opaque session target for a ``(workspace_id, pane_id)``
# locator, or None when no unique live record exists.  The resolver must fail
# closed rather than bind a pane or tab key.
HerdrQuery = Callable[[str, str], "str | None"]

# hc_query returns ``(window_id, window_name)`` for the firing terminal
# address, or None when the terminal is not live: fail closed, no
# location-as-identity.
HcQuery = Callable[[str], "tuple[str, str] | None"]


@dataclass(frozen=True)
class SelfIdentity:
    """Neutral identity of the window that fired the hook.

    ``session_window_key`` is the ``session_map.json`` key (``<session>:<id>``
    for tmux, ``herdr:<opaque-target-id>`` for herdr, ``hc:<terminal-address>``
    for hc, ``agterm:<session-uuid>`` for an agterm primary, or
    ``agterm:<guarded-split-target>`` for its peer). ``pane_tty`` is tmux-only
    (herdr and hc expose no tty).
    """

    mux: str
    session_window_key: str
    window_id: str
    window_name: str
    pane_tty: str = ""


def resolve_self_identity(  # noqa: PLR0911 (one early return per backend branch)
    env: Mapping[str, str],
    *,
    tmux_query: TmuxQuery,
    hc_query: HcQuery | None = None,
    herdr_query: HerdrQuery | None = None,
    agterm_query: Callable[[str], tuple[str, str] | None] | None = None,
) -> SelfIdentity | None:
    """Resolve the firing window's identity from ``env``.

    Dispatches on which backend's ``self_identify_env`` var is present:
    ``$HC_TERMINAL_ID`` → hc (via ``hc_query``), ``$TMUX_PANE`` → tmux (via
    ``tmux_query``), ``$HERDR_PANE_ID`` → herdr, ``$AGTERM_SESSION_ID`` →
    agterm. Returns None when none is set or the selected probe fails (the
    "cannot determine window" path).

    The order is a precedence list, and hc is FIRST on first-hand evidence:
    the hc core re-injects its own daemon environment into every terminal it
    spawns, so every hc terminal on a daemon launched from tmux or herdr
    carries the creator-daemon's stale ``TMUX_PANE``/``HERDR_PANE_ID``
    (observed live: HERDR_PANE_ID=w2F:p1 in terminals created over the socket
    with no caller env). Anything but hc-first would misattribute every hc
    terminal to a pane of the daemon's creator. The rare deliberate nesting
    (a tmux or herdr run inside an hc terminal) resolves to the containing hc
    terminal: coarse, rare, and honest, because the window IS the hc terminal.
    tmux precedes herdr (a herdr pane inside a tmux pane reports the tmux
    identity). agterm is last because its variable is the least specific
    evidence of anything: every shell agterm spawns inherits
    ``AGTERM_SESSION_ID``, including one running a nested tmux or herdr, so
    checking it earlier would claim panes owned by the inner multiplexer.

    For hc: ``hc_query(address)`` must confirm the terminal is live before the
    identity is trusted. ``hc_query=None`` (not injected) cannot confirm
    anything, so resolution continues down the list; a probe that answers
    None fails closed with no fallthrough: the hook skips the session_map
    write rather than recording a location as identity.

    For herdr: ``herdr_query(workspace_id, pane_id)`` resolves the exact live
    locator to a guarded session target, so ``session_window_key`` becomes
    ``herdr:<opaque-target-id>``. Returns None when either locator component is
    unavailable or the probe has zero or multiple matches; the hook then skips
    the session_map write rather than recording a location as identity.
    """
    hc_terminal = env.get("HC_TERMINAL_ID", "")
    if hc_terminal and hc_query is not None:
        resolved = hc_query(hc_terminal)
        if resolved is None:
            return None
        window_id, name = resolved
        return SelfIdentity(
            mux="hc",
            session_window_key=f"hc:{window_id}",
            window_id=window_id,
            window_name=name,
        )

    tmux_pane = env.get("TMUX_PANE", "")
    if tmux_pane:
        resolved = tmux_query(tmux_pane)
        if resolved is None:
            return None
        session_window_key, window_id, window_name, pane_tty = resolved
        return SelfIdentity(
            mux="tmux",
            session_window_key=session_window_key,
            window_id=window_id,
            window_name=window_name,
            pane_tty=pane_tty,
        )

    herdr_pane = env.get("HERDR_PANE_ID", "")
    if herdr_pane:
        workspace_id = env.get("HERDR_WORKSPACE_ID", "")
        target_id = (
            herdr_query(workspace_id, herdr_pane)
            if herdr_query is not None and workspace_id
            else None
        )
        if target_id is None:
            return None
        return SelfIdentity(
            mux="herdr",
            session_window_key=f"herdr:{target_id}",
            window_id=target_id,
            window_name="",
        )

    # agterm is checked last on purpose. ``AGTERM_SESSION_ID`` belongs to the
    # outer terminal and every shell it spawns inherits it, including one
    # running a nested tmux or herdr session, so an earlier check would claim
    # panes that belong to the inner multiplexer. Modern hooks inject a live
    # agent probe to distinguish the split peer; legacy callers retain the UUID.
    agterm_session = env.get("AGTERM_SESSION_ID", "")
    if agterm_session:
        if agterm_query is not None:
            resolved = agterm_query(agterm_session)
            if resolved is None:
                return None
            target_id, name = resolved
        else:
            target_id, name = agterm_session, ""
        return SelfIdentity(
            mux="agterm",
            session_window_key=f"agterm:{target_id}",
            window_id=target_id,
            window_name=name,
        )

    return None
