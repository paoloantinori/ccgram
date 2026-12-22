"""First-tracking seed rule (TASK-77 delivery-gap fix, 2026-12-22).

A session that starts producing before the bridge learns about it must not
lose its pending reply to the EOF seed: the seed lands after the newest
in-window user record, and degrades to EOF when no recent user prompt
exists (never-replay guarantee for older conversations).
"""

import json
import time
from pathlib import Path

from ccgram.transcript_reader import _seed_offset_after_last_user_record

UNCAPPED = 10**9

NOW = 1_800_000_000.0


def _write(path: Path, records: list[dict]) -> None:
    payload = b""
    for record in records:
        payload += (json.dumps(record) + "\n").encode()
    path.write_bytes(payload)


def _user(stamp: float, text: str) -> dict:
    iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp))
    return {"type": "user", "timestamp": iso, "message": {"content": text}}


def _assistant(stamp: float, text: str) -> dict:
    iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp))
    return {"type": "assistant", "timestamp": iso, "message": {"content": text}}


def test_seed_lands_after_the_last_recent_user_record(tmp_path: Path) -> None:
    file_path = tmp_path / "s.jsonl"
    old = NOW - 4000
    records = [
        _user(old, "vecchio prompt"),
        _assistant(old + 5, "vecchia risposta"),
        _user(NOW - 60, "ciao, sei vivo?"),
        _assistant(NOW - 30, "Si, ci sono."),
    ]
    _write(file_path, records)

    seed = _run_seed(file_path)

    # Expected: right after the recent prompt's line, so the unread tail is
    # exactly the reply the user is still owed.
    expected_seed = sum(
        len((json.dumps(record) + "\n").encode()) for record in records[:3]
    )
    assert seed == expected_seed
    tail = file_path.read_bytes()[seed:].decode()
    assert "Si, ci sono." in tail
    assert "vecchia risposta" not in tail


def test_no_recent_user_record_degrades_to_eof(tmp_path: Path) -> None:
    file_path = tmp_path / "s.jsonl"
    old = NOW - 4000
    _write(
        file_path,
        [_user(old, "vecchio prompt"), _assistant(old + 5, "vecchia risposta")],
    )

    assert _run_seed(file_path) == file_path.stat().st_size


def test_empty_file_seeds_at_zero(tmp_path: Path) -> None:
    file_path = tmp_path / "s.jsonl"
    file_path.write_bytes(b"")

    assert _run_seed(file_path) == 0


def test_missing_file_seeds_at_zero(tmp_path: Path) -> None:
    seed = _seed_offset_after_last_user_record(
        tmp_path / "assente.jsonl", NOW, eof=0, cap_bytes=UNCAPPED
    )
    assert seed == 0


def test_multiple_recent_prompts_seed_after_the_last(tmp_path: Path) -> None:
    file_path = tmp_path / "s.jsonl"
    _write(
        file_path,
        [
            _user(NOW - 120, "primo"),
            _assistant(NOW - 100, "risposta primo"),
            _user(NOW - 30, "secondo"),
            _assistant(NOW - 10, "risposta secondo"),
        ],
    )

    seed = _run_seed(file_path)

    tail = file_path.read_bytes()[seed:].decode()
    assert "risposta secondo" in tail
    assert "primo" not in tail
    assert '"type": "user"' not in tail


def test_unparseable_user_lines_are_ignored(tmp_path: Path) -> None:
    file_path = tmp_path / "s.jsonl"
    good = (json.dumps(_user(NOW - 60, " valido ")) + "\n").encode()
    reply = (
        json.dumps(_assistant(NOW - 30, "risposta dopo riga rotta")) + "\n"
    ).encode()
    file_path.write_bytes(b'{broken json "type":"user"\n' + good + reply)

    seed = _run_seed(file_path)

    # The broken line must not count as a user prompt: the seed follows the
    # only parseable recent user record.
    assert seed == len(b'{broken json "type":"user"\n') + len(good)
    assert "risposta dopo riga rotta" in file_path.read_bytes()[seed:].decode()


def test_last_record_is_the_user_prompt_seeds_at_eof(tmp_path: Path) -> None:
    file_path = tmp_path / "s.jsonl"
    _write(file_path, [_user(NOW - 60, "prompt senza risposta")])

    assert _run_seed(file_path) == file_path.stat().st_size


def test_substring_in_non_user_record_does_not_move_the_seed(tmp_path: Path) -> None:
    file_path = tmp_path / "s.jsonl"
    quoting = {
        "type": "tool_result",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - 50)),
        "content": 'echo {"type":"user","message":"citato da un tool"}',
    }
    records = [
        _user(NOW - 60, "prompt vero"),
        quoting,
        _assistant(NOW - 30, "risposta vera"),
    ]
    _write(file_path, records)

    seed = _run_seed(file_path)

    expected_seed = sum(
        len((json.dumps(record) + "\n").encode()) for record in records[:1]
    )
    assert seed == expected_seed
    tail = file_path.read_bytes()[seed:].decode()
    assert "risposta vera" in tail


def _run_seed(file_path: Path) -> int:
    return _seed_offset_after_last_user_record(
        file_path, NOW, eof=file_path.stat().st_size, cap_bytes=UNCAPPED
    )


def test_cap_bounds_the_delivered_tail(tmp_path: Path) -> None:
    file_path = tmp_path / "s.jsonl"
    blob = "x" * 200
    _write(file_path, [_user(NOW - 60, "prompt"), _assistant(NOW - 30, blob)])
    size = file_path.stat().st_size
    prompt_end = len((json.dumps(_user(NOW - 60, "prompt")) + "\n").encode())

    # A cap covering the whole file scans every line: the seed follows the
    # prompt, and the reply (and only it) is the delivered tail.
    generous = _seed_offset_after_last_user_record(
        file_path, NOW, eof=size, cap_bytes=size + 10
    )
    assert generous == prompt_end

    # A cap whose floor straddles the prompt line skips that line by the
    # complete-line rule: the prompt is not in the window, nothing is owed,
    # and the seed stays at EOF. Bounded replay wins over a boundary prompt.
    straddling = _seed_offset_after_last_user_record(
        file_path, NOW, eof=size, cap_bytes=size - prompt_end + 10
    )
    assert straddling == size


def test_io_failure_falls_back_to_eof_never_zero(tmp_path: Path) -> None:
    # Missing file with a caller-known size: the scan fails, the seed must
    # stay at eof, never 0 (a zero seed would replay the whole transcript).
    seed = _seed_offset_after_last_user_record(
        tmp_path / "assente.jsonl", NOW, eof=4096, cap_bytes=1024
    )
    assert seed == 4096
