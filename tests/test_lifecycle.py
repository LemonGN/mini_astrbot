"""Verify partial initialization and ordered shutdown of owned async tasks."""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astrbot_mini.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot_mini.core.event_bus import EventBus
from astrbot_mini.core.initial_loader import InitialLoader
from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
from astrbot_mini.core.platform.astr_message_event import AstrMessageEvent
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
from astrbot_mini.core.platform.manager import PlatformManager
from astrbot_mini.core.provider.manager import ProviderManager
from astrbot_mini.core.star.star_manager import PluginManager


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    """Keep resources alive until every task using them has finished."""

    async def test_provider_initialization_failure_closes_partial_resources(
        self,
    ) -> None:
        """Run loader cleanup even before the plugin manager has been created."""
        lifecycle = AstrBotCoreLifecycle()
        provider = AsyncMock(spec=ProviderManager)
        provider.initialize.side_effect = RuntimeError("provider setup failed")
        with (
            patch(
                "astrbot_mini.core.initial_loader.AstrBotCoreLifecycle",
                return_value=lifecycle,
            ),
            patch(
                "astrbot_mini.core.core_lifecycle.ProviderManager",
                return_value=provider,
            ),
            patch("astrbot_mini.core.core_lifecycle.PluginManager") as plugins,
            self.assertRaisesRegex(RuntimeError, "provider setup failed"),
        ):
            await InitialLoader().start(provider_name="mock")

        provider.initialize.assert_awaited_once()
        provider.terminate.assert_awaited_once()
        plugins.assert_not_called()
        await lifecycle.stop()
        provider.terminate.assert_awaited_once()

    async def test_plugin_initialization_failure_terminates_plugins_then_provider(
        self,
    ) -> None:
        """Clean up a created plugin manager whose reload only partially succeeds."""
        lifecycle = AstrBotCoreLifecycle()
        order = []
        provider = AsyncMock(spec=ProviderManager)
        provider.terminate.side_effect = lambda: order.append("provider")
        plugins = AsyncMock(spec=PluginManager)
        plugins.reload.side_effect = RuntimeError("plugin setup failed")
        plugins.terminate.side_effect = lambda: order.append("plugins")
        with (
            patch(
                "astrbot_mini.core.initial_loader.AstrBotCoreLifecycle",
                return_value=lifecycle,
            ),
            patch(
                "astrbot_mini.core.core_lifecycle.ProviderManager",
                return_value=provider,
            ),
            patch(
                "astrbot_mini.core.core_lifecycle.PluginManager",
                return_value=plugins,
            ),
            self.assertRaisesRegex(RuntimeError, "plugin setup failed"),
        ):
            await InitialLoader().start(provider_name="mock")

        self.assertEqual(order, ["plugins", "provider"])
        await lifecycle.stop()
        plugins.terminate.assert_awaited_once()
        provider.terminate.assert_awaited_once()

    async def test_provider_cleanup_survives_plugin_cleanup_error(self) -> None:
        """Execute provider cleanup in finally and avoid duplicate termination."""
        lifecycle = AstrBotCoreLifecycle()
        lifecycle.plugin_manager = AsyncMock(spec=PluginManager)
        lifecycle.plugin_manager.terminate.side_effect = RuntimeError("cleanup failed")
        lifecycle.provider_manager = AsyncMock(spec=ProviderManager)

        with self.assertRaisesRegex(RuntimeError, "cleanup failed"):
            await lifecycle.stop()
        lifecycle.provider_manager.terminate.assert_awaited_once()
        await lifecycle.stop()
        lifecycle.plugin_manager.terminate.assert_awaited_once()
        lifecycle.provider_manager.terminate.assert_awaited_once()

    async def test_input_error_drains_pipeline_before_closing_services(self) -> None:
        """Cancel in-flight messages before plugin/provider termination begins."""
        lifecycle = AstrBotCoreLifecycle()
        queue = asyncio.Queue()
        event = AstrMessageEvent(AstrBotMessage("blocked", "user", "local"))
        processing_started = asyncio.Event()
        keep_running = asyncio.Event()
        order = []

        async def execute(message: AstrMessageEvent) -> None:
            """Record task cleanup before manager resources are released.

            Args:
                message: Event owned by the running pipeline task.
            """
            processing_started.set()
            try:
                await keep_running.wait()
            finally:
                order.append("pipeline")

        async def run_input(demo: bool = False) -> None:
            """Fail only after the submitted message has started processing.

            Args:
                demo: Unused CLI flag accepted by the platform interface.

            Raises:
                RuntimeError: Simulated terminal input failure.
            """
            queue.put_nowait(event)
            await processing_started.wait()
            try:
                raise RuntimeError("input failed")
            finally:
                queue.put_nowait(None)

        scheduler = AsyncMock(spec=PipelineScheduler)
        scheduler.execute.side_effect = execute
        lifecycle.event_bus = EventBus(queue, scheduler)
        lifecycle.platform_manager = AsyncMock(spec=PlatformManager)
        lifecycle.platform_manager.run.side_effect = run_input
        lifecycle.plugin_manager = AsyncMock(spec=PluginManager)
        lifecycle.plugin_manager.terminate.side_effect = lambda: order.append("plugins")
        lifecycle.provider_manager = AsyncMock(spec=ProviderManager)
        lifecycle.provider_manager.terminate.side_effect = lambda: order.append(
            "provider"
        )
        with (
            patch.object(lifecycle, "initialize", new_callable=AsyncMock),
            patch(
                "astrbot_mini.core.initial_loader.AstrBotCoreLifecycle",
                return_value=lifecycle,
            ),
            self.assertRaisesRegex(RuntimeError, "input failed"),
        ):
            await asyncio.wait_for(
                InitialLoader().start(provider_name="mock"), timeout=2
            )

        self.assertEqual(order, ["pipeline", "plugins", "provider"])
        self.assertTrue(event.completed.is_set())
        self.assertIn("cancel", event.error.lower())
        self.assertTrue(all(task.done() for task in lifecycle._tasks))
        self.assertFalse(lifecycle.event_bus._pending_tasks)
        await asyncio.wait_for(queue.join(), timeout=2)

    async def test_unexpected_bus_exit_cancels_the_waiting_input_task(self) -> None:
        """Propagate supervision errors and finish the adapter before cleanup."""
        lifecycle = AstrBotCoreLifecycle()
        input_started = asyncio.Event()
        keep_running = asyncio.Event()
        order = []

        async def dispatch() -> None:
            """Exit while the input adapter is still running."""
            await input_started.wait()

        async def run_input(demo: bool = False) -> None:
            """Remain active until lifecycle shutdown cancels the adapter.

            Args:
                demo: Unused CLI flag accepted by the platform interface.
            """
            input_started.set()
            try:
                await keep_running.wait()
            finally:
                order.append("input")

        lifecycle.event_bus = AsyncMock(spec=EventBus)
        lifecycle.event_bus.dispatch.side_effect = dispatch
        lifecycle.platform_manager = AsyncMock(spec=PlatformManager)
        lifecycle.platform_manager.run.side_effect = run_input
        lifecycle.plugin_manager = AsyncMock(spec=PluginManager)
        lifecycle.plugin_manager.terminate.side_effect = lambda: order.append("plugins")
        lifecycle.provider_manager = AsyncMock(spec=ProviderManager)
        lifecycle.provider_manager.terminate.side_effect = lambda: order.append(
            "provider"
        )
        with (
            patch.object(lifecycle, "initialize", new_callable=AsyncMock),
            patch(
                "astrbot_mini.core.initial_loader.AstrBotCoreLifecycle",
                return_value=lifecycle,
            ),
            self.assertRaisesRegex(RuntimeError, "before platform input ended"),
        ):
            await asyncio.wait_for(
                InitialLoader().start(provider_name="mock"), timeout=2
            )

        self.assertEqual(order, ["input", "plugins", "provider"])
        self.assertTrue(all(task.done() for task in lifecycle._tasks))
        await lifecycle.stop()
        lifecycle.plugin_manager.terminate.assert_awaited_once()
        lifecycle.provider_manager.terminate.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
