"""Exercise injected tools and agent protocol boundaries without network access."""

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astrbot_mini.core.agent.message import Message
from astrbot_mini.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot_mini.core.agent.tool import FunctionTool
from astrbot_mini.core.provider.entities import LLMResponse, ToolCall
from astrbot_mini.core.provider.provider import Provider
from astrbot_mini.core.provider.sources.mock_source import MockProvider
from astrbot_mini.core.tools.calculate import CALCULATE_TOOL


class AgentToolTests(unittest.IsolatedAsyncioTestCase):
    """Verify the agent uses registered behavior and completes tool exchanges."""

    async def test_custom_tool_round_trip_uses_its_schema_and_handler(self) -> None:
        """Inject a new tool without changing the agent or any provider code."""
        handler = AsyncMock(return_value="HELLO")
        tool = FunctionTool(
            name="uppercase",
            description="Convert text to uppercase.",
            parameters={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
            handler=handler,
        )
        provider = AsyncMock(spec=Provider)
        provider.text_chat.side_effect = [
            LLMResponse(
                tool_calls=[ToolCall("uppercase", {"text": "hello"}, id="custom-1")],
                reasoning_content="private continuation data",
            ),
            LLMResponse(completion_text="Converted: HELLO"),
        ]
        messages = [Message(role="user", content="Convert hello.")]

        answer = await ToolLoopAgentRunner(provider, tools=[tool]).run(messages)

        self.assertEqual(answer.completion_text, "Converted: HELLO")
        handler.assert_awaited_once_with(text="hello")
        self.assertEqual(provider.text_chat.await_count, 2)
        self.assertEqual(provider.text_chat.await_args_list[0].kwargs["tools"], [tool])
        self.assertEqual(messages[1].reasoning_content, "private continuation data")
        self.assertEqual(
            json.loads(messages[1].tool_calls[0]["function"]["arguments"]),
            {"text": "hello"},
        )
        self.assertEqual(
            messages[2],
            Message(role="tool", tool_call_id="custom-1", content="HELLO"),
        )
        schema = tool.to_openai_tool()
        self.assertEqual(schema["function"]["name"], "uppercase")
        self.assertEqual(schema["function"]["parameters"], tool.parameters)
        self.assertNotIn("handler", schema["function"])
        json.dumps(schema)

    async def test_unknown_tool_receives_a_result_instead_of_running(self) -> None:
        """Reject names outside the registry while preserving the requested ID."""
        provider = AsyncMock(spec=Provider)
        provider.text_chat.side_effect = [
            LLMResponse(tool_calls=[ToolCall("unregistered", {}, id="unknown-1")]),
            LLMResponse(completion_text="The requested tool is unavailable."),
        ]
        messages = [Message(role="user", content="Use an unavailable tool.")]

        await ToolLoopAgentRunner(provider, tools=[]).run(messages)

        self.assertEqual(messages[2].tool_call_id, "unknown-1")
        self.assertIn("未知工具", messages[2].content)
        self.assertEqual(provider.text_chat.await_args_list[0].kwargs["tools"], [])

    async def test_tool_failure_returns_feedback_without_exception_body(self) -> None:
        """Allow the model to explain a failed host call on its next turn."""
        tool = FunctionTool(
            "broken", "Always fail.", {}, AsyncMock(side_effect=ValueError("secret"))
        )
        provider = AsyncMock(spec=Provider)
        provider.text_chat.side_effect = [
            LLMResponse(tool_calls=[ToolCall("broken", {}, id="failed-1")]),
            LLMResponse(completion_text="The tool failed."),
        ]
        messages = [Message(role="user", content="Run the broken tool.")]

        self.assertEqual(
            (
                await ToolLoopAgentRunner(provider, tools=[tool]).run(messages)
            ).completion_text,
            "The tool failed.",
        )

        self.assertIn("ValueError", messages[2].content)
        self.assertNotIn("secret", messages[2].content)
        self.assertEqual(messages[2].tool_call_id, "failed-1")

    async def test_bad_arguments_are_feedback_and_do_not_break_the_loop(self) -> None:
        """Handle model-generated keyword arguments that the handler rejects."""
        provider = AsyncMock(spec=Provider)
        provider.text_chat.side_effect = [
            LLMResponse(
                tool_calls=[ToolCall("calculate", {"wrong": "1 + 2"}, id="bad-1")]
            ),
            LLMResponse(completion_text="The arguments were invalid."),
        ]
        messages = [Message(role="user", content="Calculate.")]

        await ToolLoopAgentRunner(provider).run(messages)

        self.assertIn("TypeError", messages[2].content)
        self.assertEqual(provider.text_chat.await_count, 2)

    async def test_calculator_results_are_returned_to_the_provider(self) -> None:
        """Return calculator output or errors for structured tool requests."""
        for expression, expected in (
            ("-3.5 * 2", "-3.5 * 2 = -7.0"),
            ("1 / 0", "请检查是否除以零"),
            ("invalid()", "请输入两个数字的运算"),
        ):
            with self.subTest(expression=expression):
                provider = AsyncMock(spec=Provider)
                provider.text_chat.side_effect = [
                    LLMResponse(
                        tool_calls=[ToolCall("calculate", {"expression": expression})]
                    ),
                    LLMResponse(completion_text="Done"),
                ]
                messages = [Message(role="user", content="Use the calculator.")]

                await ToolLoopAgentRunner(provider).run(messages)

                self.assertEqual(provider.text_chat.await_count, 2)
                self.assertEqual(messages[2].role, "tool")
                self.assertIn(expected, messages[2].content)

    async def test_step_limit_finishes_every_call_and_closes_the_turn(self) -> None:
        """工具轮数耗尽后，保留所有工具结果并撤掉工具，再请求一次总结。"""
        provider = AsyncMock(spec=Provider)
        provider.text_chat.side_effect = [
            LLMResponse(
                tool_calls=[
                    ToolCall("calculate", {"expression": "1 + 2"}, id="one"),
                    ToolCall("calculate", {"expression": "3 * 4"}, id="two"),
                ]
            ),
            LLMResponse(completion_text="3 和 12"),
        ]
        messages = [Message(role="user", content="Calculate repeatedly.")]
        answer = await ToolLoopAgentRunner(provider).run(messages, max_steps=1)
        self.assertEqual(provider.text_chat.await_count, 2)
        self.assertEqual(provider.text_chat.await_args.kwargs["tools"], [])
        self.assertEqual(
            messages[-2].content, ToolLoopAgentRunner.MAX_STEPS_REACHED_PROMPT
        )
        self.assertEqual(answer.completion_text, "3 和 12")
        self.assertEqual(
            [item.role for item in messages],
            ["user", "assistant", "tool", "tool", "user", "assistant"],
        )
        self.assertEqual([item.tool_call_id for item in messages[2:4]], ["one", "two"])
        self.assertEqual(messages[-1].content, answer.completion_text)

    async def test_explicit_empty_registry_passes_no_tools_to_provider(self) -> None:
        """Distinguish an omitted tool list from deliberately disabling tools."""
        messages = [Message(role="user", content="hello")]
        provider = AsyncMock(spec=Provider)
        provider.text_chat.return_value = LLMResponse(completion_text="hello")
        await ToolLoopAgentRunner(provider, tools=[]).run(messages)
        self.assertEqual(provider.text_chat.await_args.kwargs["tools"], [])
        self.assertEqual([item.role for item in messages], ["user", "assistant"])
        self.assertIsNone(messages[-1].tool_calls)

    async def test_cancellation_propagates_out_of_a_running_tool(self) -> None:
        """Keep shutdown cancellation separate from ordinary tool failures."""
        tool = FunctionTool(
            "cancel",
            "Cancel the call.",
            {},
            AsyncMock(side_effect=asyncio.CancelledError),
        )
        provider = AsyncMock(spec=Provider)
        provider.text_chat.return_value = LLMResponse(
            tool_calls=[ToolCall("cancel", {}, id="cancel-1")]
        )
        with self.assertRaises(asyncio.CancelledError):
            await ToolLoopAgentRunner(provider, tools=[tool]).run(
                [Message(role="user", content="Cancel.")]
            )
        provider.text_chat.assert_awaited_once()

    async def test_invalid_step_limit_does_not_request_the_model(self) -> None:
        """Reject unusable request budgets before mutating conversation state."""
        provider = AsyncMock(spec=Provider)
        messages = [Message(role="user", content="Hello")]
        with self.assertRaisesRegex(ValueError, "at least one"):
            await ToolLoopAgentRunner(provider).run(messages, max_steps=0)
        provider.text_chat.assert_not_awaited()
        self.assertEqual(len(messages), 1)

    async def test_duplicate_names_do_not_silently_replace_tools(self) -> None:
        """Make ambiguous registrations a visible initialization error."""
        with self.assertRaisesRegex(ValueError, "Duplicate tool: calculate"):
            ToolLoopAgentRunner(MockProvider(), tools=[CALCULATE_TOOL, CALCULATE_TOOL])


if __name__ == "__main__":
    unittest.main()
