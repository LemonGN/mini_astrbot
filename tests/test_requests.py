"""Exercise the plugin-to-Agent request boundary through the real pipeline."""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astrbot_mini.api.event import AstrMessageEvent
from astrbot_mini.api.provider import LLMResponse
from astrbot_mini.api.star import Context
from astrbot_mini.core.agent.tool import FunctionTool, current_event
from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.conversation_mgr import ConversationManager
from astrbot_mini.core.pipeline.context import PipelineContext
from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
from astrbot_mini.core.platform.sources.web.web_event import WebMessageEvent
from astrbot_mini.core.provider.entities import ToolCall
from astrbot_mini.core.provider.provider import Provider
from astrbot_mini.core.star.filter import CommandFilter
from astrbot_mini.core.star.star_handler import EventType, StarHandlerMetadata
from astrbot_mini.core.star.star_manager import PluginManager


class RequestPipelineTests(unittest.IsolatedAsyncioTestCase):
    """Keep request preparation, Agent invocation, and delivery distinct."""

    async def test_mixed_plugin_outputs_resume_after_agent_delivery(self) -> None:
        """Deliver intermediate and final Agent replies before resuming the plugin."""
        replies = []
        progress = []
        final_responses = []
        tool_entered = asyncio.Event()
        delivery_bindings = []
        delivery_tasks = []
        agent_tasks = []
        step_tasks = []
        pipeline_task = asyncio.current_task()

        class CapturingEvent(AstrMessageEvent):
            """Observe replies at the platform boundary."""

            async def send(self, result) -> None:
                """Capture a reply.

                Args:
                    result: Decorated message being delivered.
                """
                delivery_tasks.append(asyncio.current_task())
                delivery_bindings.append(current_event.get())
                replies.append(result.text)
                if result.text == "[MiniAstrBot] checking":
                    # 模拟耗时的平台发送。工具应当能在 send 返回之前启动。
                    await asyncio.wait_for(tool_entered.wait(), timeout=2)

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

        async def measure(event):
            """验证 T1 等待平台时，工具仍可在 T3 运行。

            Args:
                event: Event that triggered the tool.

            Returns:
                The result passed back to the model.
            """
            self.assertIs(current_event.get(), event)
            step_tasks.append(asyncio.current_task())
            self.assertEqual(
                replies, ["[MiniAstrBot] before", "[MiniAstrBot] checking"]
            )
            self.assertEqual(conversations.get_history(event.unified_msg_origin), [])
            tool_entered.set()
            return "measurement"

        async def capture_response(event, response):
            """Observe the final answer before it is sent to the platform.

            Args:
                event: Current message event.
                response: Final structured model answer.
            """
            self.assertIs(current_event.get(), event)
            step_tasks.append(asyncio.current_task())
            final_responses.append(response.completion_text)
            event.set_extra("captured_answer", response.completion_text)

        async def prepare_request(event, request):
            """Capture the task running the request hook.

            Args:
                event: Current message event.
                request: Model request to be prepared.
            """
            task = asyncio.current_task()
            self.assertIsNot(task, pipeline_task)
            self.assertEqual(task.get_name(), "NativeAgentSession.execute_turn")
            self.assertIs(current_event.get(), event)
            agent_tasks.append(task)
            # 请求准备完成后，会话要使用已构建的请求，不能再次依赖这个临时字段。
            event.extras.pop("provider_request", None)

        conversations = ConversationManager()
        manager = PluginManager(Context(conversations))
        manager.star_handlers.append(
            StarHandlerMetadata(mixed, [CommandFilter("mixed")], "mixed")
        )
        manager.star_handlers.append(
            StarHandlerMetadata(
                prepare_request, [], "prepare_request", EventType.OnLLMRequestEvent
            )
        )
        manager.star_handlers.append(
            StarHandlerMetadata(
                capture_response, [], "capture_response", EventType.OnLLMResponseEvent
            )
        )
        provider = AsyncMock(spec=Provider)
        provider.text_chat.side_effect = [
            LLMResponse(
                completion_text="checking",
                tool_calls=[ToolCall("measure", {}, id="measure-1")],
            ),
            LLMResponse(completion_text="answer"),
        ]
        tool = FunctionTool(
            "measure", "Measure a value.", {}, measure, takes_event=True
        )
        manager.llm_tools.append(tool)
        scheduler = PipelineScheduler(
            PipelineContext(
                AstrBotConfig(provider_name="mock"), manager, conversations, provider
            )
        )
        await scheduler.initialize()
        event = CapturingEvent(AstrBotMessage("/mixed", "learner", "local"))
        await scheduler.execute(event)
        self.assertEqual(
            replies,
            [
                "[MiniAstrBot] before",
                "[MiniAstrBot] checking",
                "[MiniAstrBot] answer",
                "[MiniAstrBot] after",
            ],
        )
        self.assertEqual(progress, [replies[:1], replies[:3], "closed"])
        self.assertEqual(final_responses, ["answer"])
        self.assertEqual(delivery_bindings, [event] * 4)
        self.assertEqual(delivery_tasks, [pipeline_task] * 4)
        self.assertEqual(len(agent_tasks), 1)
        self.assertTrue(agent_tasks[0].done())
        self.assertEqual(len({pipeline_task, agent_tasks[0], *step_tasks}), 4)
        self.assertEqual(
            [task.get_name() for task in step_tasks],
            ["ToolLoopAgentRunner._native_step"] * 2,
        )
        self.assertTrue(all(task.done() for task in step_tasks))
        self.assertIn("ToolLoopAgentRunner.step · 第 2 轮", event.stage_trace)
        self.assertEqual(provider.text_chat.await_count, 2)
        history = conversations.get_history(event.unified_msg_origin)
        self.assertEqual(
            [(message["role"], message["content"]) for message in history],
            [
                ("user", "prepared prompt"),
                ("assistant", "checking"),
                ("tool", "measurement"),
                ("assistant", "answer"),
            ],
        )
        self.assertEqual(history[1]["tool_calls"][0]["id"], history[2]["tool_call_id"])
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

        conversations = ConversationManager()
        manager = PluginManager(Context(conversations))
        event = CapturingEvent(AstrBotMessage("new prompt", "learner", "local"))
        original = [
            {"role": "user", "content": "old"},
            {"role": "assistant", "content": "reply"},
        ]
        conversations.save_history(event.unified_msg_origin, original)
        provider = AsyncMock(spec=Provider)
        provider.text_chat.side_effect = [
            LLMResponse(
                completion_text="checking",
                tool_calls=[ToolCall("unavailable_tool", {}, id="failed-1")],
            ),
            RuntimeError("Provider unavailable"),
        ]
        scheduler = PipelineScheduler(
            PipelineContext(
                AstrBotConfig(provider_name="mock"), manager, conversations, provider
            )
        )
        await scheduler.initialize()
        await scheduler.execute(event)
        self.assertEqual(
            replies, ["[MiniAstrBot] checking", "[MiniAstrBot] Provider unavailable"]
        )
        self.assertEqual(conversations.get_history(event.unified_msg_origin), original)
        self.assertIsNone(current_event.get())
        self.assertIsNone(event.result)
        self.assertIsNone(event.get_extra("provider_request"))

    async def test_stop_after_intermediate_reply_closes_agent_iteration(self) -> None:
        """Do not execute the pending tool after a delivery hook stops the event."""
        conversations = ConversationManager()
        manager = PluginManager(Context(conversations))

        async def stop(event):
            """Stop the event after its first delivered reply."""
            event.stop_event()

        manager.star_handlers.append(
            StarHandlerMetadata(stop, [], "stop", EventType.OnAfterMessageSentEvent)
        )
        provider = AsyncMock(spec=Provider)
        provider.text_chat.return_value = LLMResponse(
            completion_text="checking",
            tool_calls=[ToolCall("measure", {}, id="measure-1")],
        )
        handler = AsyncMock(return_value="measurement")
        manager.llm_tools.append(FunctionTool("measure", "Measure a value.", {}, handler))
        scheduler = PipelineScheduler(
            PipelineContext(
                AstrBotConfig(provider_name="mock"), manager, conversations, provider
            )
        )
        await scheduler.initialize()
        event = WebMessageEvent(AstrBotMessage("new prompt", "learner", "local"))

        await scheduler.execute(event)

        self.assertEqual(
            [update["text"] for update in event.updates], ["[MiniAstrBot] checking"]
        )
        provider.text_chat.assert_awaited_once()
        handler.assert_not_awaited()
        self.assertEqual(conversations.get_history(event.unified_msg_origin), [])
        self.assertIsNone(event.result)
        self.assertIsNone(event.get_extra("provider_request"))
        self.assertIsNone(current_event.get())

    async def test_cancel_pipeline_joins_native_turn_during_provider_call(self) -> None:
        """Cancel in-flight model work before the enclosing event can finish."""
        conversations = ConversationManager()
        manager = PluginManager(Context(conversations))
        started = asyncio.Event()
        cleaned = asyncio.Event()
        agent_tasks = []

        async def text_chat(messages, *, tools):
            """Block until the native turn is cancelled.

            Args:
                messages: Messages built by the native session.
                tools: Tool definitions to expose to the model.
            """
            agent_tasks.append(asyncio.current_task())
            try:
                started.set()
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        provider = AsyncMock(spec=Provider)
        provider.text_chat.side_effect = text_chat
        scheduler = PipelineScheduler(
            PipelineContext(
                AstrBotConfig(provider_name="mock"), manager, conversations, provider
            )
        )
        await scheduler.initialize()
        event = WebMessageEvent(AstrBotMessage("wait", "learner", "local"))
        pipeline_task = asyncio.create_task(scheduler.execute(event))
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
        finally:
            pipeline_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pipeline_task

        self.assertTrue(cleaned.is_set())
        self.assertIsNot(agent_tasks[0], pipeline_task)
        self.assertTrue(agent_tasks[0].cancelled())
        self.assertEqual(conversations.get_history(event.unified_msg_origin), [])
        self.assertEqual(event.updates, [])
        self.assertIsNone(event.get_extra("provider_request"))


if __name__ == "__main__":
    unittest.main()
