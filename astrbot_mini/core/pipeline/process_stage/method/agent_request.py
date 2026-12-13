"""在 Agent 的一轮会话前后调用插件的请求和响应钩子。"""

import logging
from collections.abc import AsyncGenerator
from copy import deepcopy

from ....agent.tool import current_event
from ....platform.astr_message_event import AstrMessageEvent
from ....provider.entities import ProviderRequest
from ....star.star_handler import EventType
from ...stage import Stage

logger = logging.getLogger(__name__)


class AgentRequestSubStage(Stage[None]):
    """仅在请求成功后提交完整会话历史。"""

    async def process(self, event: AstrMessageEvent) -> AsyncGenerator[None, None]:
        """准备上下文、执行钩子，并交出最终回复。

        Args:
            event: 通过 extras 携带 ProviderRequest 的消息事件。

        Yields:
            回复已准备好，可以进入装饰与发送阶段的控制信号。

        Raises:
            TypeError: 事件未携带有效的 ProviderRequest。
        """
        request = event.get_extra("provider_request")
        if not isinstance(request, ProviderRequest):
            raise TypeError("Agent requests require a ProviderRequest.")
        try:
            session_id = event.unified_msg_origin
            # 【第三次调整】补齐会话上下文后调用请求前钩子，允许插件修改本轮请求。
            if request.contexts is None:
                request.contexts = self.ctx.conversation_manager.get_history(session_id)
            await self.ctx.plugin_manager.call_event(
                EventType.OnLLMRequestEvent, event, request
            )
            if event.is_stopped():
                return
            messages = deepcopy(request.contexts)
            logger.info("[conversation] Loaded %s history messages.", len(messages))
            # 钩子回调完， 构造上下文
            messages.append({"role": "user", "content": request.prompt})
            # 【第三次调整】本轮专属系统指令仅放入工作消息，不改变全局模型配置。
            has_system_prompt = bool(request.system_prompt)
            if has_system_prompt:
                messages.insert(0, {"role": "system", "content": request.system_prompt})

            try:
                # 【第三次调整】为插件工具设置任务独立的当前事件，并在 finally 中恢复。
                token = current_event.set(event)  # 保存
                try:
                    response = await self.ctx.agent_runner.run(
                        messages, max_steps=self.ctx.config.max_agent_steps
                    )
                finally:
                    current_event.reset(token)  # 恢复
            except RuntimeError as exc:
                logger.error(
                    "[provider] Request failed; keeping the saved history unchanged."
                )
                event.set_result(event.plain_result(str(exc)))
            else:  # 如果成功了
                # 【第三次调整】原有最终响应钩子改由管理器统一分发，仍在保存历史和发送前执行。
                await self.ctx.plugin_manager.call_event(  # 过完钩子再存历史、发结果
                    EventType.OnLLMResponseEvent, event, response
                )
                if event.is_stopped():
                    return
                messages[-1]["content"] = response.completion_text
                # 【第三次调整】保存时移除本轮临时插入的系统指令，保留完整模型与工具协议。
                self.ctx.conversation_manager.save_history(
                    session_id, messages[1:] if has_system_prompt else messages
                )
                logger.info(
                    "[conversation] Saved complete assistant and tool message history."
                )
                event.set_result(event.plain_result(response.completion_text))
            yield
        finally:
            event.clear_result()
            event.set_extra("provider_request", None)
