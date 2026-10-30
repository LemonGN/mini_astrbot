"""定义流水线阶段的共同接口：接收同一事件，处理自己负责的一个环节。

简单阶段返回协程，调度器 await 完成后进入下一阶段；需要多次产出回复的阶段
返回异步生成器，每次 yield 都让调度器先运行后续阶段，再回来继续生成器。
"""

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, Awaitable

from ..platform.astr_message_event import AstrMessageEvent
from .context import PipelineContext


class Stage(ABC):
    """所有具体阶段的抽象基类，通过共享上下文访问应用服务。"""

    def __init__(self, context: PipelineContext) -> None:
        """保存阶段需要的共享服务引用。

        Args:
            context: 由应用生命周期组装的组件集合，同一流水线的阶段共享此对象。
        """
        self.ctx = context

    @abstractmethod
    def process(
        self, event: AstrMessageEvent
    ) -> Awaitable[None] | AsyncGenerator[None, None]:
        """完成消息处理中的一个环节，由子类实现具体工作。

        接口使用普通 def，是为了同时描述协程对象和异步生成器这两种返回值。
        具体阶段可以使用 async def；是否包含 yield 决定调用后得到哪一种对象。

        Args:
            event: 沿流水线传递的可变事件，可更新结果、选中处理器或设置停止标记。

        Returns:
            可等待的协程，或通过 yield 暂时把控制权交给后续阶段的异步生成器。

        Raises:
            NotImplementedError: 子类没有提供自己的阶段实现。
        """
        raise NotImplementedError
