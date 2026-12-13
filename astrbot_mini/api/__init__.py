"""向教学插件提供精简的公共接口。"""

import logging

# 【第三次调整】公共 API 新增插件字典配置和 llm_tool 装饰器导出。
from ..core.star.config import AstrBotConfig
from ..core.star.filter import llm_tool

logger = logging.getLogger("astrbot_mini")

__all__ = ["AstrBotConfig", "llm_tool", "logger"]  # 用来显式声明这个模块对外公开的名字
