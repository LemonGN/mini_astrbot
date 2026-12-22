"""把回合中可见的输出转换成平台消息链。"""

from collections.abc import AsyncGenerator
from contextlib import aclosing

from .agent.events import MessageCompleted, TurnFinished, TurnPrepared, TurnStatus
from .agent.runtime import AgentTurn
from .message.message_event_result import MessageChain


async def present_turn(turn: AgentTurn) -> AsyncGenerator[MessageChain, None]:
    """在 T1 读取事件日志，按消息 ID 去重和展示完整正文。

    Args:
        turn: 正在执行或已经完成的回合。

    Yields:
        供流水线装饰和发送的中间回复、最终回复或错误提示。
    """
    completed: set[str] = set()
    async with aclosing(turn.events()) as events:
        async for output in events:
            payload = output.payload
            if isinstance(payload, TurnPrepared):
                turn.input.event.set_extra("_agent_chat_model", payload.model)
            elif isinstance(payload, MessageCompleted):
                if payload.message_id in completed:
                    continue
                completed.add(payload.message_id)
                text = "".join(part.text for part in payload.content)
                if text.strip():
                    yield MessageChain().message(text)
            elif isinstance(payload, TurnFinished):
                result = payload.result
                if result.status == TurnStatus.FAILED and result.error:
                    yield MessageChain().message(result.error.message)
                elif not completed and result.text:
                    yield MessageChain().message(result.text)
                return
