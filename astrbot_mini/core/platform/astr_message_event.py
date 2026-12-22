"""贯穿流水线的单条事件：引用输入消息，并保存处理状态、结果和完成通知。

【第二阶段新增】extras、set_extra()、get_extra() 用于跨阶段传递处理器列表与模型请求，
替代原来的单个 activated_handler 字段；clear_result()、is_stopped() 提供统一访问接口。
原有的 message_obj、result、stopped、completed 仍各司其职，不要把停止传播等同于完成处理。
"""

import asyncio
import logging
from dataclasses import dataclass, field
from pprint import pformat
from typing import Any

from ..message.components import BaseMessageComponent
from ..message.message_event_result import MessageEventResult
from ..provider.entities import ProviderRequest
from ..utils.trace import TraceSpan
from .astrbot_message import AstrBotMessage
from .message_type import MessageType

pipeline_logger = logging.getLogger("astrbot_mini.core.pipeline")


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
            # CommandFilter 解析出来的参数会临时放在 event.extras["parameters"] 里边， 可以供 Wakeing阶段读取
            # extras[activated_handlers] 存放Waking阶段通过匹配的 handler
            # extras[handlers_parsed_params] 存放一个字典 <handler名字, 参数>
        role: admin / member
        stage_trace: 【第四次调整】实际进入的阶段名称，按执行顺序保留重复项。
        is_at_or_wake_command: 本次输入是否唤醒了默认 Agent。
    """

    # 持有输入消息对象的引用，不是继承 AstrBotMessage；后续阶段共享的正是这个对象。
    message_obj: AstrBotMessage  # 正文、发送者、会话、消息类型和群号
    platform_id: str = "terminal"
    result: MessageEventResult | None = None
    stopped: bool = False
    error: str | None = None
    # default_factory 在每次实例化时调用，确保各事件不共享同一个 Event 或字典。
    completed: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    # 【第二阶段新增】每条事件创建独立字典，activated_handlers 与 provider_request 不会串到其他消息。
    extras: dict[str, Any] = field(default_factory=dict, repr=False)
    # 【第三次调整】事件增加由框架分配的权限角色，供权限过滤器使用。
    role: str = "member"
    # 【第四次调整】每条消息持有自己的阶段轨迹。
    stage_trace: list[str] = field(default_factory=list, init=False, repr=False)
    is_at_or_wake_command: bool = field(default=False, init=False)

    trace: TraceSpan = field(default_factory=TraceSpan, init=False, repr=False)
    _has_send_oper: bool = field(default=False, init=False)
    call_llm: bool = field(default=False, init=False)

    def should_call_llm(self, call_llm: bool) -> None:
        """与原版同名接口一致，传入 True 可禁止默认模型请求。

        Args:
            call_llm: 是否跳过默认请求。插件显式提交的请求仍可执行。
        """
        self.call_llm = call_llm

    def record_stage(self, name: str) -> None:
        """在阶段入口记录一次执行。

        Args:
            name: 实际进入的阶段类名。
        """
        # 轨迹属于单个事件，跨会话并发或同一事件多次进入同一阶段时都能准确记录。
        self.trace.record("stage_start", name=name)
        self.stage_trace.append(name)
        pipeline_logger.info("record stage : [pipeline] %s", name)

    def __repr__(self) -> str:
        """展示输入消息及当前处理状态。

        Returns:
            包含消息与状态的缩进多行文本。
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

    # 【第三次调整】会话键读取实际消息类别，不再固定写成 FriendMessage。
    @property
    def unified_msg_origin(self) -> str:  # UMO 统一信息来源标记
        """组合平台、消息类型与会话标识，供历史隔离和任务互斥共同使用。
        同一 UMO 的 Agent 回合串行处理，消息流水线本身可以并发执行。

        Returns:
            例如 terminal:FriendMessage:local 的统一来源键。
        """
        # UMO 同时作为历史键和会话锁键，包含平台、消息类别与会话；默认适配器仍模拟私聊。
        return (
            f"{self.platform_id}:{self.message_obj.type.value}:"  # 平台id+ 消息类型（用户、群组、其他）+会话id
            f"{self.message_obj.session_id}"
        )

    # 【第三次调整】新增一组与 AstrBot 同名的访问接口，覆盖文本、身份、类别与权限。
    def get_message_str(self) -> str:
        """读取当前输入文本。

        Returns:
            过滤器和插件处理器共同读取的消息文本。
        """
        return self.message_str

    @property
    def session_id(self) -> str:
        """当前平台内的会话标识。"""
        return self.message_obj.session_id

    def get_session_id(self) -> str:
        """返回当前会话的标识。"""
        return self.session_id

    def get_message_outline(self) -> str:
        """用消息段类型表示没有正文的消息。"""
        return self.message_str or " ".join(
            f"[{part.type.value}]" for part in self.get_messages()
        )

    def get_sender_id(self) -> str:
        """读取平台适配器提供的用户标识。

        Returns:
            发送者标识，与会话标识相互独立。
        """
        return self.message_obj.sender.user_id

    def get_group_id(self) -> str:
        """读取当前群聊标识。

        Returns:
            群聊标识；私聊时为空字符串。
        """
        return self.message_obj.group_id

    def get_message_type(self) -> MessageType:  # Enum: Group Friend Other
        """读取标准化后的消息类别。

        Returns:
            平台适配器提供的消息类别。
        """
        return self.message_obj.type

    def get_platform_name(self) -> str:
        """读取平台适配器名称。

        Returns:
            Mini 的终端或网页适配器标识。
        """
        return self.platform_id

    def get_platform_id(self) -> str:
        """Identify the platform instance that owns the message.

        Returns:
            Platform ID used to scope persisted history.
        """
        return self.platform_id

    def get_self_id(self) -> str:
        """Identify the bot on the current platform.

        Returns:
            Bot ID or an empty string if the adapter supplies none.
        """
        return self.message_obj.self_id

    def is_private_chat(self) -> bool:
        """判断当前事件是否为私聊消息。

        Returns:
            平台适配器是否将消息标记为私聊。
        """
        return self.get_message_type() is MessageType.FRIEND_MESSAGE

    def is_admin(self) -> bool:
        """检查框架分配的角色是否为管理员。

        Returns:
            发送者是否为配置中指定的管理员。
        """
        return self.role == "admin"

    # 【第三次调整】新增待发送结果读取接口，供结果装饰钩子使用。
    def get_result(self) -> MessageEventResult | None:
        """读取等待装饰和发送的当前回复。

        Returns:
            当前待发送的结果；尚未准备回复时为 None。
        """
        return self.result

    def get_sender_name(self) -> str:
        """读取发送者的显示名。

        Returns:
            优先使用平台昵称，未提供昵称时使用用户标识。
        """
        return self.message_obj.sender.nickname or self.get_sender_id()

    def get_messages(self) -> list[BaseMessageComponent]:
        """【第四次调整】按收到的顺序读取入站消息段。

        Returns:
            AstrBotMessage 持有的原列表，调用方修改列表会反映到当前消息上。
        """
        return self.message_obj.message

    def chain_result(self, chain: list[BaseMessageComponent]) -> MessageEventResult:
        """【第四次调整】根据消息段构造待发送回复。

        Args:
            chain: 按展示顺序排列的回复段，例如先 At 发送者，再追加 Plain 正文。

        Returns:
            独立的结果对象，交给插件返回或通过 set_result 交给流水线。
        """
        return MessageEventResult(chain=chain)

    def plain_result(self, text: str) -> MessageEventResult:
        """包装一个MessageEventResult返回

        Args:
            text: 准备回复的文本。

        Returns:
            新的 MessageEventResult 对象。
        """
        return MessageEventResult(text)

    # 【第三次调整】扩展已有请求接口，增加请求专属系统指令与显式上下文。
    def request_llm(  # 用于封装请求
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        contexts: list[dict[str, Any]] | None = None,
    ) -> ProviderRequest:
        """创建模型请求(ProviderRequst)，供插件通过 yield 交给流水线。

        Args:
            prompt: 提交给 Agent 的用户提示词。
            system_prompt: 仅用于本次请求的系统指令，不修改全局配置。
            contexts: 显式指定的上下文；为 None 时加载当前会话历史。

        Returns:
            模型请求数据；本方法不执行模型调用。
        """
        return ProviderRequest(
            prompt=prompt, system_prompt=system_prompt, contexts=contexts
        )

    # 【第三次调整】扩展已有结果设置接口：允许直接传入字符串。
    def set_result(self, result: MessageEventResult | str) -> None:
        """保存当前结果，等待装饰和发送阶段处理。

        Args:
            result: 插件或 Agent 生成的待发送回复。
        """
        # 只保存待发送数据；真正发送要等 RespondStage 调用平台实现的 send。
        self.result = MessageEventResult(result) if isinstance(result, str) else result

    def clear_result(self) -> None:
        """【第二阶段新增接口】清理已消费的结果，避免下一次 yield 重复装饰或发送。"""
        self.result = None

    # 【第三次调整】新增空结果构造入口，支持 make_result().message() 链式写法。
    def make_result(self) -> MessageEventResult:
        """创建空结果，支持链式构造，但不立即安排发送。

        Returns:
            可通过 message() 追加文本的新结果对象。
        """
        return MessageEventResult()

    def set_extra(self, key: str, value: Any) -> None:
        """【第二阶段新增接口】保存单条事件的跨阶段交接数据。

        Args:
            key: 约定的名称，例如 activated_handlers 或 provider_request。
            value: 本事件要交给后续阶段的数据引用。
        """
        # 保存引用而不是深拷贝。适合在同一个 event 内交接，不应把它当跨事件共享的服务容器。
        self.extras[key] = value

    # 【第三次调整】扩展已有读取接口：不传 key 时读取整个事件扩展字典。
    def get_extra(self, key: str | None = None, default: Any = None) -> Any:
        """【第二阶段新增接口】读取先前阶段写入的数据。

        Args:
            key: 约定的数据名称。
            default: 尚未写入时返回的默认值。

        Returns:
            已保存的数据或 default。
        """
        return self.extras if key is None else self.extras.get(key, default)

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
