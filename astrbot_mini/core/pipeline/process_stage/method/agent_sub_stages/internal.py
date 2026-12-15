"""内置 Agent 负责本地工具循环和会话历史。模型可由远程 Provider 提供。"""

import logging
from collections.abc import AsyncGenerator
from copy import deepcopy
from typing import cast

from .....agent.tool import current_event
from .....platform.astr_message_event import AstrMessageEvent
from .....provider.entities import ProviderRequest
from .....star.star_handler import EventType
from ....context import PipelineContext
from ....stage import Stage

logger = logging.getLogger(__name__)


class InternalAgentSubStage(Stage[None]):
    """准备协议消息，执行本地 Runner，成功后提交历史。"""

    async def initialize(self, ctx: PipelineContext) -> None:
        """取得生命周期创建的本地 Runner。

        Args:
            ctx: 提供 Runner 和会话管理器的流水线上下文。

        Raises:
            RuntimeError: 内置 Agent 缺少 Runner。
        """
        await super().initialize(ctx)
        if ctx.agent_runner is None:
            raise RuntimeError("Internal agent requires a local runner.")
        self.runner = ctx.agent_runner

    async def process(self, event: AstrMessageEvent) -> AsyncGenerator[None, None]:
        """执行模型与工具往返，并准备发送最终回复。

        伪代码：
            取请求与会话历史 → 调用请求钩子 → 若停止则返回
            复制消息 → 追加用户正文和本轮系统指令
            设置工具的当前事件 → 执行 Runner → 无论成功失败都恢复事件引用
            请求失败 → 保留旧历史 → 准备错误回复
            请求成功 → 调用响应钩子 → 若停止则返回
            将钩子修改后的回复写回消息 → 去掉临时指令 → 保存历史 → 准备回复
            yield → 由上层装饰、发送并清理本轮结果

        Args:
            event: 携带已校验 ProviderRequest 的事件。

        Yields:
            回复已经写入 event.result 的控制信号。
        """
        event.record_stage(type(self).__name__)
        request = cast(ProviderRequest, event.get_extra("provider_request"))
        session_id = event.unified_msg_origin
        # 钩子可以读取或覆盖完整上下文。历史服务交给请求的是副本。
        if request.contexts is None:
            request.contexts = self.ctx.conversation_manager.get_history(session_id)
        await self.ctx.plugin_manager.call_event(
            EventType.OnLLMRequestEvent, event, request
        )
        if event.is_stopped():
            return

        # Runner 会原地追加工具往返，所以再复制一份，避免反向修改请求钩子持有的列表。
        messages = deepcopy(request.contexts)
        logger.info("[conversation] Loaded %s history messages.", len(messages))
        messages.append({"role": "user", "content": request.prompt})
        has_system_prompt = bool(request.system_prompt)
        if has_system_prompt:
            messages.insert(0, {"role": "system", "content": request.system_prompt})

        try:
            # ContextVar 让插件工具拿到本任务的事件，避免与并行的其他会话串用。
            token = current_event.set(event)
            try:
                response = await self.runner.run(
                    messages, max_steps=self.ctx.config.max_agent_steps
                )
            finally:
                current_event.reset(token)
        except RuntimeError as exc:
            logger.error(
                "[provider] Request failed; keeping the saved history unchanged."
            )
            event.set_result(event.plain_result(str(exc)))
        else:
            await self.ctx.plugin_manager.call_event(
                EventType.OnLLMResponseEvent, event, response
            )
            if event.is_stopped():
                return
            # 同时保留工具协议和钩子改写的文本。临时系统指令只参与本轮推理。
            messages[-1]["content"] = response.completion_text
            self.ctx.conversation_manager.save_history(
                session_id, messages[1:] if has_system_prompt else messages
            )
            logger.info(
                "[conversation] Saved complete assistant and tool message history."
            )
            event.set_result(event.plain_result(response.completion_text))
        yield
