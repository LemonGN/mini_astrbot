"""离线验证技能和子代理从主会话进入正常的 Agent 执行流程。"""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from astrbot_mini.core.agent.runtime import AgentInput
from astrbot_mini.core.agent.tool import current_event
from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.conversation_mgr import ConversationManager
from astrbot_mini.core.pipeline.context import PipelineContext
from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
from astrbot_mini.core.platform.astr_message_event import AstrMessageEvent
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
from astrbot_mini.core.provider.entities import LLMResponse, ToolCall
from astrbot_mini.core.provider.provider import Provider
from astrbot_mini.core.skills.skill_manager import SkillManager
from astrbot_mini.core.star.context import Context
from astrbot_mini.core.star.star_manager import PluginManager


class AgentCapabilityTests(unittest.IsolatedAsyncioTestCase):
    """用替身模型验证技能按需读取和子代理隔离。"""

    async def asyncSetUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.skills = SkillManager(self.data)
        self.provider = AsyncMock(spec=Provider)
        self.conversations = ConversationManager()
        self.plugin_manager = PluginManager(Context(self.conversations))

    def create_context(
        self, *, subagents: bool = False, timeout: int = 10
    ) -> PipelineContext:
        """构建可指定技能数据目录的真实流水线上下文。"""
        ctx = PipelineContext(
            AstrBotConfig(subagents={"enabled": subagents, "task_timeout": timeout}),
            self.plugin_manager,
            self.conversations,
            self.provider,
            skill_manager=self.skills,
        )
        self.addAsyncCleanup(ctx.agent_runtimes["astrbot"].subagents.close)
        return ctx

    def add_skill(self, relative: str) -> None:
        """创建含有 YAML 文件头及正文的测试技能。"""
        path = self.data / relative / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(
            "---\nname: briefing\ndescription: 整理文章\n---\n仅供按需读取的正文。",
            encoding="utf-8",
        )

    async def test_skill_catalog_loading_and_disable(self) -> None:
        """主会话只预载目录，模型调用工具后才得到正文。"""
        self.add_skill("skills/briefing")
        self.add_skill("plugins/demo/skills/briefing")
        self.add_skill("plugins/demo/skills/other")
        (self.data / "plugins/demo/main.py").touch()
        self.assertEqual(
            [(skill.name, skill.plugin_name) for skill in self.skills.list_skills()],
            [("briefing", None), ("other", "demo")],
        )
        self.skills.set_skill_active("other", False)

        async def chat(messages, *, tools):
            self.assertIn("整理文章", messages[0].content)
            self.assertNotIn('"other"', messages[0].content)
            if messages[-1].role == "tool":
                self.assertIn("仅供按需读取的正文", messages[-1].content)
                return LLMResponse(completion_text="整理完成")
            self.assertNotIn("仅供按需读取的正文", messages[0].content)
            return LLMResponse(
                tool_calls=[ToolCall("read_skill", {"name": "briefing"})]
            )

        self.provider.text_chat.side_effect = chat
        runtime = self.create_context().agent_runtimes["astrbot"]
        event = AstrMessageEvent(AstrBotMessage("使用 briefing", "user", "room"))
        session = await runtime.open_session(event.unified_msg_origin)
        turn = await session.run_turn(AgentInput(event))
        self.assertEqual((await turn.result()).text, "整理完成")
        self.skills.set_skill_active("briefing", False)
        self.provider.text_chat.side_effect = None
        self.provider.text_chat.return_value = LLMResponse(completion_text="已停用")
        next_event = AstrMessageEvent(AstrBotMessage("再次请求", "user", "room"))
        turn = await session.run_turn(AgentInput(next_event))
        await turn.result()
        last = self.provider.text_chat.await_args
        self.assertNotIn("read_skill", {tool.name for tool in last.kwargs["tools"]})
        self.assertNotEqual(last.args[0][0].role, "system")

    async def test_spawn_and_wait_through_pipeline(self) -> None:
        """主模型通过工具等待子回复，再由流水线发送主回复。"""
        replies = []

        class CaptureEvent(AstrMessageEvent):
            async def send(self, result) -> None:
                replies.append(result.text)

        async def chat(messages, *, tools):
            names = {tool.name for tool in tools}
            if "spawn_agent" not in names:
                self.assertEqual(current_event.get().platform_id, "subagent")
                self.assertEqual(
                    [message.content for message in messages[1:]], ["请独立改写这句。"]
                )
                self.assertNotIn("wait_agent", names)
                return LLMResponse(completion_text="子代理完成")
            if messages[-1].role == "user":
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            "spawn_agent",
                            {
                                "messages": [
                                    {"type": "plain", "text": "请独立改写这句。"}
                                ]
                            },
                            id="spawn",
                        )
                    ]
                )
            output = json.loads(messages[-1].content)
            if messages[-1].tool_call_id == "spawn":
                return LLMResponse(
                    tool_calls=[
                        ToolCall(
                            "wait_agent", {"agent_id": output["agent_id"]}, id="wait"
                        )
                    ]
                )
            return LLMResponse(completion_text=f"已收到：{output['text']}")

        self.provider.text_chat.side_effect = chat
        ctx = self.create_context(subagents=True)
        scheduler = PipelineScheduler(ctx)
        await scheduler.initialize()
        event = CaptureEvent(AstrBotMessage("这是主会话独有的信息", "user", "room"))
        await asyncio.wait_for(scheduler.execute(event), timeout=5)
        self.assertEqual(replies, ["[MiniAstrBot] 已收到：子代理完成"])
        self.assertEqual(self.provider.text_chat.await_count, 4)
        self.assertEqual(len(self.conversations.histories), 1)
        service = ctx.agent_runtimes["astrbot"].subagents
        tools = {tool.name: tool.handler for tool in service.build_tools(event, [], "")}
        agent_id = json.loads(await tools["list_agents"]())[0]["agent_id"]

        async def follow_up(messages, *, tools):
            self.assertEqual(
                [message.content for message in messages[1:]],
                ["请独立改写这句。", "子代理完成", "请补充。"],
            )
            return LLMResponse(completion_text="补充完成")

        self.provider.text_chat.side_effect = follow_up
        await tools["send_message"](
            agent_id=agent_id, messages=[{"type": "plain", "text": "请补充。"}]
        )
        result = json.loads(await tools["wait_agent"](agent_id=agent_id))
        self.assertEqual(result["text"], "补充完成")

    async def test_subagent_cancellation_and_session_isolation(self) -> None:
        """其他 UMO 无法读取子代理，回收时取消底层模型请求。"""
        entered = asyncio.Event()
        cancelled = asyncio.Event()

        async def chat(messages, *, tools):
            entered.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        self.provider.text_chat.side_effect = chat
        service = (
            self.create_context(subagents=True).agent_runtimes["astrbot"].subagents
        )
        event = AstrMessageEvent(AstrBotMessage("主任务", "user", "room"))
        other = AstrMessageEvent(AstrBotMessage("其他任务", "user", "other"))
        tools = {tool.name: tool.handler for tool in service.build_tools(event, [], "")}
        result = json.loads(
            await tools["spawn_agent"](messages=[{"type": "plain", "text": "等待"}])
        )
        await asyncio.wait_for(entered.wait(), timeout=3)
        other_tools = {
            tool.name: tool.handler for tool in service.build_tools(other, [], "")
        }
        with self.assertRaisesRegex(ValueError, "没有此子代理"):
            await other_tools["get_agent_result"](agent_id=result["agent_id"])
        await service.close(event.unified_msg_origin)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(json.loads(await tools["list_agents"]()), [])

    async def test_subagent_timeout_cancels_its_model_request(self) -> None:
        """超时后，主 Agent 能拿到失败原因，底层请求也会被回收。"""
        cancelled = asyncio.Event()

        async def chat(messages, *, tools):
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        self.provider.text_chat.side_effect = chat
        ctx = self.create_context(subagents=True, timeout=1)
        service = ctx.agent_runtimes["astrbot"].subagents
        event = AstrMessageEvent(AstrBotMessage("主任务", "user", "room"))
        tools = {tool.name: tool.handler for tool in service.build_tools(event, [], "")}
        result = json.loads(
            await tools["spawn_agent"](messages=[{"type": "plain", "text": "等待"}])
        )
        result = json.loads(
            await asyncio.wait_for(tools["wait_agent"](agent_id=result["agent_id"]), 3)
        )
        self.assertEqual(
            (result["status"], result["error"]), ("failed", "子代理任务超时。")
        )
        self.assertTrue(cancelled.is_set())
