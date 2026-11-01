"""Exercise the plugin-to-Agent request boundary through the real pipeline."""

import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astrbot_mini.api.event import AstrMessageEvent
from astrbot_mini.api.provider import LLMResponse
from astrbot_mini.api.star import Context
from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.conversation_mgr import ConversationManager
from astrbot_mini.core.pipeline.context import PipelineContext
from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
from astrbot_mini.core.star.filter import CommandFilter
from astrbot_mini.core.star.star_handler import EventType, StarHandlerMetadata
from astrbot_mini.core.star.star_manager import PluginManager


class RequestPipelineTests(unittest.IsolatedAsyncioTestCase):
    """Keep request preparation, Agent invocation, and delivery distinct."""

    async def test_mixed_plugin_outputs_resume_after_agent_delivery(self) -> None:
        """Deliver reply/request/reply in order without duplicate tail execution."""
        replies = []
        progress = []

        class CapturingEvent(AstrMessageEvent):
            """Observe replies at the platform boundary."""

            async def send(self, result) -> None:
                """Capture a reply.

                Args:
                    result: Decorated message being delivered.
                """
                replies.append(result.text)

        async def mixed(event):
            """Request a model turn between two plain replies.

            Args:
                event: Event used to create plain results.

            Yields:
                Plain results and one prepared model request.
            """
            try:
                yield event.plain_result("before")
                progress.append(list(replies))
                yield event.request_llm(prompt="prepared prompt")
                self.assertEqual(event.get_extra("captured_answer"), "answer")
                progress.append(list(replies))
                yield event.plain_result("after")
            finally:
                progress.append("closed")

        async def respond(messages, max_steps):
            """Simulate the Agent's successful protocol update.

            Args:
                messages: Mutable conversation copy for this turn.
                max_steps: Maximum number of model requests.

            Returns:
                Final reply text.
            """
            self.assertEqual(
                messages[-1], {"role": "user", "content": "prepared prompt"}
            )
            messages.append({"role": "assistant", "content": "answer"})
            return LLMResponse(completion_text="answer")

        async def capture_response(event, response):
            """Observe the final answer before it is sent to the platform.

            Args:
                event: Current message event.
                response: Final structured model answer.
            """
            self.assertEqual(replies, ["[MiniAstrBot] before"])
            event.set_extra("captured_answer", response.completion_text)

        conversations = ConversationManager()
        manager = PluginManager(Context(conversations))
        manager.star_handlers.append(
            StarHandlerMetadata(mixed, [CommandFilter("mixed")], "mixed")
        )
        manager.star_handlers.append(
            StarHandlerMetadata(
                capture_response, [], "capture_response", EventType.OnLLMResponseEvent
            )
        )
        runner = AsyncMock()
        runner.run.side_effect = respond
        scheduler = PipelineScheduler(
            PipelineContext(
                AstrBotConfig(provider_name="mock"), manager, conversations, runner
            )
        )
        await scheduler.initialize()
        event = CapturingEvent(AstrBotMessage("/mixed", "learner", "local"))
        await scheduler.execute(event)
        self.assertEqual(
            replies,
            ["[MiniAstrBot] before", "[MiniAstrBot] answer", "[MiniAstrBot] after"],
        )
        self.assertEqual(progress, [replies[:1], replies[:2], "closed"])
        self.assertEqual(
            conversations.get_history(event.unified_msg_origin),
            [
                {"role": "user", "content": "prepared prompt"},
                {"role": "assistant", "content": "answer"},
            ],
        )
        self.assertIsNone(event.result)
        self.assertIsNone(event.get_extra("provider_request"))

    async def test_failed_agent_turn_does_not_commit_partial_protocol(self) -> None:
        """Keep the previous history intact even if an Agent mutates its copy."""
        replies = []

        class CapturingEvent(AstrMessageEvent):
            """Observe the error sent through the usual tail stages."""

            async def send(self, result) -> None:
                """Capture a reply.

                Args:
                    result: Decorated error message being delivered.
                """
                replies.append(result.text)

        async def fail(messages, max_steps):
            """Mutate only the working copy and fail.

            Args:
                messages: Conversation copy owned by the current request.
                max_steps: Model request budget.

            Raises:
                RuntimeError: Simulated Provider failure after a partial turn.
            """
            messages.append({"role": "assistant", "tool_calls": []})
            raise RuntimeError("Provider unavailable")

        conversations = ConversationManager()
        manager = PluginManager(Context(conversations))
        event = CapturingEvent(AstrBotMessage("new prompt", "learner", "local"))
        original = [
            {"role": "user", "content": "old"},
            {"role": "assistant", "content": "reply"},
        ]
        conversations.save_history(event.unified_msg_origin, original)
        runner = AsyncMock()
        runner.run.side_effect = fail
        scheduler = PipelineScheduler(
            PipelineContext(
                AstrBotConfig(provider_name="mock"), manager, conversations, runner
            )
        )
        await scheduler.initialize()
        await scheduler.execute(event)
        self.assertEqual(replies, ["[MiniAstrBot] Provider unavailable"])
        self.assertEqual(conversations.get_history(event.unified_msg_origin), original)


if __name__ == "__main__":
    unittest.main()
