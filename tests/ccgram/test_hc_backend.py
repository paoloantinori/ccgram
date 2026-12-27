"""hc adapter tests: pure target helpers here, the manager contract below."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import cast

import pytest

from ccgram.hc_targets import (
    HC_TERMINAL_NAME_MAX,
    HcMalformedLabelError,
    HcUnresolvedSocketError,
    decode_topic_label,
    derive_topic_owner,
    encode_topic_label,
    is_hc_terminal_address,
    is_topic_owner,
    resolve_socket_path,
    sanitize_terminal_name,
)
from ccgram.multiplexer.hc import (
    HC_SUPPORTED_GENERATIONS,
    HcError,
    HcManager,
    IDENTITY_SCRUB_ENV,
)
from ccgram.multiplexer.hc_core_pin import CorePinError, CorePinStore
from ccgram.multiplexer.hc_events import translate_event
from ccgram.multiplexer.jsonrpc_socket import SocketRpcError


class TestHcTerminalAddress:
    @pytest.mark.parametrize(
        ("value", "accepted"),
        [
            ("t7", True),
            ("t1b", True),
            ("t1", True),
            ("machine/t7", False),
            ("T7", False),
            ("t", False),
            ("t7:p1", False),
            ("@42", False),
            ("w2:p1", False),
            ("herdr-session-v1-" + "a" * 64, False),
            ("157B4C8C-EFAE-40C2-BA54-9A5D7FD8B5E4", False),
            ("", False),
        ],
    )
    def test_address_grammar(self, value: str, accepted: bool) -> None:
        assert is_hc_terminal_address(value) is accepted


class TestTopicOwner:
    def test_owner_shape(self) -> None:
        assert is_topic_owner("0123456789abcdef0123456789abcdef")
        assert not is_topic_owner("0" * 31)
        assert not is_topic_owner("0" * 33)
        assert not is_topic_owner("U" * 32)

    def test_derived_owner_is_deterministic_and_scoped(self) -> None:
        first = derive_topic_owner("core-1", "t7")
        assert first == derive_topic_owner("core-1", "t7")
        assert first != derive_topic_owner("core-2", "t7")
        assert first != derive_topic_owner("core-1", "t8")
        assert is_topic_owner(first)


class TestTopicLabelCodec:
    def test_absent_key_is_unmarked(self) -> None:
        assert decode_topic_label({}) == (None, False)
        assert decode_topic_label({"ccgram-topic-v1": ""}) == (None, False)

    def test_marked_and_cleared_values(self) -> None:
        owner = "0123456789abcdef0123456789abcdef"
        assert decode_topic_label({"ccgram-topic-v1": owner}) == (owner, True)
        assert decode_topic_label({"ccgram-topic-v1": f"off:{owner}"}) == (
            owner,
            False,
        )

    def test_round_trip(self) -> None:
        owner = "a" * 32
        for marked in (True, False):
            value = encode_topic_label(owner, marked)
            assert decode_topic_label({"ccgram-topic-v1": value}) == (owner, marked)

    @pytest.mark.parametrize(
        "value",
        [
            "off:",
            "off:bad",
            "OFF:" + "0" * 32,
            "on:" + "0" * 32,
            "0" * 32 + " trailing",
            "0" * 32 + "x",
            17,
        ],
    )
    def test_malformed_values_raise(self, value: object) -> None:
        labels = cast(Mapping[str, str], {"ccgram-topic-v1": value})
        with pytest.raises(HcMalformedLabelError):
            decode_topic_label(labels)

    def test_other_labels_are_ignored(self) -> None:
        assert decode_topic_label({"ccgram-name": "renamed"}) == (None, False)


class TestSanitizeTerminalName:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("My Project", "my-project"),
            ("repo_2.0", "repo_2.0"),
            ("  spaces  and---dashes ", "spaces-and---dashes"),
            ("ALL CAPS (2)", "all-caps-2"),
            ("中 文", None),
            ("---", None),
            ("", None),
            (None, None),
            ("x" * 100, "x" * HC_TERMINAL_NAME_MAX),
            # The core refuses names that do not start with a letter or
            # digit (probed: bad name "_x"), so the slug strips the lead.
            ("_archive", "archive"),
            ("___private", "private"),
            ("-leading-dash", "leading-dash"),
            (".dot", "dot"),
            ("___", None),
            # Id-shaped names are refused by the core (probed: t7, t1b,
            # t9z), so the slug quarantines ccgram's whole address grammar.
            ("t3", "t3-w"),
            ("t7", "t7-w"),
            ("t1b", "t1b-w"),
            ("t9z", "t9z-w"),
            # The quarantine is a superset of the refused shape: t0/t1e are
            # core-legal names that still get the suffix (cosmetic, safe).
            ("t0", "t0-w"),
            ("t1e", "t1e-w"),
            ("t" + "1" * 31, "t" + "1" * 29 + "-w"),
            # Not id-shaped: no mutation.
            ("1a", "1a"),
            ("a_b", "a_b"),
            ("te-x", "te-x"),
        ],
    )
    def test_slug(self, raw: str | None, expected: str | None) -> None:
        assert sanitize_terminal_name(raw) == expected

    def test_slug_stays_in_hc_charset(self) -> None:
        slug = sanitize_terminal_name('Weird "name" / with:colons\\')
        assert slug is not None
        assert 1 <= len(slug) <= HC_TERMINAL_NAME_MAX
        assert all(char in "abcdefghijklmnopqrstuvwxyz0123456789-._" for char in slug)
        assert not is_hc_terminal_address(slug)


class TestResolveSocketPath:
    def test_override_wins(self) -> None:
        assert (
            resolve_socket_path(
                {
                    "CCGRAM_HC_SOCKET": "/tmp/override.sock",
                    "HC_TERMINAL_SOCKET": "/tmp/terminal.sock",
                    "XDG_RUNTIME_DIR": "/run/user/1000",
                }
            )
            == "/tmp/override.sock"
        )

    def test_terminal_socket_before_conventional(self) -> None:
        assert (
            resolve_socket_path(
                {
                    "HC_TERMINAL_SOCKET": "/tmp/terminal.sock",
                    "XDG_RUNTIME_DIR": "/run/user/1000",
                }
            )
            == "/tmp/terminal.sock"
        )

    def test_conventional_path_with_default_session(self) -> None:
        assert (
            resolve_socket_path({"XDG_RUNTIME_DIR": "/run/user/1000"})
            == "/run/user/1000/herdr-core/default.sock"
        )

    def test_conventional_path_with_session(self) -> None:
        assert (
            resolve_socket_path(
                {"XDG_RUNTIME_DIR": "/run/user/1000", "HC_SESSION": "work"}
            )
            == "/run/user/1000/herdr-core/work.sock"
        )

    def test_unresolvable_raises(self) -> None:
        with pytest.raises(HcUnresolvedSocketError):
            resolve_socket_path({})


# ── manager contract (method-level fake transport) ─────────────────────

_FOREIGN_IDS = (
    "@42",
    "herdr-session-v1-" + "a" * 64,
    "157B4C8C-EFAE-40C2-BA54-9A5D7FD8B5E4",
    "w2:p1",
    "machine/t7",
)


class FakeHc:
    """Canned hc transport: per-method results, verbatim error envelopes."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        # The core identity fence verifies with a hello before every call.
        self.results: dict[str, object] = {"hello": _hello()}

    def on(self, method: str, result: object) -> "FakeHc":
        self.results[method] = result
        return self

    async def __call__(
        self, _path: str, method: str, params: Mapping[str, object]
    ) -> dict:
        self.calls.append((method, dict(params)))
        if method not in self.results:
            raise AssertionError(f"unexpected hc method: {method}")
        result = self.results[method]
        if isinstance(result, Callable):
            result = result(dict(params))
        if isinstance(result, SocketRpcError):
            raise result
        return {"id": "0", "result": result}

    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]

    def params(self, method: str) -> dict:
        return next(params for name, params in self.calls if name == method)


class MemoryPin(CorePinStore):
    """In-memory pin store: tests never touch the real ~/.ccgram."""

    def __init__(self, pinned: str | None = None) -> None:
        super().__init__()
        self.pinned = pinned

    def read(self) -> str | None:
        return self.pinned

    def write(self, core_id: str) -> None:
        self.pinned = core_id


def _manager(
    fake: FakeHc, *, own_terminal_id: str = "", pin: CorePinStore | None = None
) -> HcManager:
    return HcManager(
        socket_path="/tmp/hc-test.sock",
        transport=fake,
        own_terminal_id=own_terminal_id,
        binary="forbidden-hc",
        core_pin=pin if pin is not None else MemoryPin(),
    )


def _term(
    address: str = "t1",
    *,
    name: str | None = None,
    cwd: str = "/repo/project",
    argv: tuple[str, ...] | None = ("claude",),
    labels: dict[str, str] | None = None,
    state: str = "live",
    reported: bool = False,
    status: dict | None = None,
) -> dict:
    foreground = (
        {"pid": 123, "name": argv[0], "argv": list(argv), "cwd": cwd}
        if argv is not None
        else None
    )
    return {
        "address": address,
        "name": name,
        "cwd": cwd,
        "cols": 200,
        "rows": 120,
        "argv": list(argv or ()),
        "foreground": foreground,
        "labels": labels or {},
        "state": state,
        "reported": reported,
        "status": status,
        "reason": None,
    }


def _hello(generation: int = 1) -> dict:
    return {
        "core": {"id": "core-1", "name": "bird"},
        "generation": generation,
        "version": "0.1.22",
    }


def _listing(*records: dict) -> FakeHc:
    return (
        FakeHc()
        .on("hello", _hello())
        .on("terminal.list", {"terminals": list(records), "hidden_finished": 0})
    )


def test_capabilities_are_pinned() -> None:
    caps = HcManager().capabilities
    assert caps.name == "hc"
    assert caps.ids_stable_across_restart is True
    assert caps.exposes_pane_tty is False
    assert caps.native_agent_status is True
    assert caps.read_max_lines is None
    assert caps.self_identify_env == "HC_TERMINAL_ID"
    assert caps.supports_event_stream is True
    assert caps.native_worktrees is False
    assert caps.supports_display_name_rebind is True
    assert caps.recovers_stale_ids_by_name is False
    assert caps.supports_workspace_selection is False
    assert caps.native_topic_targets is True
    assert caps.supports_shell_prompt_markers is False


async def test_ensure_session_accepts_supported_generation() -> None:
    fake = FakeHc().on("hello", _hello())
    await _manager(fake).ensure_session()
    assert fake.methods() == ["hello"]


async def test_ensure_session_warns_but_continues_outside_generation() -> None:
    fake = FakeHc().on("hello", _hello(generation=99))
    await _manager(fake).ensure_session()
    assert 99 not in HC_SUPPORTED_GENERATIONS


async def test_ensure_session_failure_is_actionable() -> None:
    fake = FakeHc().on("hello", SocketRpcError("hc socket transport failed: nope"))
    with pytest.raises(HcError, match="CCGRAM_HC_SOCKET"):
        await _manager(fake).ensure_session()


class TestListingProjection:
    async def test_eligibility_table(self) -> None:
        remote = _term("t5", argv=("claude",))
        remote["address"] = "machine/t7"
        fake = _listing(
            _term("t1", name="agent", argv=("claude",)),
            _term("t2", argv=("sh",)),
            _term("t3", argv=("sh",), labels={"ccgram": "1"}),
            _term("t4", argv=None),
            remote,
            # No underscore-name row: the core's name grammar refuses names
            # that do not start with a letter or digit (probed), so the
            # listing can never carry one and eligibility no longer checks.
            _term("t7", argv=("claude",)),
            _term("t8", argv=("vim",)),
        )
        manager = _manager(fake, own_terminal_id="t7")
        windows = await manager.list_windows()
        assert [window.window_id for window in windows] == ["t1", "t3"]
        complete = await manager.list_windows_for_reconciliation()
        assert complete is not None
        assert [window.window_id for window in complete] == [
            "t1",
            "t2",
            "t3",
            "t4",
            "machine/t7",
            "t7",
            "t8",
        ]
        by_id = {window.window_id: window for window in complete}
        assert by_id["machine/t7"].topic_eligible is False
        assert by_id["t2"].topic_eligible is False
        # Unmarked healthy terminals expose the derived owner (herdr parity).
        assert by_id["t1"].topic_marked is False
        assert by_id["t1"].topic_mark_owner
        # Each listing is one fresh terminal.list behind its own fence hello.
        assert fake.methods() == ["hello", "terminal.list"] * 2

    async def test_display_name_composition(self) -> None:
        fake = _listing(_term("t1", name="myagent", argv=("claude",)))
        windows = await _manager(fake).list_windows()
        assert windows[0].window_name == "Claude ▸ project ▸ myagent"
        assert windows[0].pane_current_command == "claude"
        assert windows[0].cwd == "/repo/project"

    async def test_display_name_prefers_the_rename_label(self) -> None:
        fake = _listing(
            _term("t1", name="creation-slug", labels={"ccgram-name": "renamed"})
        )
        windows = await _manager(fake).list_windows()
        assert windows[0].window_name == "Claude ▸ project ▸ renamed"

    async def test_empty_listing_is_confirmed(self) -> None:
        fake = _listing()
        assert await _manager(fake).list_windows_for_reconciliation() == []
        assert await _manager(fake).list_windows() == []

    async def test_malformed_record_keeps_reconciliation_unknown(self) -> None:
        for broken in ({"address": "t1", "state": "weird"}, "not-a-record", None):
            fake = (
                FakeHc()
                .on("hello", _hello())
                .on("terminal.list", {"terminals": [broken]})
            )
            manager = _manager(fake)
            assert await manager.list_windows_for_reconciliation() is None
            # The picker empties instead of raising through it.
            assert await manager.list_windows() == []

    async def test_duplicate_address_keeps_reconciliation_unknown(self) -> None:
        fake = _listing(_term("t1"), _term("t1"))
        manager = _manager(fake)
        assert await manager.list_windows_for_reconciliation() is None
        assert await manager.list_windows() == []

    async def test_transport_failure_keeps_reconciliation_unknown(self) -> None:
        fake = FakeHc().on(
            "terminal.list", SocketRpcError("hc socket transport failed: down")
        )
        manager = _manager(fake)
        assert await manager.list_windows_for_reconciliation() is None
        assert await manager.list_windows() == []

    async def test_missing_reported_flag_parses_as_unreported(self) -> None:
        # ``reported`` is outside the schema's required list: its absence is a
        # normal unreported terminal, not a poisoned listing.
        record = _term("t1", argv=("claude",))
        del record["reported"]
        fake = _listing(record)
        windows = await _manager(fake).list_windows_for_reconciliation()
        assert windows is not None
        assert [window.window_id for window in windows] == ["t1"]

    async def test_present_non_boolean_reported_is_malformed(self) -> None:
        record = _term("t1", argv=("claude",))
        record["reported"] = "yes"
        fake = _listing(record)
        manager = _manager(fake)
        assert await manager.list_windows_for_reconciliation() is None
        assert await manager.list_windows() == []

    async def test_shell_argv_change_reclassifies_through_the_listing(
        self,
    ) -> None:
        # The Herdr Mobile flow the reviewer reproduced: a terminal first seen
        # as a shell stays observable, then its argv changes to an agent. The
        # foreground event lands while the terminal is still unwatched, and
        # the next listing must stamp it eligible with the agent provider.
        shell = _term("t1", argv=("bash",))
        fake = _listing(shell)
        manager = _manager(fake)
        assert await manager.list_windows() == []

        events = translate_event(
            {
                "type": "foreground",
                "terminal": "t1",
                "seq": 1,
                "data": {"argv": ["claude"]},
            },
            frozenset(),
            manager._provider_cache,  # noqa: SLF001 (pins the memo eviction)
        )
        assert events == ()
        assert not any(
            key[0] == "t1"
            for key in manager._provider_cache  # noqa: SLF001
        )

        fake.results["terminal.list"] = {
            "terminals": [_term("t1", argv=("claude",))],
            "hidden_finished": 0,
        }
        windows = await manager.list_windows()
        assert [window.window_id for window in windows] == ["t1"]
        assert windows[0].pane_current_command == "claude"


class TestGuardFailClosed:
    async def test_foreign_ids_never_reach_the_transport(self) -> None:
        fake = FakeHc()
        manager = _manager(fake)
        for foreign in _FOREIGN_IDS:
            assert await manager.find_window_by_id(foreign) is None
            assert await manager.send(foreign, "hi") is False
            assert await manager.capture_pane(foreign) is None
            assert await manager.capture_scrollback(foreign) is None
            assert await manager.kill_window(foreign) is False
            assert await manager.rename_window(foreign, "x") is False
            assert await manager.foreground(foreign) is None
            assert await manager.agent_status(foreign) is None
            assert await manager.pane_dims(foreign) is None
            assert await manager.get_pane_title(foreign) == ""
        assert fake.calls == []


class TestWindowExists:
    async def test_live_true_finished_false(self) -> None:
        fake = FakeHc()
        fake.on("terminal.get", _term("t1", state="live"))
        manager = _manager(fake)
        assert await manager.window_exists("t1") is True
        fake.on("terminal.get", _term("t1", state="finished"))
        assert await manager.window_exists("t1") is False

    async def test_not_found_kind_is_confirmed_absence(self) -> None:
        # Probed wire shape: data.kind "not_found" with the hint alongside.
        fake = FakeHc().on(
            "terminal.get",
            SocketRpcError(
                'no terminal "t1"',
                -32000,
                {"kind": "not_found", "hint": "see `hc ls --all`"},
            ),
        )
        assert await _manager(fake).window_exists("t1") is False

    async def test_removed_race_kind_without_a_quoted_name_stays_unknown(self) -> None:
        # The rm-race kill-response spelling (probed): unquoted message, kind
        # not_found. It does not name the address quoted, so D14 keeps it
        # unknown instead of guessing which terminal the refusal means.
        fake = FakeHc().on(
            "terminal.get",
            SocketRpcError("t1 was removed", -32000, {"kind": "not_found"}),
        )
        assert await _manager(fake).window_exists("t1") is None

    async def test_not_found_naming_another_address_stays_unknown(self) -> None:
        # "t2" is a prefix of "t2c" in message text: the kind alone cannot
        # confirm absence of THIS address.
        fake = FakeHc().on(
            "terminal.get",
            SocketRpcError('no terminal "t2c"', -32000, {"kind": "not_found"}),
        )
        assert await _manager(fake).window_exists("t2") is None

    async def test_prose_fallback_needs_the_quoted_address(self) -> None:
        # No data payload (a kind not carried on the wire): the quoted-address
        # prose match still confirms; an unquoted or foreign address never does.
        quoted = FakeHc().on("terminal.get", SocketRpcError('no terminal "t1"'))
        assert await _manager(quoted).window_exists("t1") is False
        unquoted = FakeHc().on("terminal.get", SocketRpcError("t1 was removed"))
        assert await _manager(unquoted).window_exists("t1") is None
        prefix = FakeHc().on("terminal.get", SocketRpcError('no terminal "t12"'))
        assert await _manager(prefix).window_exists("t1") is None

    async def test_other_refusals_stay_unknown(self) -> None:
        fake = FakeHc().on("terminal.get", SocketRpcError("hc socket timed out"))
        assert await _manager(fake).window_exists("t1") is None

    async def test_foreign_id_is_unknown_without_probing(self) -> None:
        fake = FakeHc()
        for foreign in _FOREIGN_IDS:
            assert await _manager(fake).window_exists(foreign) is None
        assert fake.calls == []


class TestSendMatrix:
    async def test_literal_submit_forces_always(self) -> None:
        fake = FakeHc().on("terminal.send", {"turn": 1, "started": None})
        assert await _manager(fake).send("t1", "hello world") is True
        assert fake.params("terminal.send") == {
            "terminal": "t1",
            "text": "hello world",
            "force": True,
        }

    async def test_literal_send_error_fails(self) -> None:
        fake = FakeHc().on("terminal.send", SocketRpcError("refuses a blocked program"))
        assert await _manager(fake).send("t1", "hi") is False

    async def test_enter_false_types_per_character_keys(self) -> None:
        fake = FakeHc().on("terminal.keys", {"turn": 0})
        assert await _manager(fake).send("t1", "hi", enter=False) is True
        assert fake.params("terminal.keys") == {"terminal": "t1", "keys": ["h", "i"]}

    async def test_enter_false_maps_space_and_tab_to_key_names(self) -> None:
        # The daemon refuses the raw " " and "\t" spellings; the compose path
        # must send the names (probed 2026-12-11).
        fake = FakeHc().on("terminal.keys", {"turn": 0})
        assert await _manager(fake).send("t1", "a b\tc", enter=False) is True
        assert fake.params("terminal.keys") == {
            "terminal": "t1",
            "keys": ["a", "space", "b", "tab", "c"],
        }

    async def test_enter_false_refuses_long_texts(self) -> None:
        fake = FakeHc().on("terminal.keys", {"turn": 0})
        assert await _manager(fake).send("t1", "x" * 257, enter=False) is False
        assert "terminal.keys" not in fake.methods()

    async def test_enter_false_refuses_newlines_and_empty(self) -> None:
        fake = FakeHc().on("terminal.keys", {"turn": 0})
        assert await _manager(fake).send("t1", "a\nb", enter=False) is False
        assert await _manager(fake).send("t1", "", enter=False) is False
        assert fake.calls == []

    @pytest.mark.parametrize("text", ["ciao è", "2 + 2", "a_b", "q!", "x~y", "c<d"])
    async def test_enter_false_refuses_untypable_characters_whole(
        self, text: str
    ) -> None:
        # Probed on hc 0.1.22: accented letters and punctuation outside the
        # key-name charset are ``unknown key`` refusals, so the whole text is
        # rejected before anything is sent (a partial compose would corrupt
        # the draft).
        fake = FakeHc().on("terminal.keys", {"turn": 0})
        assert await _manager(fake).send("t1", text, enter=False) is False
        assert fake.calls == []

    async def test_enter_false_types_probed_punctuation(self) -> None:
        fake = FakeHc().on("terminal.keys", {"turn": 0})
        assert (
            await _manager(fake).send("t1", "a-b.c'd,e;f/g=h[i]j`k", enter=False)
            is True
        )
        assert fake.params("terminal.keys") == {
            "terminal": "t1",
            "keys": list("a-b.c'd,e;f/g=h[i]j`k"),
        }

    async def test_key_tokens_translate_to_hc_names(self) -> None:
        fake = FakeHc().on("terminal.keys", {"turn": 0})
        assert (
            await _manager(fake).send(
                "t1", "C-c BSpace Up Escape S-Tab M-Enter DC", literal=False
            )
            is True
        )
        assert fake.params("terminal.keys") == {
            "terminal": "t1",
            "keys": [
                "ctrl+c",
                "backspace",
                "up",
                "esc",
                "shift+tab",
                "alt+enter",
                "delete",
                "enter",
            ],
        }

    async def test_unmapped_tokens_pass_through(self) -> None:
        fake = FakeHc().on("terminal.keys", {"turn": 0})
        assert (
            await _manager(fake).send("t1", "f5 a", literal=False, enter=False) is True
        )
        assert fake.params("terminal.keys") == {
            "terminal": "t1",
            "keys": ["f5", "a"],
        }

    async def test_enter_appends_the_enter_key(self) -> None:
        fake = FakeHc().on("terminal.keys", {"turn": 0})
        assert await _manager(fake).send("t1", "Up", enter=True, literal=False) is True
        assert fake.params("terminal.keys") == {
            "terminal": "t1",
            "keys": ["up", "enter"],
        }

    async def test_pane_refusals(self) -> None:
        fake = FakeHc().on("terminal.send", {"turn": 1})
        manager = _manager(fake)
        assert await manager.send_to_pane("t1x", "hi", window_id="t1") is False
        assert await manager.send_to_pane("t1", "hi", window_id=None) is False
        assert await manager.send_keys_to_pane("t1x", "hi", window_id="t1") is False
        assert await manager.capture_pane_by_id("t1x", window_id="t1") is None
        # pane_id == window_id delegates to the guarded path.
        assert await manager.send_to_pane("t1", "hi", window_id="t1") is True


class TestAgentStatus:
    async def test_word_passthrough_with_classified_agent(self) -> None:
        fake = FakeHc().on(
            "terminal.get", _term("t1", reported=True, status={"state": "working"})
        )
        status = await _manager(fake).agent_status("t1")
        assert status is not None
        assert status.state == "working"
        assert status.agent == "claude"

    async def test_error_word_passes_through(self) -> None:
        fake = FakeHc().on(
            "terminal.get", _term("t1", reported=True, status={"state": "error"})
        )
        status = await _manager(fake).agent_status("t1")
        assert status is not None
        assert status.state == "error"

    async def test_unknown_word_passes_through_verbatim_on_the_cold_path(
        self,
    ) -> None:
        # Only the push path collapses unknown words; the cold path passes
        # the program's own vocabulary through untouched.
        fake = FakeHc().on(
            "terminal.get", _term("t1", reported=True, status={"state": "thinking"})
        )
        status = await _manager(fake).agent_status("t1")
        assert status is not None
        assert status.state == "thinking"

    async def test_unreported_or_unstated_status_is_none(self) -> None:
        for record in (
            _term("t1", reported=False, status={"state": "working"}),
            _term("t1", reported=True, status=None),
        ):
            fake = FakeHc().on("terminal.get", record)
            assert await _manager(fake).agent_status("t1") is None

    async def test_blocked_kind_becomes_custom_status(self) -> None:
        fake = FakeHc().on(
            "terminal.get",
            _term(
                "t1",
                reported=True,
                status={"state": "blocked", "kind": "permission", "msg": "allow?"},
            ),
        )
        status = await _manager(fake).agent_status("t1")
        assert status is not None
        assert status.custom_status == "permission"

    async def test_msg_falls_back_into_custom_status(self) -> None:
        fake = FakeHc().on(
            "terminal.get",
            _term("t1", reported=True, status={"state": "working", "msg": "building"}),
        )
        status = await _manager(fake).agent_status("t1")
        assert status is not None
        assert status.custom_status == "building"


class TestReads:
    async def test_capture_scrollback_reports_truncation_truth(self) -> None:
        fake = FakeHc().on(
            "terminal.read", {"text": "line\n", "complete": False, "how": "history"}
        )
        result = await _manager(fake).capture_scrollback("t1", lines=5000)
        assert result is not None
        assert result.truncated is True
        assert fake.params("terminal.read") == {"terminal": "t1", "lines": 5000}

    async def test_capture_pane_reads_the_screen_and_strips(self) -> None:
        fake = FakeHc().on(
            "terminal.read", {"text": "  screen \n", "complete": True, "how": "screen"}
        )
        assert await _manager(fake).capture_pane("t1") == "screen"
        assert fake.params("terminal.read") == {"terminal": "t1", "lines": 0}

    async def test_capture_failure_is_none(self) -> None:
        fake = FakeHc().on("terminal.read", SocketRpcError('no terminal "t1"'))
        assert await _manager(fake).capture_pane("t1") is None

    async def test_foreground_has_no_tty(self) -> None:
        fake = FakeHc().on("terminal.get", _term("t1", argv=("claude", "-p")))
        info = await _manager(fake).foreground("t1")
        assert info is not None
        assert info.argv == ["claude", "-p"]
        assert info.pgid == info.pid == 123
        assert info.tty == ""

    async def test_foreground_none_without_a_program(self) -> None:
        for record in (_term("t1", argv=None), _term("t1", state="finished")):
            fake = FakeHc().on("terminal.get", record)
            assert await _manager(fake).foreground("t1") is None

    async def test_pane_dims(self) -> None:
        fake = FakeHc().on("terminal.get", _term("t1"))
        dims = await _manager(fake).pane_dims("t1")
        assert dims is not None
        assert (dims.width, dims.height) == (200, 120)


class TestLifecycle:
    async def test_kill_success_and_absence_race(self) -> None:
        not_found = {"kind": "not_found", "hint": "see `hc ls --all`"}
        for outcome in (
            {"address": "t1", "state": "finished"},
            SocketRpcError('no terminal "t1"', -32000, not_found),
        ):
            fake = FakeHc().on("terminal.kill", outcome)
            assert await _manager(fake).kill_window("t1") is True

    async def test_kill_rm_race_without_a_quoted_name_reports_failure(self) -> None:
        # The unquoted rm-race spelling (probed on the kill response) does not
        # name the address quoted, so the kill reports failure and the poll's
        # liveness backstop owns the cleanup.
        fake = FakeHc().on(
            "terminal.kill",
            SocketRpcError("t1 was removed", -32000, {"kind": "not_found"}),
        )
        assert await _manager(fake).kill_window("t1") is False

    async def test_kill_other_failure_is_false(self) -> None:
        fake = FakeHc().on("terminal.kill", SocketRpcError("hc socket timed out"))
        assert await _manager(fake).kill_window("t1") is False

    async def test_rename_writes_the_reserved_label(self) -> None:
        fake = FakeHc().on("terminal.label", _term("t1"))
        assert await _manager(fake).rename_window("t1", "My Topic!") is True
        assert fake.params("terminal.label") == {
            "terminal": "t1",
            "labels": {"ccgram-name": "my-topic"},
        }

    async def test_rename_refuses_unsluggable_names(self) -> None:
        fake = FakeHc().on("terminal.label", _term("t1"))
        assert await _manager(fake).rename_window("t1", "---") is False
        assert fake.calls == []

    async def test_pane_and_workspace_surfaces(self) -> None:
        manager = _manager(FakeHc())
        assert await manager.list_panes("t1") == []
        assert await manager.split_window("t1") is None
        assert await manager.list_workspaces() == []

    async def test_provider_title_round_trip(self) -> None:
        fake = FakeHc().on("terminal.label", _term("t1"))
        await _manager(fake).stamp_pane_title("t1", "claude")
        assert fake.params("terminal.label") == {
            "terminal": "t1",
            "labels": {"ccgram-provider": "claude"},
        }
        reader = FakeHc().on(
            "terminal.get", _term("t1", labels={"ccgram-provider": "claude"})
        )
        assert await _manager(reader).get_pane_title("t1") == "ccgram:claude"

    async def test_get_pane_title_without_a_stamped_label(self) -> None:
        fake = FakeHc().on("terminal.get", _term("t1"))
        assert await _manager(fake).get_pane_title("t1") == ""


class TestCreateTopicTarget:
    async def test_run_params_scrub_and_labels(self, tmp_path) -> None:
        fake = FakeHc()
        fake.on("hello", _hello())
        fake.on("terminal.run", _term("t9", name="ccg-my-topic"))
        fake.on("terminal.get", _term("t9", state="live"))
        target = await _manager(fake).create_topic_target(
            str(tmp_path),
            launch_command="claude",
            workspace_id=None,
            window_name="My Topic",
            agent_args="--resume",
        )
        assert target.target_id == "t9"
        assert target.window_id == "t9"
        assert target.pane_id == ""
        assert target.label == "ccg-my-topic"
        params = fake.params("terminal.run")
        assert params["line"] == "claude --resume"
        assert params["cwd"] == str(tmp_path)
        assert params["labels"] == {"ccgram": "1"}
        assert params["no_notify"] is True
        assert params["rm"] is True
        # TASK-72 gate 8 bis: the creation env carries this bridge's
        # CCGRAM_DIR so hooks write to the right session map.
        assert set(params["env"]) == set(IDENTITY_SCRUB_ENV) | {"CCGRAM_DIR"}
        assert params["env"]["CCGRAM_DIR"]  # present and non-empty

    async def test_workspace_refusal(self, tmp_path) -> None:
        fake = FakeHc()
        with pytest.raises(HcError, match="no workspaces"):
            await _manager(fake).create_topic_target(
                str(tmp_path), launch_command="claude", workspace_id="w1"
            )
        assert fake.calls == []

    async def test_missing_directory_refusal(self) -> None:
        fake = FakeHc()
        with pytest.raises(HcError, match="does not exist"):
            await _manager(fake).create_topic_target(
                "/nonexistent-dir-xyz", launch_command="claude", workspace_id=None
            )
        assert fake.calls == []

    async def test_liveness_poll_and_rollback_of_exactly_the_created_terminal(
        self, tmp_path, monkeypatch
    ) -> None:
        from ccgram.multiplexer import hc as hc_module

        monkeypatch.setattr(hc_module, "_CREATION_LIVE_TIMEOUT_SECONDS", 0.0)
        fake = FakeHc()
        fake.on("terminal.run", _term("t9"))

        def spawn_pending(_params: dict) -> dict:
            record = _term("t9", state="live")
            record["reason"] = "spawn_pending"
            return record

        fake.on("terminal.get", spawn_pending)
        with pytest.raises(HcError, match="live"):
            await _manager(fake).create_topic_target(
                str(tmp_path), launch_command="claude", workspace_id=None
            )
        # Every call is preceded by the fence's hello.
        assert fake.methods() == [
            "hello",
            "terminal.run",
            "hello",
            "terminal.get",
            "hello",
            "terminal.kill",
            "hello",
            "terminal.rm",
        ]
        assert fake.params("terminal.kill") == {"terminal": "t9"}
        assert fake.params("terminal.rm") == {"terminal": "t9"}

    async def test_name_collision_retries_once_unnamed(self, tmp_path) -> None:
        fake = FakeHc().on("hello", _hello())
        attempts: list[dict] = []

        def run(params: dict) -> object:
            attempts.append(params)
            if "name" in params:
                return SocketRpcError(
                    'a live terminal is already named "ccg-taken"',
                    -32000,
                    {"kind": "name_taken", "hint": "pick another name"},
                )
            return _term("t9")

        fake.on("terminal.run", run)
        fake.on("terminal.get", _term("t9", state="live"))
        target = await _manager(fake).create_topic_target(
            str(tmp_path),
            launch_command="claude",
            workspace_id=None,
            window_name="ccg-taken",
        )
        assert len(attempts) == 2
        assert "name" in attempts[0]
        assert "name" not in attempts[1]
        # Display falls back to the address when the name could not be kept.
        assert target.label == "t9"

    async def test_name_collision_prose_fallback_still_retries_unnamed(
        self, tmp_path
    ) -> None:
        # A refusal with no data payload (a kind not carried on the wire).
        fake = FakeHc()
        attempts: list[dict] = []

        def run(params: dict) -> object:
            attempts.append(params)
            if "name" in params:
                return SocketRpcError(
                    'a live terminal is already named "ccg-taken"', -32000
                )
            return _term("t9")

        fake.on("terminal.run", run)
        fake.on("terminal.get", _term("t9", state="live"))
        target = await _manager(fake).create_topic_target(
            str(tmp_path),
            launch_command="claude",
            workspace_id=None,
            window_name="ccg-taken",
        )
        assert len(attempts) == 2
        assert target.label == "t9"

    async def test_spawn_failure_does_not_retry_when_the_name_was_not_the_cause(
        self, tmp_path
    ) -> None:
        fake = FakeHc()
        runs: list[dict] = []

        def run(params: dict) -> object:
            runs.append(params)
            return SocketRpcError("cwd does not exist")

        fake.on("terminal.run", run)
        with pytest.raises(HcError):
            await _manager(fake).create_topic_target(
                str(tmp_path),
                launch_command="claude",
                workspace_id=None,
                window_name="ccg-x",
            )
        assert len(runs) == 1

    async def test_invalid_params_naming_the_name_retries_once_unnamed(
        self, tmp_path
    ) -> None:
        # Probed wire shape (hc 0.1.22): the core's name grammar refusal.
        fake = FakeHc()
        attempts: list[dict] = []

        def run(params: dict) -> object:
            attempts.append(params)
            if "name" in params:
                return SocketRpcError(
                    'bad name "ccg-x": use 1-32 of a-z 0-9 - _ . starting '
                    "with a letter or digit, not shaped like an id (t7)",
                    -32000,
                    {"kind": "invalid_params"},
                )
            return _term("t9")

        fake.on("terminal.run", run)
        fake.on("terminal.get", _term("t9", state="live"))
        target = await _manager(fake).create_topic_target(
            str(tmp_path),
            launch_command="claude",
            workspace_id=None,
            window_name="ccg-x",
        )
        assert len(attempts) == 2
        assert "name" in attempts[0]
        assert "name" not in attempts[1]
        assert target.label == "t9"

    async def test_invalid_params_not_naming_the_name_fails_without_retry(
        self, tmp_path
    ) -> None:
        # A grammar refusal for another field quotes no name: one attempt.
        fake = FakeHc()
        runs: list[dict] = []

        def run(params: dict) -> object:
            runs.append(params)
            return SocketRpcError(
                'bad line "claude"', -32000, {"kind": "invalid_params"}
            )

        fake.on("terminal.run", run)
        with pytest.raises(HcError):
            await _manager(fake).create_topic_target(
                str(tmp_path),
                launch_command="claude",
                workspace_id=None,
                window_name="ccg-x",
            )
        assert len(runs) == 1

    async def test_create_window_wraps_the_tuple(self, tmp_path) -> None:
        fake = FakeHc()
        fake.on("hello", _hello())
        fake.on("terminal.run", _term("t9", name="ccg-agent"))
        fake.on("terminal.get", _term("t9", state="live"))
        success, message, name, window_id = await _manager(fake).create_window(
            str(tmp_path), launch_command="claude"
        )
        assert success is True
        assert window_id == "t9"
        assert name == "ccg-agent"
        assert "hc" in message

    async def test_create_window_requires_a_sessionful_agent(self) -> None:
        success, _message, _name, window_id = await _manager(FakeHc()).create_window(
            "/tmp", start_agent=False, launch_command=None
        )
        assert success is False
        assert window_id == ""

    async def test_worktrees_are_not_native(self) -> None:
        assert await _manager(FakeHc()).create_worktree_window(
            "/repo", "/repo.wt", "ccg/x"
        ) == (False, "hc has no native worktrees", "", "")


class TestFindWindowById:
    async def test_resolves_through_the_listing(self) -> None:
        fake = _listing(_term("t1", name="agent"), _term("t2", argv=("sh",)))
        window = await _manager(fake).find_window_by_id("t1")
        assert window is not None
        assert window.window_id == "t1"

    async def test_missing_or_unknown_is_none(self) -> None:
        fake = _listing(_term("t1"))
        manager = _manager(fake)
        assert await manager.find_window_by_id("t2") is None
        broken = FakeHc().on("terminal.list", SocketRpcError("down"))
        assert await _manager(broken).find_window_by_id("t1") is None


# ── core identity fence ────────────────────────────────────────────────


def _other_core() -> dict:
    return {"core": {"id": "core-2", "name": "bird"}, "generation": 1}


def _fenced(pinned: str | None = "core-1") -> tuple[FakeHc, HcManager, MemoryPin]:
    fake = _listing(_term("t1"))
    fake.on("terminal.get", _term("t1"))
    fake.on("terminal.send", {})
    fake.on("terminal.keys", {})
    fake.on("terminal.kill", {})
    fake.on("terminal.run", _term("t9"))
    pin = MemoryPin(pinned)
    return fake, _manager(fake, pin=pin), pin


class TestCoreIdentityFence:
    async def test_a_core_swapped_between_two_calls_is_caught(self) -> None:
        # No call fails across a fast restart, so nothing but a per-call check
        # can notice; the new core's not_found must not read as a death.
        fake, manager, _pin = _fenced()
        assert await manager.window_exists("t1") is True
        fake.on("hello", _other_core())
        fake.on(
            "terminal.get",
            SocketRpcError('no terminal "t1"', -32000, {"kind": "not_found"}),
        )
        assert await manager.window_exists("t1") is None
        assert fake.methods().count("terminal.get") == 1

    async def test_the_first_mutation_pins_the_observed_core(self) -> None:
        fake, manager, pin = _fenced(pinned=None)
        assert await manager.send("t1", "hi") is True
        assert pin.pinned == "core-1"

    async def test_reads_never_pin(self) -> None:
        fake, manager, pin = _fenced(pinned=None)
        assert await manager.list_windows_for_reconciliation() is not None
        assert await manager.window_exists("t1") is True
        assert pin.pinned is None

    async def test_mismatch_fails_closed_everywhere(self, tmp_path) -> None:
        fake, manager, _pin = _fenced()
        fake.on("hello", _other_core())
        assert await manager.list_windows_for_reconciliation() is None
        assert await manager.list_windows() == []
        assert await manager.window_exists("t1") is None
        assert await manager.send("t1", "hi") is False
        assert await manager.kill_window("t1") is False
        assert await manager.rename_window("t1", "x") is False
        with pytest.raises(HcError):
            await manager.create_topic_target(
                str(tmp_path), launch_command="claude", workspace_id=None
            )
        assert set(fake.methods()) == {"hello"}

    async def test_creation_on_a_foreign_core_names_the_cause(self, tmp_path) -> None:
        fake, manager, _pin = _fenced()
        fake.on("hello", _other_core())
        with pytest.raises(HcError, match="core identity changed"):
            await manager.create_topic_target(
                str(tmp_path), launch_command="claude", workspace_id=None
            )

    async def test_mismatch_warning_is_logged_once(self) -> None:
        from structlog.testing import capture_logs

        fake, manager, _pin = _fenced()
        fake.on("hello", _other_core())
        with capture_logs() as logs:
            for _ in range(3):
                await manager.list_windows()
        warnings = [log for log in logs if log["log_level"] == "warning"]
        assert len(warnings) == 1
        assert warnings[0]["pinned"] == "core-1"
        assert warnings[0]["observed"] == "core-2"

    async def test_a_core_swapped_behind_a_dead_socket_is_caught(self) -> None:
        fake, manager, _pin = _fenced()
        assert await manager.list_windows_for_reconciliation() is not None
        fake.on("terminal.list", SocketRpcError("down"))
        assert await manager.list_windows_for_reconciliation() is None
        fake.on("terminal.list", {"terminals": []})
        fake.on("hello", _other_core())
        assert await manager.list_windows_for_reconciliation() is None
        assert fake.methods().count("terminal.list") == 2

    async def test_watch_events_never_opens_the_stream_on_mismatch(
        self, monkeypatch
    ) -> None:
        import asyncio

        from ccgram.multiplexer import hc as hc_module

        monkeypatch.setattr(hc_module, "_STREAM_BACKOFF_BASE", 0.01)
        fake, _unused, pin = _fenced()
        fake.on("hello", _other_core())
        opened: list[str] = []

        def opener(path: str):
            opened.append(path)
            raise AssertionError("stream opened against a foreign core")

        manager = HcManager(
            socket_path="/tmp/hc-test.sock",
            transport=fake,
            stream_opener=opener,
            core_pin=pin,
            own_terminal_id="",
        )
        stream = manager.watch_events(["t1"])
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(stream.__anext__(), timeout=0.2)
        await stream.aclose()
        assert opened == []

    async def test_the_event_stream_pins_before_any_mutation(self) -> None:
        # Adoption binds without a mutating RPC; the stream the bridge opens
        # for its bindings is what pins the core in that case.
        import asyncio

        fake, _unused, pin = _fenced(pinned=None)

        async def opener(_path: str):
            await asyncio.sleep(3600)
            yield {}

        manager = HcManager(
            socket_path="/tmp/hc-test.sock",
            transport=fake,
            stream_opener=opener,
            core_pin=pin,
            own_terminal_id="",
        )
        stream = manager.watch_events(["t1"])
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(stream.__anext__(), timeout=0.2)
        await stream.aclose()
        assert pin.pinned == "core-1"

    async def test_hello_without_a_core_id_fails_closed(self) -> None:
        fake, manager, pin = _fenced(pinned=None)
        fake.on("hello", {"generation": 1})
        assert await manager.list_windows_for_reconciliation() is None
        assert pin.pinned is None
        assert "terminal.list" not in fake.methods()

    async def test_corrupt_pin_file_fails_closed(self, tmp_path) -> None:
        pin_path = tmp_path / "hc_core_pin.json"
        pin_path.write_text("{not json")
        fake = _listing(_term("t1"))
        manager = _manager(fake, pin=CorePinStore(pin_path))
        assert await manager.list_windows_for_reconciliation() is None
        assert "terminal.list" not in fake.methods()
        assert pin_path.read_text() == "{not json"

    async def test_ensure_session_does_not_pin_or_raise_on_mismatch(self) -> None:
        fake, manager, pin = _fenced()
        fake.on("hello", _other_core())
        await manager.ensure_session()
        assert pin.pinned == "core-1"
        pin.pinned = None
        await manager.ensure_session()
        assert pin.pinned is None


class TestCorePinStore:
    def test_round_trip_and_absent(self, tmp_path) -> None:
        store = CorePinStore(tmp_path / "sub" / "pin.json")
        assert store.read() is None
        store.write("core-9")
        assert store.read() == "core-9"

    @pytest.mark.parametrize("content", ["[]", '{"core_id": ""}', "garbage"])
    def test_untrusted_content_raises(self, tmp_path, content: str) -> None:
        path = tmp_path / "pin.json"
        path.write_text(content)
        with pytest.raises(CorePinError):
            CorePinStore(path).read()

    def test_undecodable_bytes_raise(self, tmp_path) -> None:
        path = tmp_path / "pin.json"
        path.write_bytes(b"\xff\xfe\x00")
        with pytest.raises(CorePinError):
            CorePinStore(path).read()

    @pytest.mark.parametrize(
        ("pinned", "observed", "expected"),
        [
            (None, "core-1", True),
            ("core-1", "core-1", True),
            ("core-1", "core-2", False),
            ("core-1", None, False),
        ],
    )
    def test_core_matches_pin(
        self, tmp_path, monkeypatch, pinned, observed, expected
    ) -> None:
        from ccgram.multiplexer import hc_core_pin

        store = CorePinStore(tmp_path / "pin.json")
        if pinned is not None:
            store.write(pinned)
        calls: list[str] = []

        def fake_request(_socket, method, _params, **_kw):
            calls.append(method)
            if observed is None:
                raise SocketRpcError("down")
            return {"result": {"core": {"id": observed}}}

        monkeypatch.setattr(hc_core_pin, "request_sync", fake_request)
        assert hc_core_pin.core_matches_pin("/tmp/x.sock", store) is expected
        # No pin means no bridge bound anything: the socket is not touched.
        assert calls == ([] if pinned is None else ["hello"])

    def test_a_corrupt_pin_never_matches(self, tmp_path) -> None:
        from ccgram.multiplexer.hc_core_pin import core_matches_pin

        path = tmp_path / "pin.json"
        path.write_text("garbage")
        assert core_matches_pin("/tmp/x.sock", CorePinStore(path)) is False

    def test_default_path_resolves_lazily(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv("CCGRAM_DIR", str(tmp_path))
        store = CorePinStore()
        assert store.path == tmp_path / "hc_core_pin.json"
