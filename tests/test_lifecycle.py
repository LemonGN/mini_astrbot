"""Verify partial initialization and ordered shutdown of owned async tasks."""

import asyncio
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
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

    async def test_loader_uses_json_for_pipeline_settings(self) -> None:
        """Load the core JSON at startup and use defaults when it is absent."""
        settings = {
            "session_allowlist": ["terminal:FriendMessage:local"],
            "disabled_sessions": ["web:FriendMessage:S1"],
            "blocked_keywords": ["示例词"],
            "rate_limit_count": 3,
            "rate_limit_seconds": 2.5,
            "rate_limit_strategy": "stall",
            "agent_runner_type": "third-party-demo",
        }
        lifecycle = AsyncMock(spec=AstrBotCoreLifecycle)
        with (
            TemporaryDirectory() as directory,
            patch.dict(os.environ, {"MINI_RATE_LIMIT_COUNT": "invalid"}),
            patch(
                "astrbot_mini.core.initial_loader.get_astrbot_data_path",
                return_value=Path(directory),
            ),
            patch(
                "astrbot_mini.core.initial_loader.AstrBotCoreLifecycle",
                return_value=lifecycle,
            ),
        ):
            await InitialLoader().start(provider_name="mock")
            defaults = lifecycle.initialize.await_args.args[0]
            self.assertEqual(defaults.rate_limit_count, 0)
            self.assertEqual(defaults.agent_runner_type, "local")

            (Path(directory) / "cmd_config.json").write_text(
                json.dumps(settings, ensure_ascii=False), encoding="utf-8"
            )
            await InitialLoader().start(
                provider_name="mock", platform_name="web", web_port=6200
            )

        config = lifecycle.initialize.await_args.args[0]
        for name, value in settings.items():
            self.assertEqual(getattr(config, name), value)
        self.assertEqual(config.provider_name, "mock")
        self.assertEqual(config.platform_name, "web")
        self.assertEqual(config.web_port, 6200)

    async def test_loader_reports_invalid_pipeline_json_before_startup(self) -> None:
        """Identify bad core settings before creating lifecycle resources."""
        with (
            TemporaryDirectory() as directory,
            patch(
                "astrbot_mini.core.initial_loader.get_astrbot_data_path",
                return_value=Path(directory),
            ),
            patch("astrbot_mini.core.initial_loader.AstrBotCoreLifecycle") as lifecycle,
        ):
            config_path = Path(directory) / "cmd_config.json"
            for contents, error in (
                ("{", "Expecting property name"),
                ("[]", "Expected a JSON object"),
                ('{"blocked_keywords": "spam"}', "blocked_keywords must be an array"),
                ('{"rate_limit_count": true}', "rate_limit_count must be"),
                ('{"rate_limit_counts": 3}', "Unknown settings: rate_limit_counts"),
            ):
                with self.subTest(contents=contents):
                    config_path.write_text(contents, encoding="utf-8")
                    with self.assertRaisesRegex(
                        ValueError, rf"cmd_config\.json: {error}"
                    ):
                        await InitialLoader().start(provider_name="mock")

        lifecycle.assert_not_called()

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
