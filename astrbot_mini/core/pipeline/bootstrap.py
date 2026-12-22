"""【第二阶段新增】通过导入阶段模块，触发 @register_stage 装饰器。

这里注册的是类，不是实例。Python 缓存导入过的模块，因此重复调用不会反复执行其类定义。
导入只解决“有哪些阶段”，执行顺序仍由 stage_order.py 决定。

问题： 为什么 import 一下， 装饰器就能生效？
千万注意：首次导入模块时，会执行模块顶层的代码，包括类定义和类上的装饰器。

bootstrap: 自力更生； 引导程序[计]
"""

from importlib import import_module


def ensure_builtin_stages_registered() -> None:
    """【第二阶段新增】导入所有内置阶段模块，触发类注册装饰器。"""
    for module in (
        "waking_check",
        # 【第四次调整】导入新增的五个顶层阶段并触发注册。
        "whitelist_check",
        "session_status_check",
        "rate_limit_check",
        "content_safety_check",
        "preprocess_stage",
        "process_stage",
        "result_decorate",
        "respond",
    ):
        # 首次导入会执行类定义及其 @register_stage 装饰器，注册表里增加的是类对象，不是处理结果。
        import_module(f"astrbot_mini.core.pipeline.{module}.stage")
