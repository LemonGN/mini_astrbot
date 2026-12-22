"""Exercise standalone plugin loading and generator-driven replies."""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

EXAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXAMPLE_ROOT))


class HelloWorldCommandTests(unittest.TestCase):
    """Exercise the transplanted plugin through the terminal adapter."""

    def test_helloworld_replies_without_calling_the_model(self) -> None:
        """Discover the external command and return its yielded reply."""
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-c",
                "import asyncio, logging, sys; "
                "from astrbot_mini.core.initial_loader import InitialLoader; "
                "logging.basicConfig(level=logging.INFO, stream=sys.stdout); "
                "asyncio.run(InitialLoader().start(provider_name='mock'))",
            ],
            input="/help\n/helloworld extra text\n/quit\n",
            text=True,
            encoding="utf-8",
            capture_output=True,
            cwd=EXAMPLE_ROOT,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("/helloworld", result.stdout)
        self.assertIn(
            "bot> [MiniAstrBot] Hello, learner, 你发了 /helloworld extra text!",
            result.stdout,
        )
        self.assertNotIn("[agent]", result.stdout)
        self.assertEqual(result.stdout.count("bot> [MiniAstrBot] Hello, learner,"), 3)
        self.assertIn("[shutdown] Event bus stopped.", result.stdout)


class PluginLifecycleTests(unittest.IsolatedAsyncioTestCase):
    """Verify plugin lifecycle hooks and registration metadata."""

    async def test_discovery_registers_metadata_and_calls_lifecycle_hooks(self) -> None:
        """Load the external Star subclass and close it during termination."""
        from astrbot_mini.api.star import Context
        from astrbot_mini.core.conversation_mgr import ConversationManager
        from astrbot_mini.core.star.star_manager import PluginManager
        from data.plugins.helloworld.main import MyPlugin

        manager = PluginManager(Context(ConversationManager()))
        with (
            patch.object(MyPlugin, "initialize", new_callable=AsyncMock) as initialize,
            patch.object(MyPlugin, "terminate", new_callable=AsyncMock) as terminate,
        ):
            await manager.reload()
            plugin = next(
                item for item in manager.plugins if isinstance(item, MyPlugin)
            )
            self.assertEqual(plugin.plugin_metadata["name"], "helloworld")
            self.assertEqual(manager.handlers["helloworld"].__self__, plugin)
            self.assertIn("helloworld", manager.context.commands)
            initialize.assert_awaited_once()
            await manager.terminate()
            terminate.assert_awaited_once()


class PluginReplyPipelineTests(unittest.IsolatedAsyncioTestCase):
    """Verify yielded replies traverse decoration and delivery exactly once."""

    async def test_each_yield_produces_one_decorated_reply(self) -> None:
        """Process multiple results without duplicating the pipeline tail."""
        from astrbot_mini.api.event import AstrMessageEvent, MessageEventResult
        from astrbot_mini.api.star import Context
        from astrbot_mini.core.config import AstrBotConfig
        from astrbot_mini.core.conversation_mgr import ConversationManager
        from astrbot_mini.core.pipeline.context import PipelineContext
        from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
        from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
        from astrbot_mini.core.star.filter import CommandFilter
        from astrbot_mini.core.star.star_handler import StarHandlerMetadata
        from astrbot_mini.core.star.star_manager import PluginManager

        replies = []

        class CapturingEvent(AstrMessageEvent):
            """Capture delivered text independently from pending result state."""

            async def send(self, result: MessageEventResult) -> None:
                """Record a reply at the actual transport boundary.

                Args:
                    result: Decorated message being delivered.
                """
                replies.append(result.text)

        async def twice(event: AstrMessageEvent):
            """Yield two independent replies for the same command.

            Args:
                event: Event used to create plain-text results.

            Yields:
                One result per intended reply.
            """
            yield event.plain_result("first")
            yield event.plain_result("second")

        conversations = ConversationManager()
        manager = PluginManager(Context(conversations))
        manager.handlers["twice"] = twice
        manager.star_handlers.append(
            StarHandlerMetadata(twice, [CommandFilter("twice")], "twice")
        )
        agent = AsyncMock()
        scheduler = PipelineScheduler(
            PipelineContext(
                AstrBotConfig(provider_name="mock"), manager, conversations, agent
            )
        )
        event = CapturingEvent(AstrBotMessage("/twice", "learner", "local"))
        await scheduler.initialize()
        await scheduler.execute(event)
        self.assertEqual(replies, ["[MiniAstrBot] first", "[MiniAstrBot] second"])
        agent.text_chat.assert_not_awaited()

    async def test_handler_is_closed_when_delivery_fails(self) -> None:
        """Release generator resources when a later pipeline stage raises."""
        from astrbot_mini.api.event import AstrMessageEvent, MessageEventResult
        from astrbot_mini.api.star import Context
        from astrbot_mini.core.config import AstrBotConfig
        from astrbot_mini.core.conversation_mgr import ConversationManager
        from astrbot_mini.core.pipeline.context import PipelineContext
        from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
        from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
        from astrbot_mini.core.star.filter import CommandFilter
        from astrbot_mini.core.star.star_handler import StarHandlerMetadata
        from astrbot_mini.core.star.star_manager import PluginManager

        closed = []

        class FailingEvent(AstrMessageEvent):
            """Simulate a transport failure after a plugin has yielded."""

            async def send(self, result: MessageEventResult) -> None:
                """Reject transport delivery.

                Args:
                    result: Message that cannot be delivered.

                Raises:
                    RuntimeError: Simulated transport failure.
                """
                raise RuntimeError("Transport disconnected")

        async def guarded(event: AstrMessageEvent):
            """Keep cleanup attached to the handler generator.

            Args:
                event: Event used to create a reply.

            Yields:
                A pending reply before a simulated delivery failure.
            """
            try:
                yield event.plain_result("pending")
            finally:
                closed.append(True)

        conversations = ConversationManager()
        manager = PluginManager(Context(conversations))
        manager.handlers["guarded"] = guarded
        manager.star_handlers.append(
            StarHandlerMetadata(guarded, [CommandFilter("guarded")], "guarded")
        )
        scheduler = PipelineScheduler(
            PipelineContext(
                AstrBotConfig(provider_name="mock"), manager, conversations, AsyncMock()
            )
        )
        event = FailingEvent(AstrBotMessage("/guarded", "learner", "local"))
        await scheduler.initialize()
        with self.assertRaisesRegex(RuntimeError, "Transport disconnected"):
            await scheduler.execute(event)
        self.assertEqual(closed, [True])

    async def test_stopped_event_does_not_resume_the_handler(self) -> None:
        """Close a suspended handler before executing post-yield side effects."""
        from astrbot_mini.api.event import AstrMessageEvent, MessageEventResult
        from astrbot_mini.api.star import Context
        from astrbot_mini.core.config import AstrBotConfig
        from astrbot_mini.core.conversation_mgr import ConversationManager
        from astrbot_mini.core.pipeline.context import PipelineContext
        from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
        from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
        from astrbot_mini.core.star.filter import CommandFilter
        from astrbot_mini.core.star.star_handler import StarHandlerMetadata
        from astrbot_mini.core.star.star_manager import PluginManager

        delivered = []
        progress = []

        class StoppingEvent(AstrMessageEvent):
            """Stop processing after one result reaches the transport."""

            async def send(self, result: MessageEventResult) -> None:
                """Deliver one reply and stop further propagation.

                Args:
                    result: Decorated reply to deliver.
                """
                delivered.append(result.text)
                self.stop_event()

        async def guarded(event: AstrMessageEvent):
            """Record whether the framework resumes a stopped handler.

            Args:
                event: Event used to produce replies.

            Yields:
                Replies separated by an observable side effect.
            """
            try:
                yield event.plain_result("first")
                progress.append("resumed")
                yield event.plain_result("second")
            finally:
                progress.append("closed")

        conversations = ConversationManager()
        manager = PluginManager(Context(conversations))
        manager.handlers["guarded"] = guarded
        manager.star_handlers.append(
            StarHandlerMetadata(guarded, [CommandFilter("guarded")], "guarded")
        )
        scheduler = PipelineScheduler(
            PipelineContext(
                AstrBotConfig(provider_name="mock"), manager, conversations, AsyncMock()
            )
        )
        event = StoppingEvent(AstrBotMessage("/guarded", "learner", "local"))
        await scheduler.initialize()
        await scheduler.execute(event)
        self.assertEqual(delivered, ["[MiniAstrBot] first"])
        self.assertEqual(progress, ["closed"])


if __name__ == "__main__":
    unittest.main()
