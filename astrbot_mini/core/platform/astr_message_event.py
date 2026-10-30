"""把消息数据与可变处理状态放在同一个事件中，贯穿整条流水线。

平台、唤醒检查、插件、结果装饰和发送阶段都操作同一个事件实例。
理解这些状态何时变化，可以串起 /sid、普通聊天和空消息三条执行路径。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field

from ..message.message_event_result import MessageEventResult
from .astrbot_message import AstrBotMessage


@dataclass
class AstrMessageEvent:
    """封装输入消息、选中的处理函数、待发送结果与完成通知。

    Attributes:
        message_obj: 规范化消息本体，保存文本、发送者和会话标识。
        platform_id: 平台标识，参与构造跨平台的会话来源键。
        result: 当前待发送的回复；尚无结果或已发送清理后为 None。
        stopped: 是否停止后续处理；这与“处理已经完成”的 completed 不同。
        error: 消息处理异常的文本，供等待完成的终端适配器检查。
        activated_handler: 唤醒检查阶段匹配到的插件绑定方法；未匹配时为 None。
        completed: 总线处理结束后置位，唤醒等待本条消息的终端输入流程。
    """

    message_obj: AstrBotMessage
    platform_id: str = "terminal"
    result: MessageEventResult | None = None
    stopped: bool = False
    error: str | None = None
    # 插件支持两种写法：async def 中 set_result 后返回，或 async def 中 yield
    # 逐条产生回复。类型注解同时描述可等待协程和异步生成器这两种返回值。
    activated_handler: (
        Callable[
            [AstrMessageEvent],
            Awaitable[None] | AsyncGenerator[MessageEventResult, None],
        ]
        | None
    ) = None
    # 每条消息必须拥有独立的通知对象，不能让所有事件共享一个 Event 实例。
    completed: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    # asyncio.Event 是异步通知对象， 是个T/F 指示灯
    # 当前类具有 @dataclass修饰， 在数据类中使用 field 可以对成员属性进行一些设置
    # default_factory 表示生成实例时要使用的值， 如果是函数则在每一次实例化时候调用
    # repr 表示这个字段在调用 __repr__ 时候是否打印
    # 以后使用 event.completed.set() 将这个标志设置为True
    # await event.completed.wait() 意思是：“如果标记还没有设置，我就在这里暂停等待，把执行机会让给其他任务。”

    @property
    def message_str(self) -> str:
        """提供插件常用的文本访问入口，实际数据仍保存在 message_obj 中。

        Returns:
            当前输入文本；进入处理阶段时，唤醒检查已经移除首尾空白。
        """
        return self.message_obj.message_str

    def get_sender_name(self) -> str:
        """读取发送者名称；Mini 直接用发送者标识充当显示名称。

        Returns:
            发送者标识；终端没有独立的用户资料，因此没有额外昵称查询。
        """
        return self.message_obj.sender_id

    def get_messages(self) -> list[str]:
        """按简化的消息链接口返回输入文本。

        Returns:
            只包含一个文本元素的列表；Mini 没有图片、语音等多媒体组件。
        """
        return [self.message_str]

    def plain_result(self, text: str) -> MessageEventResult:
        """创建结果对象，常用于插件的 yield event.plain_result(...) 写法。

        Args:
            text: 要放入回复中的纯文本。

        Returns:
            新的待发送结果；此方法既不设置 event.result，也不立即发送。
        """
        return MessageEventResult(text)

    @property
    def unified_msg_origin(self) -> str:
        """拼接统一来源键，供会话管理器隔离不同平台和会话的历史。

        Returns:
            平台、消息类型和会话标识的组合，如 terminal:FriendMessage:local。
        """
        # Mini 固定使用 FriendMessage；这里的 session_id 不一定等于 sender_id。
        return f"{self.platform_id}:FriendMessage:{self.message_obj.session_id}"

    def set_result(self, result: MessageEventResult) -> None:
        """保存当前回复，让后续的装饰与发送阶段统一处理。

        Args:
            result: 插件或 Agent 产生的待发送结果。
        """
        self.result = result

    def stop_event(self) -> None:
        """标记事件停止；调度器检查标记后跳过后续阶段。

        只修改流程控制状态，不会发送回复，也不会设置 completed。
        即使空消息在唤醒检查中停止，总线最终仍会通知本条事件处理完成。
        """
        self.stopped = True

    async def send(self, result: MessageEventResult) -> None:
        """定义平台发送接口，由终端等具体事件子类实现。

        Args:
            result: 已经过流水线准备、现在要交给平台发送的结果。

        Raises:
            NotImplementedError: 子类尚未实现实际发送方式时抛出。
        """
        raise NotImplementedError
