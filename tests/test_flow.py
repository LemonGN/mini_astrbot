"""Check observable behavior through the same CLI used by learners."""

import subprocess
import sys
import unittest
from pathlib import Path

ENTRY_POINT = Path(__file__).resolve().parents[1] / "main.py"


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
                str(ENTRY_POINT),
                "--provider",
                "mock",
                "--platform",
                "terminal",
            ],
            input="\n".join(messages) + "\n",
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[INFO]", result.stdout)
        self.assertIn("[shutdown] Event bus stopped.", result.stdout)
        return result.stdout

    def test_commands_do_not_call_the_agent(self) -> None:
        """Reply through plugins and handle unknown commands without AI."""
        output = self.run_chat(["/sid", "/missing", "/quit"])
        self.assertIn("UMO: terminal:FriendMessage:local", output)
        self.assertIn("未知命令", output)
        self.assertNotIn("[agent]", output)

    def test_history_is_available_until_reset(self) -> None:
        """Carry a previous user message forward and clear it on request."""
        output = self.run_chat(["first", "second", "/reset", "third", "/quit"])
        self.assertIn("你上一条说的是「first」", output)
        self.assertIn("[conversation] Loaded 2 history messages.", output)
        self.assertEqual(output.count("[conversation] Loaded 0 history messages."), 2)
        after_reset = output.split("当前会话历史已清空。", 1)[1]
        self.assertNotIn("你上一条说的是", after_reset)

    def test_tool_results_return_to_the_model(self) -> None:
        """Complete a tool round trip and reject invalid calculations."""
        output = self.run_chat(
            ["calc -3.5 * 2", "calc 1 / 0", "calc invalid()", "/quit"]
        )
        self.assertIn("[tool] Result: -3.5 * 2 = -7.0", output)
        self.assertIn("工具返回：-3.5 * 2 = -7.0", output)
        self.assertEqual(output.count("[agent] Step 2/4"), 3)
        self.assertIn("请检查是否除以零", output)
        self.assertIn("请输入两个数字的运算", output)

    def test_empty_input_stops_before_processing(self) -> None:
        """Prevent blank messages from reaching plugins, AI, or reply stages."""
        output = self.run_chat(["   ", "/quit"])
        self.assertIn("Event stopped; skipping remaining stages.", output)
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
