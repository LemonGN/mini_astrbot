"""内置 Agent 的运行事件。单步任务发布事件内容，回合再为它补充来源和时间。"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, TypeAlias
from uuid import uuid4


class TurnStatus(str, Enum):
    """模型请求、工具调用和整个回合共用的结束状态。"""

    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class RuntimeErrorInfo:
    """向调用方提供错误类别和可展示的说明。"""

    code: str
    message: str


@dataclass(frozen=True)
class PlainOutput:
    """Mini 支持的纯文本输出。"""

    text: str


@dataclass(frozen=True)
class TurnResult:
    """回合收尾后的最终结果，包含最终正文或失败原因。"""

    status: TurnStatus = TurnStatus.COMPLETED
    content: tuple[PlainOutput, ...] = ()
    error: RuntimeErrorInfo | None = None
    reason: str = "completed"

    @property
    def text(self) -> str:
        """按顺序拼接最终回复中的文本段。"""
        return "".join(part.text for part in self.content)


@dataclass(frozen=True)
class TurnStarted:
    """回合已取得会话锁，开始执行。"""

    type = "turn.started"


@dataclass(frozen=True)
class TurnPrepared:
    """请求钩子运行完毕，已确定本轮使用的模型和可用工具。"""

    type = "turn.prepared"
    user_prompt: str
    model: str
    tool_names: tuple[str, ...]


@dataclass(frozen=True)
class RequestStarted:
    """即将请求一次模型。request_id 用于关联本次请求的结束事件。"""

    type = "request.started"
    request_id: str
    model: str
    streaming: bool = False


@dataclass(frozen=True)
class RequestFinished:
    """模型请求结束，记录状态和耗时。完整模型响应由执行器另行处理。"""

    type = "request.finished"
    request_id: str
    status: TurnStatus
    duration_ms: float
    error: RuntimeErrorInfo | None = None


@dataclass(frozen=True)
class ToolStarted:
    """工具开始执行。call_id 来自模型，execution_id 标识这一次实际执行。"""

    type = "tool.started"
    execution_id: str
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolFinished:
    """工具执行结束，按 execution_id 与开始事件配对。"""

    type = "tool.finished"
    execution_id: str
    call_id: str
    status: TurnStatus
    content: tuple[PlainOutput, ...]
    error: RuntimeErrorInfo | None = None


@dataclass(frozen=True)
class ToolRejected:
    """工具请求在执行前被拒绝，例如模型指定的工具未注册。"""

    type = "tool.rejected"
    call_id: str
    name: str
    arguments: dict[str, Any]
    error: RuntimeErrorInfo
    content: tuple[PlainOutput, ...]


@dataclass(frozen=True)
class TextDelta:
    """流式回复中新增的文本。当前 Mini 的模型接口按完整消息返回。"""

    type = "text.delta"
    message_id: str
    part_index: int
    text: str


@dataclass(frozen=True)
class MessageCompleted:
    """一条模型消息已完整生成。后面仍可能执行工具并再次请求模型。"""

    type = "message.completed"
    content: tuple[PlainOutput, ...]
    message_id: str = field(default_factory=lambda: uuid4().hex)


@dataclass(frozen=True)
class OutputReady:
    """回合准备好了可交付的最终内容，平台是否发送成功由消息任务负责。"""

    type = "output.ready"
    target_umo: str
    source: str
    content: tuple[PlainOutput, ...]


@dataclass(frozen=True)
class TurnFinished:
    """回合的最后一个事件。此时可以取得成功、失败或取消的最终结果。"""

    type = "turn.finished"
    result: TurnResult


# 联合类型中的 | 表示“或”。step() 每次 yield 的值属于下列类型之一。
# 这些事件由单步任务交给回合任务，模型返回的 LLMResponse 则留在执行器内部。
RunnerEventPayload: TypeAlias = (
    RequestStarted
    | RequestFinished
    | ToolStarted
    | ToolFinished
    | ToolRejected
    | TextDelta
    | MessageCompleted
)

# 回合除了转发单步事件，还会发布开始、准备完成、输出就绪和结束事件。
RuntimeEventPayload: TypeAlias = (
    RunnerEventPayload | TurnStarted | TurnPrepared | OutputReady | TurnFinished
)


@dataclass(frozen=True)
class RuntimeEvent:
    """回合事件日志中的一条记录。多个读取者看到同一事件的独立副本。"""

    event_id: str
    turn_id: str
    created_at: datetime
    payload: RuntimeEventPayload

    @property
    def type(self) -> str:
        """返回事件类型，例如 tool.started。"""
        return self.payload.type
