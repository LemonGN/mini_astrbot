"""内置命令插件：与外部插件走同一套发现、匹配和调用流程。

/help、/sid、/reset 原来就有；【第二阶段新增】/ask 将命令正文包装为 ProviderRequest。
Main 与 Hello World 的 MyPlugin 都继承 Star，不享有绕过流水线直接发送的特殊路径。
"""

from collections.abc import AsyncGenerator
from sys import maxsize

from ...api.event import AstrMessageEvent, MessageEventResult, filter
from ...api.message_components import At, AtAll
from ...api.provider import ProviderRequest
from ...api.star import Star


class Main(Star):
    """通过公共插件 API 准备纯文本回复或模型请求。"""

    @filter.event_message_type(filter.EventMessageType.ALL, priority=maxsize - 1)
    async def handle_empty_mention(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """识别仅包含一个机器人提及的消息。

        Args:
            event: 适配器交给流水线的消息事件。

        Yields:
            只有在消息单独提及当前机器人时，交出一条询问用户需求的回复。
        """
        event.record_stage("Main.handle_empty_mention")
        parts = event.get_messages()
        bot_id = event.message_obj.self_id
        # 普通消息也会匹配监听器，但会在这里直接结束，交回默认聊天路径。
        if not (
            len(parts) == 1
            and isinstance(parts[0], At)
            and not isinstance(parts[0], AtAll)
            and bot_id
            and str(parts[0].qq) == bot_id
        ):
            return
        yield event.plain_result("想要问什么呢？")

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
                f"UMO: {event.unified_msg_origin}\nUID: {event.message_obj.sender_id}"
            )
        )

    @filter.command("reset")
    async def reset(self, event: AstrMessageEvent) -> None:
        """通过共享服务清空当前会话，其他会话不受影响。

        Args:
            event: 用 unified_msg_origin 指定要清空历史的会话。
        """
        self.context.conversation_manager.clear(event.unified_msg_origin)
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
