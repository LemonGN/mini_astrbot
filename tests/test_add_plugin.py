"""通过插件发现和实际 Agent 验证加法校验流程。"""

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
from astrbot_mini.core.provider.entities import ToolCall
from astrbot_mini.core.provider.sources.mock_source import MockProvider
from astrbot_mini.core.star.star_handler import EventType, StarHandlerMetadata
from astrbot_mini.core.star.star_manager import PluginManager


class AdditionPluginTests(unittest.IsolatedAsyncioTestCase):
    """验证进度回复、工具执行、模型反馈和无效输入处理。"""

    async def asyncSetUp(self) -> None:
        """发现实际插件，并使用离线模型初始化流水线。"""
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
        """收集命令经过实际流水线后发出的回复。

        Args:
            text: 命令及其参数。

        Returns:
            已发送的回复，以及处理结束的事件。
        """
        replies = []

        class CapturingEvent(AstrMessageEvent):
            """在平台发送的位置收集已装饰的回复。"""

            async def send(self, result: MessageEventResult) -> None:
                """记录一条回复。

                Args:
                    result: 流水线准备并装饰好的回复。
                """
                replies.append(result.text)

        event = CapturingEvent(AstrBotMessage(text, "learner", "local"))
        await self.scheduler.execute(event)
        return replies, event

    async def test_tool_round_trip_and_reply_order(self) -> None:
        """先回复进度，再发送模型答案，最后校验计算结果。"""
        with patch.object(
            self.runner.provider,
            "text_chat",
            side_effect=[
                LLMResponse(
                    tool_calls=[ToolCall("calculate", {"expression": "12 + 30"})]
                ),
                LLMResponse(completion_text="42"),
            ],
        ):
            replies, event = await self.run_command("/add 12 30")
        self.assertEqual(
            replies,
            [
                "[MiniAstrBot] 现在让大模型使用工具计算 12 + 30",
                "[MiniAstrBot] 42",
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
            ["handle_empty_mention", "add"],
        )

    async def test_response_hook_ignores_other_commands(self) -> None:
        """验证其他命令的模型响应不会被误当作加法答案。"""
        replies, event = await self.run_command("/ask hello")
        self.assertEqual(
            replies, ["[MiniAstrBot] [模拟模型，无网络请求] 你说的是「hello」。"]
        )
        self.assertIsNone(event.get_extra("add.response"))

    async def test_response_hook_can_modify_answer_before_delivery(self) -> None:
        """验证响应钩子修改后的答案会被保存并发送。"""

        async def replace_answer(event, response):
            """替换模型的最终答案。

            Args:
                event: 当前消息事件。
                response: 可修改的模型最终响应。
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
        """记录钩子异常后，仍继续发送模型答案和校验结果。"""

        async def fail_hook(event, response):
            """模拟插件钩子执行失败。

            Args:
                event: 当前消息事件。
                response: 模型的最终响应。

            Raises:
                ValueError: 用于测试的插件异常。
            """
            raise ValueError("hook failed")

        self.manager.star_handlers.append(
            StarHandlerMetadata(
                fail_hook, [], "fail_hook", EventType.OnLLMResponseEvent
            )
        )
        # 【第三次调整】钩子异常日志统一由插件管理器输出，更新原有测试的日志来源。
        with (
            self.assertLogs(
                "astrbot_mini.core.star.star_manager", level="ERROR"
            ) as logs,
            patch.object(
                self.runner.provider,
                "text_chat",
                return_value=LLMResponse(completion_text="42"),
            ),
        ):
            replies, _ = await self.run_command("/add 12 30")
        self.assertIn("hook failed", logs.output[0])
        self.assertEqual(len(replies), 3)
        self.assertEqual(replies[-1], "[MiniAstrBot] 大模型计算正确")

    async def test_stopping_hook_closes_plugin_without_sending_answer(self) -> None:
        """在保存历史和发送前停止事件，且不再恢复命令业务逻辑。"""

        async def stop_hook(event, response):
            """停止当前事件继续传播。

            Args:
                event: 当前消息事件。
                response: 模型的最终响应。
            """
            event.stop_event()

        self.manager.star_handlers.append(
            StarHandlerMetadata(
                stop_hook, [], "stop_hook", EventType.OnLLMResponseEvent
            )
        )
        replies, event = await self.run_command("/add 12 30")
        self.assertEqual(replies, ["[MiniAstrBot] 现在让大模型使用工具计算 12 + 30"])
        self.assertTrue(event.is_stopped())
        self.assertFalse(event.get_extra("add.pending"))
        self.assertIsNone(event.get_extra("provider_request"))
        self.assertEqual(self.conversations.get_history(event.unified_msg_origin), [])

    async def test_signed_decimals_and_whitespace(self) -> None:
        """验证负数、小数精度、零值和空白字符的处理。"""
        for text, answer in (
            ("/add -3.5 2", "-1.5"),
            ("/add 0.1 .2", "0.3"),
            ("/add\t+0   -0", "0"),
            ("/add 1. 2", "3"),
        ):
            with (
                self.subTest(text=text),
                patch.object(
                    self.runner.provider,
                    "text_chat",
                    return_value=LLMResponse(completion_text=answer),
                ),
            ):
                replies, _ = await self.run_command(text)
                self.assertEqual(replies[-1], "[MiniAstrBot] 大模型计算正确")

    async def test_large_integer_arguments_preserve_precision(self) -> None:
        """验证参数不会先转换为浮点数而丢失超出浮点精确范围的整数精度。"""
        with patch.object(
            self.runner.provider,
            "text_chat",
            return_value=LLMResponse(completion_text="9007199254740994"),
        ) as chat:
            replies, event = await self.run_command("/add 9007199254740993 1")
        self.assertIn("9007199254740993 + 1", replies[0])
        history = self.conversations.get_history(event.unified_msg_origin)
        self.assertIn("9007199254740993 + 1", history[0]["content"])
        chat.assert_awaited_once()
        self.assertEqual(replies[-1], "[MiniAstrBot] 大模型计算正确")

    async def test_invalid_arguments_do_not_call_the_agent(self) -> None:
        """在请求模型前拒绝缺失、多余或非数值参数。"""
        with patch.object(self.runner, "_native_step") as run:
            for text, expected_error in (
                ("/add", "Missing argument: left. Usage: /add <left> <right>"),
                ("/add 1", "Missing argument: right. Usage: /add <left> <right>"),
                ("/add 1 2 3", "用法：/add n1 n2"),
                ("/add one 2", "用法：/add n1 n2"),
                ("/add NaN 2", "用法：/add n1 n2"),
                ("/add Infinity 2", "用法：/add n1 n2"),
                ("/add 1e3 2", "用法：/add n1 n2"),
            ):
                with self.subTest(text=text):
                    replies, event = await self.run_command(text)
                    self.assertEqual(len(replies), 1)
                    self.assertIn(expected_error, replies[0])
                    self.assertEqual(
                        self.conversations.get_history(event.unified_msg_origin), []
                    )
            run.assert_not_called()

    async def test_incorrect_model_answer_is_reported(self) -> None:
        """将模型最终答案与本地独立计算的和进行比较。"""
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
        """接受有效的数值回复，不要求答案必须包含等式。"""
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
        """将含糊文本和非有限数值判定为无法校验的答案。"""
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
        """即使旧答案恰好等于本次求和结果，仍应报告本次请求失败。"""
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
