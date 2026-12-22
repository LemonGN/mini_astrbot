"""插件作者的公共导入入口：集中导出事件、结果、请求与过滤器。

与 AstrBot 一样，模型请求和响应类型从 api.provider 导出。
本文件只转发已有类型；从这里导入，不会创建管理器或启动任务。
"""
# 【第三次调整】本轮仅统一中文说明；这里继续导出原有事件、结果与过滤器入口。

from ..core.message.message_event_result import MessageChain, MessageEventResult
from ..core.platform.astr_message_event import AstrMessageEvent
from ..core.star import filter

# 【第四次调整】通过事件 API 一并公开消息链，供插件构造或读取结构化回复。
__all__ = ["AstrMessageEvent", "MessageChain", "MessageEventResult", "filter"]
