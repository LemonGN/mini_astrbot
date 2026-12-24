"""启动后台子代理，并按主会话归属管理结果和取消。"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import uuid4

from ..agent.events import RuntimeErrorInfo, TurnResult, TurnStatus
from ..agent.runtime import AgentInput
from ..agent.tool import FunctionTool
from ..platform.astr_message_event import AstrMessageEvent
from ..platform.astrbot_message import AstrBotMessage
from .delegated_session import DelegatedAgentSession

if TYPE_CHECKING:
    from ..pipeline.context import PipelineContext

logger = logging.getLogger(__name__)

_MESSAGES_SCHEMA = {
    "type": "array",
    "minItems": 1,
    "items": {
        "type": "object",
        "properties": {
            "type": {"type": "string", "enum": ["plain"]},
            "text": {"type": "string"},
        },
        "required": ["type", "text"],
        "additionalProperties": False,
    },
}
SUBAGENT_TOOL_NAMES = {
    "spawn_agent",
    "list_agents",
    "wait_agent",
    "get_agent_result",
    "send_message",
    "cancel_agent",
}


@dataclass
class DelegatedAgent:
    """保留子代理的独立会话以及它最近一次后台任务。"""

    name: str
    session: DelegatedAgentSession
    task: asyncio.Task[TurnResult]

    def describe(
        self, agent_id: str, *, include_result: bool = False
    ) -> dict[str, str]:
        """生成工具可返回给主 Agent 的状态或正文。"""
        data = {"agent_id": agent_id, "name": self.name, "status": "pending"}
        if self.task.cancelled():
            data["status"] = TurnStatus.CANCELLED.value
        elif self.task.done():
            result = self.task.result()
            data["status"] = result.status.value
            if include_result:
                data["text"] = result.text
                if result.error:
                    data["error"] = result.error.message
        return data


def _task_text(messages: list[dict]) -> str:
    """从显式委派输入提取文本，校验模型传入的参数。"""
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages 必须包含至少一个文本任务。")
    parts = []
    for part in messages:
        if (
            not isinstance(part, dict)
            or part.keys() != {"type", "text"}
            or part["type"] != "plain"
            or not isinstance(part["text"], str)
            or not part["text"].strip()
        ):
            raise ValueError("每个任务消息都需要 type=plain 和非空的 text。")
        parts.append(part["text"])
    return "\n".join(parts)


class SubAgentService:
    """按主会话隔离子代理，并限制同时执行的后台任务。"""

    def __init__(self, ctx: PipelineContext) -> None:
        self.ctx = ctx
        self._slots = asyncio.Semaphore(ctx.config.subagents["max_concurrent_agents"])
        self._agents: dict[str, dict[str, DelegatedAgent]] = {}
        self._closed = False

    async def _run(
        self, session: DelegatedAgentSession, agent_id: str, prompt: str
    ) -> TurnResult:
        """在独立事件上执行子回合，超时时回收它的回合与单步任务。"""

        async def work() -> TurnResult:
            async with self._slots:
                # 合成的事件只供子回合使用，不进入主消息流水线。
                event = AstrMessageEvent(
                    AstrBotMessage(prompt, sender_id="agent", session_id=agent_id),
                    platform_id="subagent",
                )
                registry = self.ctx.plugin_manager.context.active_event_registry
                # 后台任务从主 Agent 派生，需要把当前事件改绑到子代理自己的事件。
                with registry.event_context(event):
                    turn = await session.run_turn(AgentInput(event))
                    try:
                        return await turn.result()
                    finally:
                        if not turn.done:
                            await turn.cancel()

        try:
            return await asyncio.wait_for(
                work(), self.ctx.config.subagents["task_timeout"]
            )
        except asyncio.TimeoutError:
            return TurnResult(
                TurnStatus.FAILED,
                error=RuntimeErrorInfo("timeout", "子代理任务超时。"),
                reason="timeout",
            )
        except Exception:
            logger.exception("子代理 %s 的后台任务执行失败。", agent_id)
            return TurnResult(
                TurnStatus.FAILED,
                error=RuntimeErrorInfo("execution_failed", "子代理任务执行失败。"),
            )

    def build_tools(
        self,
        event: AstrMessageEvent,
        parent_tools: list[FunctionTool],
        skills_prompt: str,
    ) -> list[FunctionTool]:
        """为一次主回合注册仅能访问本会话子代理的模型工具。"""
        umo = event.unified_msg_origin
        # 子代理可继承无平台事件依赖的工具，其余工具由主会话自己调用。
        delegated_tools = [tool for tool in parent_tools if not tool.takes_event]

        def get_agent(agent_id: str) -> DelegatedAgent:
            agent = self._agents.get(umo, {}).get(agent_id)
            if agent is None:
                raise ValueError("当前会话没有此子代理。")
            return agent

        async def spawn_agent(messages: list[dict], name: str = "子代理") -> str:
            if self._closed or event.is_stopped():
                raise ValueError("当前会话已经停止。")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("子代理名称必须是非空字符串。")
            prompt = _task_text(messages)
            agent_id = uuid4().hex
            session = DelegatedAgentSession(
                self.ctx,
                f"subagent:FriendMessage:{agent_id}",
                delegated_tools,
                skills_prompt,
            )
            task = asyncio.create_task(
                self._run(session, agent_id, prompt), name=f"subagent:{agent_id}"
            )
            agent = self._agents.setdefault(umo, {})[agent_id] = DelegatedAgent(
                name, session, task
            )
            return json.dumps(agent.describe(agent_id), ensure_ascii=False)

        async def list_agents() -> str:
            return json.dumps(
                [
                    agent.describe(agent_id)
                    for agent_id, agent in self._agents.get(umo, {}).items()
                ],
                ensure_ascii=False,
            )

        async def get_agent_result(agent_id: str) -> str:
            return json.dumps(
                get_agent(agent_id).describe(agent_id, include_result=True),
                ensure_ascii=False,
            )

        async def wait_agent(agent_id: str) -> str:
            agent = get_agent(agent_id)
            # 主回合取消等待时，子代理仍可独立完成，直到被显式取消或重置。
            await asyncio.wait({agent.task})
            return await get_agent_result(agent_id)

        async def send_message(agent_id: str, messages: list[dict]) -> str:
            if self._closed or event.is_stopped():
                raise ValueError("当前会话已经停止。")
            agent = get_agent(agent_id)
            if not agent.task.done():
                raise ValueError("请等待子代理完成当前任务，再发送追问。")
            prompt = _task_text(messages)
            # 追问保留子会话历史，技能与可委派工具则按当前主回合的配置更新。
            agent.session.tools = delegated_tools
            agent.session.skills_prompt = skills_prompt
            agent.task = asyncio.create_task(
                self._run(agent.session, agent_id, prompt), name=f"subagent:{agent_id}"
            )
            return json.dumps(agent.describe(agent_id), ensure_ascii=False)

        async def cancel_agent(agent_id: str) -> str:
            agent = get_agent(agent_id)
            agent.task.cancel()
            await asyncio.gather(agent.task, return_exceptions=True)
            return await get_agent_result(agent_id)

        agent_id = {"type": "string"}
        definitions = (
            (
                spawn_agent,
                "把明确的文本任务交给独立的后台子代理，并返回 agent_id。",
                {"messages": _MESSAGES_SCHEMA, "name": {"type": "string"}},
                ["messages"],
            ),
            (list_agents, "列出当前会话的子代理和状态。", {}, []),
            (
                get_agent_result,
                "查询子代理状态，完成时返回结果。",
                {"agent_id": agent_id},
                ["agent_id"],
            ),
            (
                wait_agent,
                "等待子代理完成并获取结果。需要用结果回答用户时调用。",
                {"agent_id": agent_id},
                ["agent_id"],
            ),
            (
                send_message,
                "任务结束后，给同一个子代理发送追问，沿用它的历史。",
                {"agent_id": agent_id, "messages": _MESSAGES_SCHEMA},
                ["agent_id", "messages"],
            ),
            (
                cancel_agent,
                "取消当前会话中的子代理任务。",
                {"agent_id": agent_id},
                ["agent_id"],
            ),
        )
        return [
            FunctionTool(
                handler.__name__,
                description,
                {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
                handler,
            )
            for handler, description, properties, required in definitions
        ]

    async def close(self, umo: str | None = None) -> None:
        """回收一个主会话的所有子任务，应用退出时回收全部。"""
        if umo is None:
            self._closed = True
            groups = list(self._agents.values())
            self._agents.clear()
        else:
            groups = [self._agents.pop(umo, {})]
        jobs = [agent.task for group in groups for agent in group.values()]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
