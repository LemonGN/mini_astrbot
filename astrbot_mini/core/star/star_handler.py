"""【第二阶段新增】将一个插件绑定方法及其过滤条件打包为处理器元数据。

原来只有“命令名 → 绑定方法”的字典；现在唤醒阶段读取元数据做匹配，执行阶段读取 handler 调用。
它是描述“某个方法何时可以运行”的数据对象，本身不匹配消息、不执行插件、不持有回复。
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import TYPE_CHECKING

from ..message.message_event_result import MessageEventResult
from ..provider.entities import ProviderRequest

if TYPE_CHECKING:
    from .filter import HandlerFilter


class EventType(Enum):
    """按照处理器（handler）接收的框架事件划分调用时机。"""

    AdapterMessageEvent = auto()  # auto() 用于枚举类型自动赋值，避免手写 =1 =2 =3
    OnLLMResponseEvent = auto()
    # 【第三次调整】新增请求前、装饰、发送后和加载完成时机；上面的模型响应时机原本已有。
    OnLLMRequestEvent = auto()
    OnDecoratingResultEvent = auto()
    OnAfterMessageSentEvent = auto()
    OnAstrBotLoadedEvent = auto()


@dataclass
class StarHandlerMetadata:
    """【第二阶段新增】描述一个处理器及其运行条件，不自行执行消息。

    Attributes:
        handler: 绑定到插件实例的命令方法或模型钩子。
        event_filters: 激活该方法时必须全部通过的过滤器列表。
        handler_name: 日志使用的方法名，与命令名不一定相同。
        event_type: 决定处理器何时被调用的框架事件类型。
    """

    # 从实例上取出的绑定方法内部持有 __self__，因此元数据间接引用具体插件；无需再传 self。
    handler: Callable[
        ...,
        Awaitable[MessageEventResult | ProviderRequest | None]
        | AsyncGenerator[MessageEventResult | ProviderRequest | None, None],
    ]
    # 列表保存规则对象；唤醒阶段按 all 语义检查，元数据本身没有 filter 或执行方法。
    event_filters: list[HandlerFilter] = field(default_factory=list)
    handler_name: str = ""
    event_type: EventType = EventType.AdapterMessageEvent
    # 【第三次调整】处理器元数据新增附加配置，用于保存 priority 等声明信息。
    extras_configs: dict = field(default_factory=dict)

    @property
    def handler_full_name(self) -> str:
        """组合模块路径与方法限定名，区分不同插件中的同名方法。

        Returns:
            模块路径加 __qualname__ 的完整方法标识。
        """
        return f"{self.handler.__module__}.{self.handler.__qualname__}"
