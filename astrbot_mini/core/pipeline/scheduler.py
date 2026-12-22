"""调度器：连接各阶段，并在生成器暂停时递归执行它的下游。

【第二阶段调整】构造函数只保存上下文，initialize() 再按注册表和名称顺序初始化阶段。
【第四次调整】每次 yield 都递归执行一次下游。生成器耗尽后，当前层的循环继续遍历后续阶段。
可以发送「你好」，观察第一次下游检查时结果为空，第二次发出回复，最后再检查一次空结果。
"""

import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing

from ..platform.astr_message_event import AstrMessageEvent
from .bootstrap import ensure_builtin_stages_registered
from .context import PipelineContext
from .stage import Stage, registered_stages
from .stage_order import STAGES_ORDER

logger = logging.getLogger(__name__)


class PipelineScheduler:
    """初始化注册阶段，并通过递归与生成器暂停点驱动流水线。"""

    def __init__(self, context: PipelineContext) -> None:
        """保存上下文，异步阶段初始化留给 initialize。

        Args:
            context: 生命周期创建的共享配置与各服务引用。
        """
        self.ctx = context
        # 【第二阶段调整】构造时只准备容器，实际创建与异步初始化放入 initialize。
        self.stages: list[Stage[None]] = []

    async def initialize(self) -> None:
        """【第二阶段新增】按名称顺序创建并异步初始化所有注册阶段。

        Raises:
            RuntimeError: 注册的阶段名与执行顺序表不一致，或存在同名注册。
        """
        ensure_builtin_stages_registered()
        # 注册顺序由导入过程决定，执行顺序由 STAGES_ORDER 决定；用名称索引把两者解耦。
        by_name = {
            stage.__name__: stage for stage in registered_stages
        }  # 根据名字索引类
        # 同时检查缺失、多余和同名注册，避免阶段被静默跳过或覆盖。
        # 注意 set() 是将一个东西转变成集合  set([1,2]) = {1, 2}  如果是字典那就取key
        if set(by_name) != set(STAGES_ORDER) or len(by_name) != len(registered_stages):
            raise RuntimeError("阶段注册表必须与 STAGES_ORDER 中的阶段名称完全一致。")
        self.stages.clear()
        for name in STAGES_ORDER:
            # 这里才从类创建本次流水线的阶段实例；同一个实例会处理多条事件。
            stage = by_name[name]()  # 创建实例
            # 所有阶段共享同一个 ctx；ProcessStage 还会在此初始化自己持有的两个子阶段。
            await stage.initialize(self.ctx)
            self.stages.append(stage)

    async def execute(self, event: AstrMessageEvent, from_stage: int = 0) -> None:
        """执行指定阶段及其下游

        Args:
            event: 所有递归分支共享的同一事件对象。
            from_stage: 本次递归要开始处理的阶段下标，外部调用通常使用默认值。

        Raises:
            RuntimeError: 尚未调用 initialize，没有可执行的阶段实例。
        """
        if not self.stages:
            raise RuntimeError("请先初始化流水线调度器。")
        registry = self.ctx.plugin_manager.context.active_event_registry
        with registry.event_context(event):
            await self._process_stages(event, from_stage)

    async def _process_stages(
        self, event: AstrMessageEvent, from_stage: int = 0
    ) -> None:
        """执行剩余阶段，在生成器每次暂停时递归执行下游阶段。

        Args:
            event: 本次流水线执行过程中共享的事件。
            from_stage: 当前分支要执行的第一个阶段的下标。
        """
        for i in range(from_stage, len(self.stages)):
            if event.is_stopped():
                return
            stage = self.stages[i]
            event.record_stage(type(stage).__name__)
            operation = stage.process(event)

            if isinstance(operation, AsyncGenerator):
                # 退出时关闭仍暂停的生成器，确保清掉已发送结果，并回收 Agent 子任务。
                async with aclosing(operation):
                    async for _ in operation:
                        if event.is_stopped():
                            return
                        # 暂停当前生成器，先用同一个事件对象完整运行它的下游，再回来取下一次产出。
                        await self._process_stages(event, i + 1)
                        if event.is_stopped():
                            return
                # 【第四次调整】生成器耗尽后本层 for 仍会进入下一阶段。先前产出的结果已由子阶段清理。
            else:
                await operation
                if event.is_stopped():
                    logger.info("[pipeline] 事件已停止，跳过剩余阶段。")
                    return
