"""定义阶段接口，并保存已经声明的阶段类。

【第二阶段新增】registered_stages 和 @register_stage 记录类；Stage.initialize(ctx)
在异步初始化阶段保存共享服务。第一阶段是在构造阶段实例时直接传入 context。
process() 接收单条事件；阶段实例长期复用，不能把当前消息的临时状态存入 self。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, Awaitable
from typing import Generic, TypeVar

from ..platform.astr_message_event import AstrMessageEvent
from .context import PipelineContext

StageYieldT = TypeVar("StageYieldT", covariant=True)

# 【第二阶段新增】模块级注册表在导入阶段收集类型；不要与 scheduler.stages 中的实例混淆。
registered_stages: list[type[Stage[None]]] = []
StageType = TypeVar("StageType", bound="Stage[None]")


# 注意类型的写法
def register_stage(stage_type: type[StageType]) -> type[StageType]:
    """【第二阶段新增】将阶段类放进注册表，不创建实例也不执行消息。

    Args:
        stage_type: 当前模块声明的具体阶段类。

    Returns:
        原来的阶段类，继承关系和方法不变。
    """
    # 装饰器原样返回类，只登记、不包装 process，也不创建阶段实例。
    if stage_type not in registered_stages:
        registered_stages.append(stage_type)
    return stage_type


class Stage(ABC, Generic[StageYieldT]):
    """Define initialization and processing with an explicit yielded value type."""

    async def initialize(self, ctx: PipelineContext) -> None:
        """【第二阶段新增】在启动消息任务前注入共享服务引用。

        Args:
            ctx: 由生命周期组装的配置、插件、会话和 Agent 服务。
        """
        # 保存现有服务引用。ctx 在应用初始化时注入，单条事件到来时只传 event。
        self.ctx = ctx

    @abstractmethod
    # 这里故意用普通 def 描述接口：子类 async def 可以返回协程对象，也可以返回异步生成器。
    # 是否写了 yield 决定返回哪一种对象；调度器分别用 await 和 async for 驱动它们。
    def process(
        self, event: AstrMessageEvent
    ) -> Awaitable[None] | AsyncGenerator[StageYieldT, None]:
        """Define processing as an awaitable or an asynchronous generator.

        Args:
            event: Shared message input, pending result, and propagation state.

        Returns:
            An awaitable, or an asynchronous generator yielding the value type
            declared by the concrete stage.
        """
        raise NotImplementedError
