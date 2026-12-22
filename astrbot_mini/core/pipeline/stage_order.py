"""【第二阶段调整】用类名声明执行顺序，不再在这里直接导入并保存阶段类。

bootstrap 导入模块 → 装饰器注册类 → scheduler 按本表创建并初始化实例。
【第四次调整】本表扩展到九个顶层阶段。四个嵌套阶段由 ProcessStage 及其 Agent 分流阶段逐层管理。
"""

STAGES_ORDER = (
    "WakingCheckStage",
    # 【第四次调整】在唤醒之后、插件与 Agent 处理之前补齐检查和预处理。
    "WhitelistCheckStage",
    "SessionStatusCheckStage",
    "RateLimitStage",
    "ContentSafetyCheckStage",
    "PreProcessStage",
    "ProcessStage",
    "ResultDecorateStage",
    "RespondStage",
)
