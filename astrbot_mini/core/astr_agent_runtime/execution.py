"""将执行器的单步事件持续写入回合日志。"""

from contextlib import aclosing

from ..agent.events import PlainOutput, TurnResult, TurnStatus
from ..agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from ..agent.runtime import AgentTurn


async def execute_native_loop(
    runner: ToolLoopAgentRunner, turn: AgentTurn, max_steps: int
) -> TurnResult:
    """在回合任务中消费单步事件，并提取最终结果。

    Args:
        runner: 仅服务本回合的执行器。
        turn: 持有事件日志的回合对象。
        max_steps: 可使用工具的轮数上限。

    Returns:
        回合的最终正文和结束原因。

    Raises:
        RuntimeError: 执行器结束时缺少最终响应。
    """
    async with aclosing(runner.step_until_done(max_steps)) as responses:
        async for payload in responses:
            if turn.input.event.is_stopped():
                return TurnResult(TurnStatus.CANCELLED, reason="cancelled")
            turn.emit(payload)

    response = runner.final_llm_resp
    if response is None:
        raise RuntimeError("执行器结束时没有最终响应。")
    return TurnResult(
        content=(PlainOutput(response.completion_text),)
        if response.completion_text
        else (),
        reason=runner.run_context.run_end_reason or "completed",
    )
