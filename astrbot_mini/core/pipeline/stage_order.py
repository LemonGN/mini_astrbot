"""【第二阶段调整】用类名声明执行顺序，不再在这里直接导入并保存阶段类。

bootstrap 导入模块 → 装饰器注册类 → scheduler 按本表创建并初始化实例。
本表只包含四个顶层阶段，两个处理子阶段由 ProcessStage 自己管理。
"""

STAGES_ORDER = (
    "WakingCheckStage",
    "ProcessStage",
    "ResultDecorateStage",
    "RespondStage",
)
