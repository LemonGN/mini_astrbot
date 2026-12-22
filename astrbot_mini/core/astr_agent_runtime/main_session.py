"""为普通聊天和插件显式提交的请求准备本轮执行器。"""

import logging
from copy import deepcopy

from ..agent.message import Message
from ..agent.run_context import ContextWrapper
from ..agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from ..agent.runtime import AgentTurn
from ..message.components import Image
from ..platform.message_type import MessageType
from ..provider.entities import ProviderRequest
from ..star.star_handler import EventType
from ..tools.message_tools import GetGroupMessageHistoryTool
from .session import MainAgentBuildResult, NativeAgentSession

logger = logging.getLogger(__name__)


class MainAgentSession(NativeAgentSession):
    """在会话锁中读取最新历史，并执行请求钩子。"""

    async def _prepare_turn(self, turn: AgentTurn) -> MainAgentBuildResult | None:
        """把消息或插件请求转换为可执行的模型输入。

        Args:
            turn: 已经取得执行权的当前回合。

        Returns:
            仅供本轮使用的执行器和请求。输入为空或事件停止时返回 None。
        """
        event = turn.input.event
        event.record_stage("MainAgentSession._prepare_turn")
        request: ProviderRequest | None = event.get_extra("provider_request")
        if request is None:
            urls = [
                part.url
                for part in event.get_messages()
                if isinstance(part, Image) and part.url
            ]
            if not event.message_str and not urls:
                return None
            request = ProviderRequest(prompt=event.message_str, image_urls=urls)
        else:
            # 同一插件可能重复使用请求对象，每次执行都应从独立副本开始。
            request = deepcopy(request)
        if request.contexts is None:
            request.contexts = self.ctx.conversation_manager.get_history(self.umo)
        event.set_extra("provider_request", request)
        event.record_stage("OnLLMRequestEvent")
        await self.ctx.plugin_manager.call_event(
            EventType.OnLLMRequestEvent, event, request
        )
        if event.is_stopped():
            return None

        # 在钩子处理完请求之后再组装模型消息，显式传入空列表表示使用空历史。
        messages = [
            Message.from_dict(item) for item in deepcopy(request.contexts or [])
        ]
        logger.info("[conversation] 已加载 %s 条历史消息。", len(messages))
        user_message = Message(role="user", content=request.prompt)
        if request.image_urls or request.extra_user_content_parts:
            prompt = request.prompt or (
                "请描述这张图片。" if request.image_urls else ""
            )
            user_message.content = [
                {"type": "text", "text": prompt},
                *deepcopy(request.extra_user_content_parts),
                *(
                    {"type": "image_url", "image_url": {"url": url}}
                    for url in request.image_urls
                ),
            ]
        messages.append(user_message)
        if request.system_prompt:
            messages.insert(0, Message(role="system", content=request.system_prompt))

        context = self.ctx.plugin_manager.context
        tools = list(self.ctx.plugin_manager.llm_tools)
        if (
            event.get_message_type() is MessageType.GROUP_MESSAGE
            and event.get_platform_name() != "webchat"
            and context.provider_ltm_settings["group_message_history_enable"]
        ):
            tools.append(GetGroupMessageHistoryTool(context))
        runner = ToolLoopAgentRunner(
            self.ctx.provider,
            plugin_tools=tools,
            run_context=ContextWrapper(turn.input, messages),
            plugin_manager=self.ctx.plugin_manager,
        )
        return MainAgentBuildResult(runner, request)
