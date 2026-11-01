"""Exercise addition validation through plugin discovery and the real Agent."""

import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astrbot_mini.api.event import AstrMessageEvent, MessageEventResult
from astrbot_mini.api.provider import LLMResponse
from astrbot_mini.api.star import Context
from astrbot_mini.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.conversation_mgr import ConversationManager
from astrbot_mini.core.pipeline.context import PipelineContext
from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
from astrbot_mini.core.provider.sources.mock_source import MockProvider
from astrbot_mini.core.star.star_handler import EventType, StarHandlerMetadata
from astrbot_mini.core.star.star_manager import PluginManager


class AdditionPluginTests(unittest.IsolatedAsyncioTestCase):
    """Verify progress, tool execution, model feedback, and invalid input."""

    async def asyncSetUp(self) -> None:
        """Discover real plugins and initialize a pipeline with an offline model."""
        self.conversations = ConversationManager()
        self.manager = PluginManager(Context(self.conversations))
        self.addAsyncCleanup(self.manager.terminate)
        await self.manager.reload()
        self.runner = ToolLoopAgentRunner(MockProvider())
        self.scheduler = PipelineScheduler(
            PipelineContext(
                AstrBotConfig(provider_name="mock"),
                self.manager,
                self.conversations,
                self.runner,
            )
        )
        await self.scheduler.initialize()

    async def run_command(self, text: str) -> tuple[list[str], AstrMessageEvent]:
        """Collect replies from a command traversing the real pipeline.

        Args:
            text: Command and its arguments.

        Returns:
            Delivered replies and the processed event.
        """
        replies = []

        class CapturingEvent(AstrMessageEvent):
            """Capture decorated replies at the platform boundary."""

            async def send(self, result: MessageEventResult) -> None:
                """Record one reply.

                Args:
                    result: Decorated reply prepared by the pipeline.
                """
                replies.append(result.text)

        event = CapturingEvent(AstrBotMessage(text, "learner", "local"))
        await self.scheduler.execute(event)
        return replies, event

    async def test_tool_round_trip_and_reply_order(self) -> None:
        """Send progress, deliver the model answer, then validate its value."""
        replies, event = await self.run_command("/add 12 30")
        self.assertEqual(
            replies,
            [
                "[MiniAstrBot] 现在让大模型使用工具计算 12 + 30",
                "[MiniAstrBot] [模拟模型] 工具返回：12 + 30 = 42",
                "[MiniAstrBot] 大模型计算正确",
            ],
        )
        history = self.conversations.get_history(event.unified_msg_origin)
        self.assertEqual(
            [item["role"] for item in history],
            ["user", "assistant", "tool", "assistant"],
        )
        self.assertEqual(history[1]["tool_calls"][0]["function"]["name"], "calculate")
        self.assertEqual(history[2]["content"], "12 + 30 = 42")
        self.assertIsNone(event.result)
        self.assertIsNone(event.get_extra("provider_request"))
        self.assertFalse(event.get_extra("add.pending"))
        self.assertIsNone(event.get_extra("add.response"))
        self.assertEqual(
            [handler.handler_name for handler in event.get_extra("activated_handlers")],
            ["add"],
        )

    async def test_response_hook_ignores_other_commands(self) -> None:
        """Avoid treating an unrelated model response as an addition answer."""
        replies, event = await self.run_command("/ask calc 1 + 2")
        self.assertEqual(replies, ["[MiniAstrBot] [模拟模型] 工具返回：1 + 2 = 3"])
        self.assertIsNone(event.get_extra("add.response"))

    async def test_response_hook_can_modify_answer_before_delivery(self) -> None:
        """Save and deliver the final answer after response hooks modify it."""
        async def replace_answer(event, response):
            """Replace the final answer.

            Args:
                event: Current message event.
                response: Mutable final model response.
            """
            response.completion_text = "modified answer"

        self.manager.star_handlers.append(
            StarHandlerMetadata(
                replace_answer, [], "replace_answer", EventType.OnLLMResponseEvent
            )
        )
        replies, event = await self.run_command("/ask hello")
        self.assertEqual(replies, ["[MiniAstrBot] modified answer"])
        history = self.conversations.get_history(event.unified_msg_origin)
        self.assertEqual(history[-1]["content"], "modified answer")

    async def test_response_hook_failure_does_not_abort_delivery(self) -> None:
        """Log a broken hook and still deliver the answer and validation."""
        async def fail_hook(event, response):
            """Simulate a plugin hook failure.

            Args:
                event: Current message event.
                response: Final model response.

            Raises:
                ValueError: Simulated plugin failure.
            """
            raise ValueError("hook failed")

        self.manager.star_handlers.append(
            StarHandlerMetadata(fail_hook, [], "fail_hook", EventType.OnLLMResponseEvent)
        )
        with self.assertLogs(
            "astrbot_mini.core.pipeline.process_stage.method.agent_request", level="ERROR"
        ) as logs:
            replies, _ = await self.run_command("/add 12 30")
        self.assertIn("hook failed", logs.output[0])
        self.assertEqual(len(replies), 3)
        self.assertEqual(replies[-1], "[MiniAstrBot] 大模型计算正确")

    async def test_stopping_hook_closes_plugin_without_sending_answer(self) -> None:
        """Stop before history and delivery without resuming command business logic."""
        async def stop_hook(event, response):
            """Stop the current event.

            Args:
                event: Current message event.
                response: Final model response.
            """
            event.stop_event()

        self.manager.star_handlers.append(
            StarHandlerMetadata(stop_hook, [], "stop_hook", EventType.OnLLMResponseEvent)
        )
        replies, event = await self.run_command("/add 12 30")
        self.assertEqual(
            replies, ["[MiniAstrBot] 现在让大模型使用工具计算 12 + 30"]
        )
        self.assertTrue(event.is_stopped())
        self.assertFalse(event.get_extra("add.pending"))
        self.assertIsNone(event.get_extra("provider_request"))
        self.assertEqual(self.conversations.get_history(event.unified_msg_origin), [])

    async def test_signed_decimals_and_whitespace(self) -> None:
        """Handle negative numbers, decimal precision, zeros, and whitespace."""
        for text in ("/add -3.5 2", "/add 0.1 .2", "/add\t+0   -0", "/add 1. 2"):
            with self.subTest(text=text):
                replies, _ = await self.run_command(text)
                self.assertEqual(replies[-1], "[MiniAstrBot] 大模型计算正确")

    async def test_invalid_arguments_do_not_call_the_agent(self) -> None:
        """Reject missing, extra, and nonnumeric arguments before any model call."""
        with patch.object(self.runner, "run", new_callable=AsyncMock) as run:
            for text in (
                "/add",
                "/add 1",
                "/add 1 2 3",
                "/add one 2",
                "/add NaN 2",
                "/add Infinity 2",
                "/add 1e3 2",
            ):
                with self.subTest(text=text):
                    replies, event = await self.run_command(text)
                    self.assertEqual(len(replies), 1)
                    self.assertIn("用法：/add n1 n2", replies[0])
                    self.assertEqual(
                        self.conversations.get_history(event.unified_msg_origin), []
                    )
            run.assert_not_awaited()

    async def test_incorrect_model_answer_is_reported(self) -> None:
        """Compare the model's final answer against an independent local sum."""
        with patch.object(
            self.runner.provider,
            "text_chat",
            new=AsyncMock(return_value=LLMResponse(completion_text="41")),
        ) as chat:
            replies, _ = await self.run_command("/add 12 30")
        self.assertEqual(replies[1], "[MiniAstrBot] 41")
        self.assertIn("大模型计算错误", replies[-1])
        self.assertIn("正确结果应为 42", replies[-1])
        self.assertEqual(chat.call_args.kwargs["tools"][0].name, "calculate")

    async def test_plain_and_scientific_model_answers(self) -> None:
        """Accept valid numeric replies without requiring a displayed equation."""
        for answer in ("42", "4.2e1", "42.000"):
            with self.subTest(answer=answer):
                with patch.object(
                    self.runner.provider,
                    "text_chat",
                    new=AsyncMock(return_value=LLMResponse(completion_text=answer)),
                ):
                    replies, _ = await self.run_command("/add 12 30")
                self.assertEqual(replies[-1], "[MiniAstrBot] 大模型计算正确")

    async def test_unparseable_answer_is_not_accepted(self) -> None:
        """Reject ambiguous text and nonfinite values as unverifiable answers."""
        for answer in ("42 or 43", "NaN", "Infinity", "42 apples"):
            with self.subTest(answer=answer):
                with patch.object(
                    self.runner.provider,
                    "text_chat",
                    new=AsyncMock(return_value=LLMResponse(completion_text=answer)),
                ):
                    replies, _ = await self.run_command("/add 12 30")
                self.assertIn("未提供可校验的结果数值", replies[-1])

    async def test_provider_failure_does_not_validate_old_history(self) -> None:
        """Report a failed request even if an earlier answer matches the sum."""
        original = [
            {"role": "user", "content": "old prompt"},
            {"role": "assistant", "content": "42"},
        ]
        self.conversations.save_history("terminal:FriendMessage:local", original)
        with patch.object(
            self.runner.provider,
            "text_chat",
            new=AsyncMock(side_effect=RuntimeError("Provider unavailable")),
        ):
            replies, event = await self.run_command("/add 12 30")
        self.assertEqual(replies[1], "[MiniAstrBot] Provider unavailable")
        self.assertIn("模型请求失败，无法校验", replies[-1])
        self.assertEqual(
            self.conversations.get_history(event.unified_msg_origin), original
        )


if __name__ == "__main__":
    unittest.main()
