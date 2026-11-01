"""Verify concurrent dispatch, per-session ordering, and queue accounting."""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astrbot_mini.core.event_bus import EventBus
from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
from astrbot_mini.core.platform.astr_message_event import AstrMessageEvent
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage


class EventBusTests(unittest.IsolatedAsyncioTestCase):
    """Exercise observable scheduling boundaries with explicit async handshakes."""

    async def test_sessions_overlap_while_one_session_keeps_fifo_order(self) -> None:
        """Drain input while preserving each session's whole-message order."""
        first = AstrMessageEvent(AstrBotMessage("a1", "user", "session-a"))
        second = AstrMessageEvent(AstrBotMessage("a2", "user", "session-a"))
        independent = AstrMessageEvent(AstrBotMessage("b1", "user", "session-b"))
        first_started = asyncio.Event()
        independent_started = asyncio.Event()
        release_first = asyncio.Event()
        entered = []

        async def execute(event: AstrMessageEvent) -> None:
            """Hold the first session while allowing the other to finish.

            Args:
                event: Message selected by the bus for pipeline execution.
            """
            entered.append(event.message_str)
            if event is first:
                first_started.set()
                await release_first.wait()
            elif event is independent:
                independent_started.set()

        scheduler = AsyncMock(spec=PipelineScheduler)
        scheduler.execute.side_effect = execute
        queue = asyncio.Queue()
        for event in (first, second, independent, None):
            queue.put_nowait(event)
        bus = EventBus(queue, scheduler)
        dispatch = asyncio.create_task(bus.dispatch())
        try:
            await asyncio.wait_for(first_started.wait(), timeout=2)
            await asyncio.wait_for(independent_started.wait(), timeout=2)
            await asyncio.wait_for(independent.completed.wait(), timeout=2)
            self.assertEqual(entered, ["a1", "b1"])
            self.assertFalse(second.completed.is_set())
            # The sentinel has ended input, but it must not discard pending work.
            self.assertFalse(dispatch.done())
            release_first.set()
            await asyncio.wait_for(dispatch, timeout=2)
            self.assertEqual(entered, ["a1", "b1", "a2"])
            self.assertTrue(first.completed.is_set())
            self.assertTrue(second.completed.is_set())
            self.assertFalse(bus._pending_tasks)
            await asyncio.wait_for(queue.join(), timeout=2)
        finally:
            release_first.set()
            dispatch.cancel()
            await asyncio.gather(dispatch, return_exceptions=True)

    async def test_failure_completes_event_and_does_not_block_later_message(
        self,
    ) -> None:
        """Release the session lock and completion count after a pipeline error."""
        failed = AstrMessageEvent(AstrBotMessage("fail", "user", "same-session"))
        later = AstrMessageEvent(AstrBotMessage("later", "user", "same-session"))
        scheduler = AsyncMock(spec=PipelineScheduler)
        scheduler.execute.side_effect = [ValueError("pipeline failed"), None]
        queue = asyncio.Queue()
        for event in (failed, later, None):
            queue.put_nowait(event)
        bus = EventBus(queue, scheduler)

        await asyncio.wait_for(bus.dispatch(), timeout=2)

        self.assertEqual(failed.error, "pipeline failed")
        self.assertIsNone(later.error)
        self.assertTrue(failed.completed.is_set())
        self.assertTrue(later.completed.is_set())
        self.assertEqual(
            [call.args[0] for call in scheduler.execute.await_args_list],
            [failed, later],
        )
        self.assertFalse(bus._pending_tasks)
        await asyncio.wait_for(queue.join(), timeout=2)

    async def test_bus_cancellation_finishes_active_and_lock_waiting_events(
        self,
    ) -> None:
        """Cancel active tasks and same-session waiters before returning shutdown."""
        first = AstrMessageEvent(AstrBotMessage("first", "user", "same-session"))
        waiting = AstrMessageEvent(AstrBotMessage("waiting", "user", "same-session"))
        independent = AstrMessageEvent(AstrBotMessage("other", "user", "other-session"))
        first_started = asyncio.Event()
        independent_started = asyncio.Event()
        keep_running = asyncio.Event()
        finished = []

        async def execute(event: AstrMessageEvent) -> None:
            """Keep both independent pipelines active until cancellation.

            Args:
                event: Message currently holding its session lock.
            """
            if event is first:
                first_started.set()
            elif event is independent:
                independent_started.set()
            try:
                await keep_running.wait()
            finally:
                finished.append(event.message_str)

        scheduler = AsyncMock(spec=PipelineScheduler)
        scheduler.execute.side_effect = execute
        queue = asyncio.Queue()
        for event in (first, waiting, independent):
            queue.put_nowait(event)
        bus = EventBus(queue, scheduler)
        dispatch = asyncio.create_task(bus.dispatch())
        try:
            await asyncio.wait_for(first_started.wait(), timeout=2)
            await asyncio.wait_for(independent_started.wait(), timeout=2)
            self.assertEqual(len(bus._pending_tasks), 3)
            dispatch.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(dispatch, timeout=2)
            self.assertCountEqual(finished, ["first", "other"])
            self.assertEqual(scheduler.execute.await_count, 2)
            for event in (first, waiting, independent):
                self.assertTrue(event.completed.is_set())
                self.assertIn("cancel", event.error.lower())
            self.assertFalse(bus._pending_tasks)
            await asyncio.wait_for(queue.join(), timeout=2)
        finally:
            keep_running.set()
            dispatch.cancel()
            await asyncio.gather(dispatch, return_exceptions=True)

    async def test_cancellation_during_normal_drain_cancels_pending_messages(
        self,
    ) -> None:
        """Keep shutdown safe even after a sentinel has already been consumed."""
        event = AstrMessageEvent(AstrBotMessage("blocked", "user", "local"))
        started = asyncio.Event()
        keep_running = asyncio.Event()

        async def execute(message: AstrMessageEvent) -> None:
            """Hold one pipeline while the bus drains after input completion.

            Args:
                message: Event owned by the outstanding task.
            """
            started.set()
            await keep_running.wait()

        scheduler = AsyncMock(spec=PipelineScheduler)
        scheduler.execute.side_effect = execute
        queue = asyncio.Queue()
        queue.put_nowait(event)
        queue.put_nowait(None)
        bus = EventBus(queue, scheduler)
        dispatch = asyncio.create_task(bus.dispatch())
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            self.assertTrue(queue.empty())
            dispatch.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(dispatch, timeout=2)
            self.assertTrue(event.completed.is_set())
            self.assertIn("cancel", event.error.lower())
            self.assertFalse(bus._pending_tasks)
            await asyncio.wait_for(queue.join(), timeout=2)
        finally:
            keep_running.set()
            dispatch.cancel()
            await asyncio.gather(dispatch, return_exceptions=True)

    async def test_task_cancelled_before_execution_still_completes_accounting(
        self,
    ) -> None:
        """Notify waiters when cancellation prevents the coroutine from starting."""
        event = AstrMessageEvent(AstrBotMessage("never-started", "user", "local"))
        scheduler = AsyncMock(spec=PipelineScheduler)
        queue = asyncio.Queue()
        queue.put_nowait(event)
        queue.put_nowait(None)
        bus = EventBus(queue, scheduler)
        create_task = asyncio.create_task

        def create_cancelled_task(coroutine):
            """Cancel synchronously, before the event loop runs the task body.

            Args:
                coroutine: Event execution coroutine created by the bus.

            Returns:
                A task cancelled before its first scheduling opportunity.
            """
            task = create_task(coroutine)
            task.cancel()
            return task

        with patch(
            "astrbot_mini.core.event_bus.asyncio.create_task",
            side_effect=create_cancelled_task,
        ):
            await asyncio.wait_for(bus.dispatch(), timeout=2)

        scheduler.execute.assert_not_awaited()
        self.assertTrue(event.completed.is_set())
        self.assertIn("cancel", event.error.lower())
        self.assertFalse(bus._pending_tasks)
        await asyncio.wait_for(queue.join(), timeout=2)


if __name__ == "__main__":
    unittest.main()
