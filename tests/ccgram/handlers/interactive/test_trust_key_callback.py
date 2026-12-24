"""Trust-key callback parsing (TASK-191 explicit dialog buttons)."""

from ccgram.handlers.interactive.interactive_callbacks import parse_trust_key_callback


def test_parses_window_keys_and_pane() -> None:
    parsed = parse_trust_key_callback("aq:trustkey:0:hc:t8|p1:Down+Enter")
    assert parsed is not None
    target, pane, keys = parsed
    assert target == "hc:t8"
    assert pane == "p1"
    assert keys == ("Down", "Enter")


def test_parses_without_pane() -> None:
    parsed = parse_trust_key_callback("aq:trustkey:3:@12:Escape")
    assert parsed is not None
    assert parsed[0] == "@12"
    assert parsed[1] is None
    assert parsed[2] == ("Escape",)


def test_rejects_malformed_payloads() -> None:
    for data in (
        "aq:trustkey:notanumber:@12:Escape",
        "aq:trustkey:0:@12",
        "aq:trustkey:0:@12:",
        "aq:esc:0:@12",
    ):
        assert parse_trust_key_callback(data) is None, data
