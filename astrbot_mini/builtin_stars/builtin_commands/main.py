"""内置命令插件：与外部插件走同一套发现、匹配和调用流程。

/help、/sid、/reset 原来就有；【第二阶段新增】/ask 将命令正文包装为 ProviderRequest。
Main 与 Hello World 的 MyPlugin 都继承 Star，不享有绕过流水线直接发送的特殊路径。
"""

from collections.abc import AsyncGenerator

from ...api.event import AstrMessageEvent, MessageEventResult, filter
from ...api.provider import ProviderRequest
from ...api.star import Star


class Main(Star):
    """通过公共插件 API 准备纯文本回复或模型请求。"""

    # 【第四次调整】将空提及检查注册为高优先级的入站监听器，和命令处理器走同一条插件分派路径。
    @filter.command("help")
    async def help(self, event: AstrMessageEvent) -> None:
        """显示实际加载的命令列表，不直接调用发送接口。

        Args:
            event: 当前帮助命令事件，回复保存在其 result 中。
        """
        event.set_result(
            event.plain_result(
                "/help：帮助；/sid：会话信息；/reset：清空历史；/ask 正文：请求模型；/quit：退出。\n"
                f"已加载命令：{'、'.join('/' + name for name in self.context.commands)}。\n"
                "普通消息交给当前配置的模型。使用 DeepSeek 时，可以请模型调用 calculate 工具计算 12 + 30。"
            )
        )

    @filter.command("sid")
    async def sid(self, event: AstrMessageEvent) -> None:
        """分别展示统一会话标识和发送者标识，便于观察消息归属。

        Args:
            event: 包含平台、会话和发送者信息的命令事件。
        """
        event.set_result(
            event.plain_result(
                f"UMO: {event.unified_msg_origin}\nUID: {event.get_sender_id()}"
            )
        )

    @filter.command("reset")
    async def reset(self, event: AstrMessageEvent) -> None:
        """通过共享服务清空当前会话，其他会话不受影响。

        Args:
            event: 用 unified_msg_origin 指定要清空历史的会话。
        """
        self.context.active_event_registry.stop_all(
            event.unified_msg_origin, exclude=event
        )
        self.context.conversation_manager.clear(event.unified_msg_origin)
        if self.context.subagents is not None:
            await self.context.subagents.close(event.unified_msg_origin)
        event.set_extra("_clean_group_context_session", True)
        event.set_result(event.plain_result("当前会话历史已清空。"))

    # 【第二阶段新增命令】保留在普通插件机制内，用来观察插件如何把模型请求交给框架。
    @filter.command("ask")
    async def ask(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[ProviderRequest | MessageEventResult, None]:
        """【第二阶段新增】用插件产出的请求对象进入框架统一的 Agent 路径。

        Args:
            event: 包含命令和后续请求正文的事件。

        Yields:
            有正文时产出 ProviderRequest；缺正文时产出用法提示 MessageEventResult。
        """
        # Send all text after the first space as the prompt.
        parts = event.message_str.split(maxsplit=1)
        if len(parts) == 1:
            yield event.plain_result("用法：/ask 正文，例如 /ask 请解释加法。")
            return
        # yield 的是请求数据，不是回答；由 ProcessStage 接收后进入 Agent，插件自己不调用 SDK。
        yield event.request_llm(prompt=parts[1])
