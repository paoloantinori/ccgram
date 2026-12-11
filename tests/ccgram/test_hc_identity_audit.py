"""Fitness gate for the hc terminal-identity boundary.

Source-level gates, modeled on ``test_herdr_identity_audit``: the address
grammar has exactly one owner, hc wire methods stay inside hc's modules plus
the hook's sanctioned probe, no tty leakage exists in the adapter, the scrub
rides every creation path, and the resolver-order comment keeps naming the
daemon-injection trap it exists for.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "ccgram"

HC_MODULES = {
    SRC / "multiplexer" / "hc.py",
    SRC / "multiplexer" / "hc_events.py",
    SRC / "hc_targets.py",
}

# hc JSON-RPC method names (schema methods ccgram consumes). "hello" is
# deliberately absent: the word is too generic to police as a literal (the
# mobile session protocol and herdr's own wire both use it legitimately);
# the methods that carry hc-shaped payloads are the terminal.* surface.
HC_METHODS = (
    "terminal.list",
    "terminal.get",
    "terminal.run",
    "terminal.kill",
    "terminal.rm",
    "terminal.label",
    "terminal.read",
    "terminal.send",
    "terminal.keys",
)

# The subscription method is shared wire format with herdr's socket.
HC_STREAM_METHODS = ("events.subscribe",)

_HERDR_MODULES = {
    SRC / "multiplexer" / "herdr.py",
    SRC / "multiplexer" / "herdr_events.py",
    SRC / "multiplexer" / "herdr_commands.py",
    SRC / "multiplexer" / "herdr_socket.py",
    SRC / "multiplexer" / "jsonrpc_socket.py",
}

# Files allowed to carry the literal backend name "hc".
HC_NAME_SANCTIONED = HC_MODULES | {
    SRC / "multiplexer" / "base.py",
    SRC / "multiplexer" / "registry.py",
    SRC / "multiplexer" / "self_identify.py",
    SRC / "multiplexer" / "reconciliation.py",
    SRC / "hook.py",
    SRC / "doctor_cmd.py",
    SRC / "config.py",
    SRC / "session_lifecycle.py",
    SRC / "topic_mark_types.py",
    SRC / "multiplexer" / "native_process.py",
}


def _sources() -> dict[Path, str]:
    return {path: path.read_text() for path in SRC.rglob("*.py")}


def test_address_grammar_has_exactly_one_owner() -> None:
    sources = _sources()
    definitions = [
        path
        for path, source in sources.items()
        if "def is_hc_terminal_address(" in source
    ]
    assert definitions == [SRC / "hc_targets.py"]


def test_address_regex_stays_in_the_pure_module() -> None:
    sources = _sources()
    offenders = [
        path
        for path, source in sources.items()
        if path != SRC / "hc_targets.py" and "t[0-9a-z]+" in source
    ]
    assert not offenders


def test_hc_wire_methods_stay_in_hc_modules_and_the_hook_probe() -> None:
    sanctioned = HC_MODULES | {SRC / "hook.py"}
    offenders: list[str] = []
    for path, source in _sources().items():
        if path in sanctioned:
            continue
        methods = HC_METHODS
        if path not in _HERDR_MODULES:
            methods = HC_METHODS + HC_STREAM_METHODS
        for method in methods:
            if f'"{method}"' in source:
                offenders.append(f"{path.name}: {method}")
    assert not offenders, f"hc wire methods escaped the boundary: {offenders}"


def test_hc_adapter_never_forks_ps_or_touches_a_tty() -> None:
    """No tty mechanism: the only pane_tty mentions are the disabled flag
    and the empty neutral field, never a device path or ps lookup."""
    source = (SRC / "multiplexer" / "hc.py").read_text()
    assert "ps -t" not in source
    assert "get_foreground_args" not in source
    lines = [line.strip() for line in source.splitlines() if "pane_tty" in line]
    assert lines == ["exposes_pane_tty=False,", 'pane_tty="",']


def test_backend_name_literals_are_sanctioned() -> None:
    offenders = [
        path
        for path, source in _sources().items()
        if path not in HC_NAME_SANCTIONED and '"hc"' in source
    ]
    assert not offenders, f'"hc" literals outside sanctioned files: {offenders}'


def test_every_creation_path_scrubs_foreign_identity_vars() -> None:
    source = (SRC / "multiplexer" / "hc.py").read_text()
    spawn_section = source[
        source.index("async def _spawn_terminal") : source.index("async def _try_run")
    ]
    assert '"terminal.run"' in source
    assert "IDENTITY_SCRUB_ENV" in spawn_section
    # The scrub table is DERIVED from the resolver's single identity-var
    # inventory: every foreign identity var cleared to "", the own one kept.
    from ccgram.multiplexer.hc import IDENTITY_SCRUB_ENV
    from ccgram.multiplexer.self_identify import IDENTITY_ENV_VARS

    assert set(IDENTITY_SCRUB_ENV) == set(IDENTITY_ENV_VARS) - {"HC_TERMINAL_ID"}
    assert all(value == "" for value in IDENTITY_SCRUB_ENV.values())
    # hc_targets stays pure stdlib: the scrub table no longer lives there.
    assert "TMUX_PANE" not in (SRC / "hc_targets.py").read_text()


def test_resolver_order_comment_names_the_daemon_injection_trap() -> None:
    source = (SRC / "multiplexer" / "self_identify.py").read_text()
    assert "re-injects" in source
    assert "hc is FIRST" in source or "hc is first" in source
    # The precedence rationale rides the shared table in base.py, and the
    # registry consumes that table instead of hand-rolling the order.
    table = (SRC / "multiplexer" / "base.py").read_text()
    assert "re-injects" in table
    assert "BACKEND_IDENTITY_PRECEDENCE" in table
    registry = (SRC / "multiplexer" / "registry.py").read_text()
    assert "BACKEND_IDENTITY_PRECEDENCE" in registry
