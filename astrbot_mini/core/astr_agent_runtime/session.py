"""内置 Agent 回合的准备、执行和收尾。"""

from __future__ import annotations

import logging
from abc import abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..agent.events import TurnPrepared, TurnResult, TurnStatus
from ..agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from ..agent.runtime import AgentSession, AgentTurn
from ..provider.entities import ProviderRequest
from .execution import execute_native_loop

if TYPE_CHECKING:
    from ..pipeline.context import PipelineContext

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class MainAgentBuildResult:
    """将本轮执行器与已经过请求钩子处理的请求一起交给会话。

    请求准备结束后直接使用这里的引用。插件即使修改事件的临时字段，
    回合发出的 TurnPrepared 仍然描述执行器实际使用的请求。
    """

    agent_runner: ToolLoopAgentRunner
    provider_request: ProviderRequest


class NativeAgentSession(AgentSession):
    """一个主会话可以执行多个回合，每个回合使用独立的执行器。"""

    def __init__(self, ctx: PipelineContext, umo: str) -> None:
        super().__init__(umo)
        self.ctx = ctx

    @abstractmethod
    async def _prepare_turn(self, turn: AgentTurn) -> MainAgentBuildResult | None:
        """由具体会话准备本轮请求和执行器。"""

    async def execute_turn(self, turn: AgentTurn) -> TurnResult:
        """在 T2 持有会话锁期间完成请求、工具循环和历史提交。

        Args:
            turn: 本轮的输入与事件日志。

        Returns:
            回合执行结果。请求被钩子拦截时跳过执行。
        """
        event = turn.input.event
        event.record_stage("NativeAgentSession.execute_turn")
        result = await self._prepare_turn(turn)
        if result is None:
            return TurnResult(reason="skipped")
        runner, request = result.agent_runner, result.provider_request
        turn.emit(TurnPrepared(request.prompt, runner.model, tuple(runner.tools)))
        status = None
        try:
            outcome = await execute_native_loop(
                runner, turn, self.ctx.config.max_agent_steps
            )
            status = outcome.status
            return outcome
        finally:
            await self._finish_turn(turn, result, status)

    async def _finish_turn(
        self, turn: AgentTurn, result: MainAgentBuildResult, status: TurnStatus | None
    ) -> None:
        """在发布回合结束事件前保存完整的会话历史。

        Args:
            turn: 正在收尾的回合。
            result: 本轮准备的请求和持有协议消息的执行器。
            status: 回合结束状态，执行中断时可能为空。
        """
        event = turn.input.event
        event.record_stage("NativeAgentSession._finish_turn")
        runner = result.agent_runner
        if (
            status != TurnStatus.COMPLETED
            or event.is_stopped()
            or not runner.final_llm_resp
        ):
            return
        messages = runner.run_context.messages
        # 临时系统提示只对本轮有效。工具调用和工具结果要成对保留。
        if messages and messages[0].role == "system":
            messages = messages[1:]
        self.ctx.conversation_manager.save_history(
            self.umo, [message.to_dict() for message in messages]
        )
        logger.info("[conversation] 已保存完整的会话历史，包含模型回复和工具消息。")
