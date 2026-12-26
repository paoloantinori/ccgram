"""Window-scoped join for the interactive path (TASK-192).

The AskUserQuestion keyboard waits for the user's queue to drain before
rendering, so queued work of ANY topic delays it about 3 s per message and
a wedged foreign topic can starve it for the whole 90 s cap while the
sequential monitor dispatch freezes. The wait must cover only the
question's own window: queued and in-flight work of that window, nothing
else.
"""

import asyncio

from ccgram.handlers.messaging_pipeline import message_queue as mq
from ccgram.handlers.messaging_pipeline.message_task import ContentTask


def _task(window_id: str) -> ContentTask:
    return ContentTask(
        window_id=window_id,
        parts=(f"work {window_id}",),
        thread_id=42,
        delivery_receipts=(),
    )


class TestJoinWindow:
    async def test_foreign_window_backlog_does_not_block(self) -> None:
        queue = mq._ShardedUserQueue()
        queue.put_nowait(_task("@other"))  # never settled

        # The question's window is empty: the keyboard must not wait for a
        # foreign topic's undrained backlog.
        await asyncio.wait_for(queue.join_window("@mine"), timeout=0.5)

    async def test_same_window_backlog_delays_until_settled(self) -> None:
        queue = mq._ShardedUserQueue()
        queue.put_nowait(_task("@mine"))
        waiter = asyncio.create_task(queue.join_window("@mine"))
        await asyncio.sleep(0.1)
        assert not waiter.done(), "same-window work must delay the join"

        queue.task_done(_task("@mine"))
        await asyncio.wait_for(waiter, timeout=0.5)

    async def test_inflight_task_counts_as_window_work(self) -> None:
        queue = mq._ShardedUserQueue()
        queue.put_nowait(_task("@mine"))
        extracted = await asyncio.wait_for(queue.get(), timeout=0.5)
        assert extracted.window_id == "@mine"

        # Extracted but not delivered: still the window's work.
        waiter = asyncio.create_task(queue.join_window("@mine"))
        await asyncio.sleep(0.1)
        assert not waiter.done()

        queue.task_done()  # no-arg form settles the last get
        await asyncio.wait_for(waiter, timeout=0.5)

    async def test_window_ledger_mirrors_the_global_counter(self) -> None:
        queue = mq._ShardedUserQueue()
        for window in ("@a", "@b", "@c"):
            for _ in range(3):
                queue.put_nowait(_task(window))
        queue.task_done(_task("@a"))
        queue.task_done(_task("@b"))
        queue.task_done(_task("@b"))

        per_window = sum(queue._unfinished_by_window.values())
        assert per_window == queue._unfinished
        assert queue._unfinished_by_window["@a"] == 2

    async def test_extracted_tasks_settle_on_their_own_window(self) -> None:
        """Settling extracted tasks routes to each task's own shard key.

        The production compensation path settles merged extras with
        task_done(dispatched task); keys coincide there because merging is
        same-window by contract, so this covers the routing rule both rely
        on: the task object names the window.
        """
        queue = mq._ShardedUserQueue()
        queue.put_nowait(_task("@mine"))
        queue.put_nowait(_task("@mine"))
        first = await queue.get()
        second = await queue.get()

        queue.task_done(first)
        queue.task_done(second)
        await asyncio.wait_for(queue.join_window("@mine"), timeout=0.5)
