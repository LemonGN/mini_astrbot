"""调度器：连接各阶段，并在生成器暂停时递归执行它的下游。

【第二阶段调整】构造函数只保存上下文，initialize() 再按注册表和名称顺序初始化阶段。
洋葱式递归与 aclosing 清理在第一阶段就已存在：一次 yield → 一次下游 → 恢复生成器。
建议对 /helloworld 打断点，观察同一 event 怎样依次经过三次“装饰 → 发送”。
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
            raise RuntimeError("Stage registry must match STAGES_ORDER exactly.")
        self.stages.clear()
        for name in STAGES_ORDER:
            # 这里才从类创建本次流水线的阶段实例；同一个实例会处理多条事件。
            stage = by_name[name]()  # 创建实例
            # 所有阶段共享同一个 ctx；ProcessStage 还会在此初始化自己持有的两个子阶段。
            await stage.initialize(self.ctx)
            self.stages.append(stage)

    async def execute(self, event: AstrMessageEvent, from_stage: int = 0) -> None:
        """执行指定阶段及其下游，在每次 yield 后先运行下游再恢复生成器。

        伪代码：
            若已停止或越过末尾 → 返回
            记录这次进入的阶段 → 调用 process
            若是协程 → 等待完成 → 未停止时递归进入下一阶段
            若是异步生成器 → 每次 yield 后递归执行下游 → 返回本层恢复生成器
            停止、异常或取消 → 关闭仍暂停的生成器，执行其中的 finally

        Args:
            event: 所有递归分支共享的同一事件对象。
            from_stage: 本次递归要开始处理的阶段下标，外部调用通常使用默认值。

        Raises:
            RuntimeError: 尚未调用 initialize，没有可执行的阶段实例。
        """
        if not self.stages:
            raise RuntimeError("PipelineScheduler must be initialized first.")
        # 递归终点：已越过最后阶段说明本次下游结束；stopped 则要求停止当前事件传播。
        if from_stage >= len(self.stages) or event.is_stopped():
            return
        stage = self.stages[from_stage]
        event.record_stage(type(stage).__name__)
        # 调用方法只得到协程或异步生成器对象，此时尚未执行它的函数体。
        operation = stage.process(event)
        if isinstance(operation, AsyncGenerator):
            # 原有机制：提前 break、下游异常或取消时显式关闭生成器，及时执行内部 finally。
            async with aclosing(operation):
                # 本层收到的是“可以执行下游”的控制信号；回复早已写在共享的 event.result 上。
                async for _ in operation:
                    if event.is_stopped():
                        break
                    # 先递归执行当前阶段之后的所有阶段；返回后，async for 才让当前生成器从 yield 处恢复。
                    await self.execute(event, from_stage + 1)
                    # 下游也可能停止事件；再次检查后直接关闭生成器，避免恢复 yield 后的普通业务代码。
                    if event.is_stopped():
                        break
        else:
            # 普通协程阶段没有暂停产出的接口：等待它完成，再继续后面的阶段。
            await operation
            if event.is_stopped():
                logger.info("[pipeline] Event stopped; skipping remaining stages.")
                return
            await self.execute(event, from_stage + 1)
