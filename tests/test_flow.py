"""Check observable terminal behavior with a deterministic test provider."""

import subprocess
import sys
import unittest
from pathlib import Path

EXAMPLE_ROOT = Path(__file__).resolve().parents[1]


class MessageFlowTests(unittest.TestCase):
    """Exercise commands, memory, tools, and pipeline termination end to end."""

    def run_chat(self, messages: list[str]) -> str:
        """Run a short conversation in a fresh process.

        Args:
            messages: Lines supplied as terminal input.

        Returns:
            Captured UTF-8 output from the application.
        """
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-c",
                "import asyncio, logging, sys; "
                "from astrbot_mini.core.initial_loader import InitialLoader; "
                "logging.basicConfig(level=logging.INFO, format='[%(levelname)s] %(message)s', stream=sys.stdout); "
                "asyncio.run(InitialLoader().start(provider_name='mock'))",
            ],
            input="\n".join(messages) + "\n",
            text=True,
            encoding="utf-8",
            capture_output=True,
            cwd=EXAMPLE_ROOT,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[INFO]", result.stdout)
        self.assertIn("[shutdown] Event bus stopped.", result.stdout)
        return result.stdout

    def test_commands_do_not_call_the_agent(self) -> None:
        """已回复的命令跳过默认请求，未命中的输入仍按普通消息处理。"""
        output = self.run_chat(["/sid", "/quit"])
        self.assertIn("UMO: terminal:FriendMessage:local", output)
        self.assertNotIn("[agent]", output)
        unknown = self.run_chat(["/missing", "/quit"])
        self.assertIn("你说的是「/missing」", unknown)

    def test_history_is_available_until_reset(self) -> None:
        """Carry a previous user message forward and clear it on request."""
        output = self.run_chat(["first", "second", "/reset", "third", "/quit"])
        self.assertIn("你上一条说的是「first」", output)
        self.assertIn("[conversation] 已加载 2 条历史消息。", output)
        self.assertEqual(output.count("[conversation] 已加载 0 条历史消息。"), 2)
        after_reset = output.split("当前会话历史已清空。", 1)[1]
        self.assertNotIn("你上一条说的是", after_reset)

    def test_tool_like_prefixes_are_plain_text_in_mock_mode(self) -> None:
        """Echo the old prefix examples without requesting a tool."""
        messages = ["calc 12 + 30", "计算 -3.5 * 2", "tool greet_user Alice"]
        output = self.run_chat([*messages, "/quit"])
        for message in messages:
            self.assertIn(f"你说的是「{message}」", output)
        self.assertNotIn("[tool] 模型请求调用工具", output)

    def test_empty_input_stops_before_processing(self) -> None:
        """Prevent blank messages from reaching plugins, AI, or reply stages."""
        output = self.run_chat(["   ", "/quit"])
        self.assertIn("事件已停止，跳过剩余阶段。", output)
        self.assertNotIn("[pipeline] ProcessStage", output)
        self.assertNotIn("bot>", output)

    def test_plugin_request_uses_prompt_and_shared_conversation(self) -> None:
        """Send /ask through the Agent without storing the command prefix."""
        output = self.run_chat(["/ask hello", "second", "/quit"])
        self.assertIn("你说的是「hello」", output)
        self.assertIn("你上一条说的是「hello」", output)
        self.assertNotIn("你说的是「/ask hello」", output)

    def test_empty_plugin_request_shows_usage_without_model(self) -> None:
        """Treat missing prompt text as a plugin reply rather than a chat turn."""
        output = self.run_chat(["/ask", "/quit"])
        self.assertIn("用法：/ask 正文", output)
        self.assertNotIn("[agent]", output)


if __name__ == "__main__":
    unittest.main()
