"""贯穿流水线的单条事件：引用输入消息，并保存处理状态、结果和完成通知。

【第二阶段新增】extras、set_extra()、get_extra() 用于跨阶段传递处理器列表与模型请求，
替代原来的单个 activated_handler 字段；clear_result()、is_stopped() 提供统一访问接口。
原有的 message_obj、result、stopped、completed 仍各司其职，不要把停止传播等同于完成处理。
"""

import asyncio
from dataclasses import dataclass, field
from pprint import pformat
from typing import Any

from ..message.message_event_result import MessageEventResult
from ..provider.entities import ProviderRequest
from .astrbot_message import AstrBotMessage


@dataclass
class AstrMessageEvent:
    """封装输入引用与单条消息的可变处理状态。

    Attributes:
        message_obj: 平台标准化后的消息数据，保存文本、发送者和会话信息。
        platform_id: 适配器标识，参与构建跨平台会话键。
        result: 当前待装饰、发送的回复，清理后为 None。
        stopped: 是否停止后续传播，不表示整个事件任务已经结束。
        error: 消息失败原因，等待完成的终端会检查此字段。
        completed: 每条消息独立的异步完成通知，由总线任务回调置位。
        extras: 【第二阶段新增】阶段之间交接处理器列表、模型请求的数据字典。
    """

    # 持有输入消息对象的引用，不是继承 AstrBotMessage；后续阶段共享的正是这个对象。
    message_obj: AstrBotMessage
    platform_id: str = "terminal"
    result: MessageEventResult | None = None
    stopped: bool = False
    error: str | None = None
    # default_factory 在每次实例化时调用，确保各事件不共享同一个 Event 或字典。
    completed: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    # 【第二阶段新增】每条事件创建独立字典，activated_handlers 与 provider_request 不会串到其他消息。
    extras: dict[str, Any] = field(default_factory=dict, repr=False)

    def __repr__(self) -> str:
        """Describe the input message and current processing state.

        Returns:
            An indented multiline representation of the message and state.
        """
        values = {
            "message_obj": self.message_obj,
            "platform_id": self.platform_id,
            "result": self.result,
            "stopped": self.stopped,
            "error": self.error,
            "completed": self.completed.is_set(),
            "extras": self.extras,
        }
        lines = [f"{type(self).__name__}("]
        for name, value in values.items():
            formatted = pformat(value, width=80, sort_dicts=False)
            formatted = formatted.replace("\n", "\n    ")
            lines.append(f"    {name}={formatted},")
        lines.append(")")
        return "\n".join(lines)

    @property
    def message_str(self) -> str:
        """读取底层输入文本，唤醒阶段会先去除首尾空白。

        Returns:
            message_obj 当前保存的文本，不是单独维护的另一份副本。
        """
        # @property 让插件像读取成员一样读取文本；它不另存一份字符串，实际数据仍在 message_obj。
        return self.message_obj.message_str

    @property
    def unified_msg_origin(self) -> str:
        """组合平台、消息类型与会话标识，供历史隔离和任务互斥共同使用。

        Returns:
            例如 terminal:FriendMessage:local 的统一来源键。
        """
        # UMO 同时作为会话历史键和总线锁的键，必须把平台与会话一并考虑；Mini 固定模拟私聊类型。
        return f"{self.platform_id}:FriendMessage:{self.message_obj.session_id}"

    def get_sender_name(self) -> str:
        """获取终端示例的显示名称。

        Returns:
            发送者 ID；终端没有单独的用户资料和昵称查询。
        """
        return self.message_obj.sender_id

    def get_messages(self) -> list[str]:
        """以简化消息链形式读取输入。

        Returns:
            只包含当前文本的列表，Mini 未实现图片、语音等组件。
        """
        return [self.message_str]

    def plain_result(self, text: str) -> MessageEventResult:
        """创建纯文本结果，不设置 event.result，也不立即发送。

        Args:
            text: 准备回复的文本。

        Returns:
            新的 MessageEventResult 对象。
        """
        return MessageEventResult(text)

    def request_llm(self, prompt: str) -> ProviderRequest:
        """Create a model request for the plugin to yield to the pipeline.

        Args:
            prompt: User text submitted to the Agent.

        Returns:
            Request data; this method does not execute the model.
        """
        return ProviderRequest(prompt=prompt)

    def set_result(self, result: MessageEventResult) -> None:
        """保存当前结果，等待装饰和发送阶段处理。

        Args:
            result: 插件或 Agent 生成的待发送回复。
        """
        # 只保存待发送数据；真正发送要等 RespondStage 调用平台实现的 send。
        self.result = result

    def clear_result(self) -> None:
        """【第二阶段新增接口】清理已消费的结果，避免下一次 yield 重复装饰或发送。"""
        self.result = None

    def set_extra(self, key: str, value: Any) -> None:
        """【第二阶段新增接口】保存单条事件的跨阶段交接数据。

        Args:
            key: 约定的名称，例如 activated_handlers 或 provider_request。
            value: 本事件要交给后续阶段的数据引用。
        """
        # 保存引用而不是深拷贝。适合在同一个 event 内交接，不应把它当跨事件共享的服务容器。
        self.extras[key] = value

    def get_extra(self, key: str, default: Any = None) -> Any:
        """【第二阶段新增接口】读取先前阶段写入的数据。

        Args:
            key: 约定的数据名称。
            default: 尚未写入时返回的默认值。

        Returns:
            已保存的数据或 default。
        """
        return self.extras.get(key, default)

    def stop_event(self) -> None:
        """只设置停止传播标志，不发送回复，也不设置 completed。"""
        self.stopped = True

    def is_stopped(self) -> bool:
        """【第二阶段新增接口】读取传播状态，语义上区别于完成通知。

        Returns:
            是否应停止执行当前事件的后续阶段。
        """
        return self.stopped

    async def send(self, result: MessageEventResult) -> None:
        """定义平台发送接口，由终端等具体事件子类实现。

        Args:
            result: 已准备并装饰好的待发送结果。

        Raises:
            NotImplementedError: 具体平台未提供发送实现。
        """
        raise NotImplementedError
