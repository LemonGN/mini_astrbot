"""【第二阶段调整】用类名声明执行顺序，不再在这里直接导入并保存阶段类。

bootstrap 导入模块 → 装饰器注册类 → scheduler 按本表创建并初始化实例。
本表包含九个顶层阶段。四个嵌套阶段由 ProcessStage 及其 Agent 分流阶段逐层管理。
"""

STAGES_ORDER = (
    "WakingCheckStage",
    "WhitelistCheckStage",
    "SessionStatusCheckStage",
    "RateLimitStage",
    "ContentSafetyCheckStage",
    "PreProcessStage",
    "ProcessStage",
    "ResultDecorateStage",
    "RespondStage",
)
