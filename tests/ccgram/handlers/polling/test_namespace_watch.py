"""Foreign-namespace binding watch (TASK-73 item 1).

Pins the DoD: warning + ONE notice per chat, latched on the set of
foreign ids; silence when bindings are coherent with the backend (the
parallel-pilot case); re-notify only when the set changes; a failed
notice retries on the next pass instead of consuming the one-shot.
"""

import asyncio
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

from ccgram.handlers.polling import namespace_watch

BINDINGS = [
    (100, -100123, 11, "herdr-session-v1-aaa"),
    (100, -100123, 12, "herdr-session-v1-bbb"),
]
FOREIGN_IDS = {"herdr-session-v1-aaa", "herdr-session-v1-bbb"}


async def _flush_notice_tasks() -> None:
    while namespace_watch._notice_tasks:
        await asyncio.wait_for(
            asyncio.gather(*namespace_watch._notice_tasks, return_exceptions=True),
            timeout=5,
        )


class _Env:
    """Patch set for watch passes: bindings, validator, backend name, send."""

    def __init__(self, bindings, foreign_ids, *, send_ok: bool = True):
        self.safe_send = AsyncMock(
            return_value=MagicMock() if send_ok else None,
        )
        self._bindings = bindings
        self._foreign_ids = foreign_ids

    async def run(self, client) -> None:
        with ExitStack() as stack:
            stack.enter_context(
                patch.object(
                    namespace_watch,
                    "iter_bound_topics",
                    return_value=self._bindings,
                )
            )
            stack.enter_context(
                patch.object(namespace_watch, "safe_send", self.safe_send)
            )
            stack.enter_context(
                patch.object(
                    namespace_watch,
                    "is_foreign_window_id",
                    lambda window_id, *_: window_id in self._foreign_ids,
                )
            )
            stack.enter_context(
                patch.object(namespace_watch, "backend_display_name", lambda: "hc")
            )
            await namespace_watch.check_foreign_namespace_bindings(client)
            # Flush inside the patch scope: the fire-and-forget notices
            # resolve safe_send from the module namespace when they run.
            await _flush_notice_tasks()

    def notice_text(self, index: int = -1) -> str:
        assert self.safe_send.await_args_list, "no notice was sent"
        return self.safe_send.await_args_list[index].args[2]


async def test_first_detection_sends_one_notice_per_chat() -> None:
    namespace_watch.reset_for_testing()
    env = _Env(BINDINGS, FOREIGN_IDS)

    await env.run(MagicMock())
    await env.run(MagicMock())

    assert env.safe_send.await_count == 1
    assert env.safe_send.await_args_list[0].args[1] == -100123
    # The notice rides an affected topic's thread, never bare General.
    assert env.safe_send.await_args_list[0].kwargs["message_thread_id"] == 11
    text = env.notice_text()
    assert "2 topic bindings" in text
    assert "hc" in text
    assert "Retrying sends will not help" in text


async def test_coherent_bindings_stay_silent() -> None:
    namespace_watch.reset_for_testing()
    env = _Env(BINDINGS, set())

    await env.run(MagicMock())
    await env.run(MagicMock())

    assert env.safe_send.await_count == 0


async def test_changed_set_renotifies_with_new_count() -> None:
    namespace_watch.reset_for_testing()
    await _Env(BINDINGS, FOREIGN_IDS).run(MagicMock())
    shrunk = [
        (100, -100123, 11, "herdr-session-v1-aaa"),
        (100, -100123, 12, "hc:t3"),
    ]
    second = _Env(shrunk, {"herdr-session-v1-aaa"})

    await second.run(MagicMock())

    assert second.safe_send.await_count == 1
    assert "1 topic binding" in second.notice_text()


async def test_recurrence_after_a_clear_pass_notifies_again() -> None:
    namespace_watch.reset_for_testing()
    await _Env(BINDINGS, FOREIGN_IDS).run(MagicMock())
    await _Env(BINDINGS, set()).run(MagicMock())
    again = _Env(BINDINGS, FOREIGN_IDS)

    await again.run(MagicMock())

    assert again.safe_send.await_count == 1


async def test_failed_notice_retries_next_pass() -> None:
    namespace_watch.reset_for_testing()
    await _Env(BINDINGS, FOREIGN_IDS, send_ok=False).run(MagicMock())
    retry = _Env(BINDINGS, FOREIGN_IDS)

    await retry.run(MagicMock())

    assert retry.safe_send.await_count == 1


async def test_two_chats_each_notified_once() -> None:
    namespace_watch.reset_for_testing()
    bindings = BINDINGS + [(200, -100999, 21, "herdr-session-v1-aaa")]
    env = _Env(bindings, FOREIGN_IDS)

    await env.run(MagicMock())
    await env.run(MagicMock())

    assert env.safe_send.await_count == 2
    chats = sorted(call.args[1] for call in env.safe_send.await_args_list)
    assert chats == [-100999, -100123]


async def test_watch_never_raises_on_enumeration_failure() -> None:
    namespace_watch.reset_for_testing()

    def boom():
        raise RuntimeError("router not wired")

    with patch.object(namespace_watch, "iter_bound_topics", side_effect=boom):
        await namespace_watch.check_foreign_namespace_bindings(MagicMock())
