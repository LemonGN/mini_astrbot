"""保存一次工具循环的上下文。"""

from dataclasses import dataclass, field

from .message import Message
from .runtime import AgentInput


@dataclass
class ContextWrapper:
    """每个执行器各自维护输入、协议消息和循环结束原因。"""

    context: AgentInput | None = None
    messages: list[Message] = field(default_factory=list)
    run_end_reason: str | None = None
