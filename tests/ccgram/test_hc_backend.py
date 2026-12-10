"""hc adapter tests: pure target helpers here, the manager contract below."""

from __future__ import annotations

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
        with pytest.raises(HcMalformedLabelError):
            decode_topic_label({"ccgram-topic-v1": value})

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
        ],
    )
    def test_slug(self, raw: str | None, expected: str | None) -> None:
        assert sanitize_terminal_name(raw) == expected

    def test_slug_stays_in_hc_charset(self) -> None:
        slug = sanitize_terminal_name('Weird "name" / with:colons\\')
        assert slug is not None
        assert 1 <= len(slug) <= HC_TERMINAL_NAME_MAX
        assert all(char in "abcdefghijklmnopqrstuvwxyz0123456789-._" for char in slug)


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
