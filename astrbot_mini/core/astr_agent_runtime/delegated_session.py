"""子代理通过独立会话复用内置 Agent 的回合调度与工具循环。"""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING

from ..agent.events import TurnStatus
from ..agent.message import Message
from ..agent.run_context import ContextWrapper
from ..agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from ..provider.entities import ProviderRequest
from .session import MainAgentBuildResult, NativeAgentSession

if TYPE_CHECKING:
    from ..agent.runtime import AgentTurn
    from ..agent.tool import FunctionTool
    from ..pipeline.context import PipelineContext


class DelegatedAgentSession(NativeAgentSession):
    """处理主 Agent 给出的显式输入，并保留自己的历史以支持追问。"""

    def __init__(
        self,
        ctx: PipelineContext,
        umo: str,
        tools: list[FunctionTool],
        skills_prompt: str,
    ) -> None:
        super().__init__(ctx, umo)
        self.tools = tools
        self.skills_prompt = skills_prompt
        self.history: list[Message] = []

    async def _prepare_turn(self, turn: AgentTurn) -> MainAgentBuildResult:
        """使用委派任务和子代理自己的历史组装模型输入。"""
        request = ProviderRequest(
            prompt=turn.input.event.message_str,
            system_prompt="完成主 Agent 委派的任务，把结论和限制写在最终回复中。",
        )
        if self.skills_prompt:
            request.system_prompt += "\n\n" + self.skills_prompt
        messages = [
            Message(role="system", content=request.system_prompt),
            *deepcopy(self.history),
            Message(role="user", content=request.prompt),
        ]
        runner = ToolLoopAgentRunner(
            self.ctx.provider,
            plugin_tools=self.tools,
            run_context=ContextWrapper(turn.input, messages),
        )
        return MainAgentBuildResult(runner, request)

    async def _finish_turn(
        self, turn: AgentTurn, result: MainAgentBuildResult, status: TurnStatus | None
    ) -> None:
        """保存子代理自己的成功回合，方便后续追问。"""
        runner = result.agent_runner
        if status == TurnStatus.COMPLETED and runner.final_llm_resp:
            self.history = runner.run_context.messages[1:]
