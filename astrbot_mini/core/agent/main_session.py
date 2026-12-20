"""聊天 Agent 回合的请求准备和历史提交。"""

import logging
from copy import deepcopy

from ..pipeline.context import PipelineContext
from ..platform.astr_message_event import AstrMessageEvent
from ..provider.entities import LLMResponse, ProviderRequest
from ..star.star_handler import EventType
from .message import Message
from .native_session import NativeAgentSession
from .runners.tool_loop_agent_runner import ToolLoopAgentRunner

logger = logging.getLogger(__name__)


class MainAgentSession(NativeAgentSession):
    """把本地 Agent 的执行和插件钩子、会话历史连在一起。"""

    def __init__(
        self, event: AstrMessageEvent, runner: ToolLoopAgentRunner, ctx: PipelineContext
    ) -> None:
        """为本次 ProviderRequest 创建独立的回合状态。

        Args:
            event: 携带 ProviderRequest 的原始消息事件。
            runner: 内置 Agent 使用的共享 Runner。
            ctx: 提供配置、插件和历史服务的流水线上下文。
        """
        super().__init__(event, runner, ctx.config.max_agent_steps)
        self.ctx = ctx
        self.session_id = event.unified_msg_origin
        self.messages: list[Message] = []
        self.has_system_prompt = False

    async def _prepare_turn(self) -> list[Message] | None:
        """读取历史，运行请求钩子并组装本轮模型消息。

        Returns:
            本轮独立的消息列表。请求钩子停止事件时返回 None。
        """
        self.event.record_stage("MainAgentSession._prepare_turn")
        # AgentRequestSubStage 已校验请求类型。显式给出 [] 表示使用空历史。
        request: ProviderRequest = self.event.get_extra("provider_request")
        if request.contexts is None:
            request.contexts = self.ctx.conversation_manager.get_history(
                self.session_id
            )
        self.event.record_stage("OnLLMRequestEvent")
        await self.ctx.plugin_manager.call_event(
            EventType.OnLLMRequestEvent, self.event, request
        )
        if self.event.is_stopped():
            return None

        # 请求钩子可能修改上下文。本轮在副本上追加消息，结束前不写回会话。
        self.messages = [Message.from_dict(item) for item in deepcopy(request.contexts)]
        logger.info("[conversation] Loaded %s history messages.", len(self.messages))
        self.messages.append(Message(role="user", content=request.prompt))
        self.has_system_prompt = bool(request.system_prompt)
        if self.has_system_prompt:
            self.messages.insert(
                0, Message(role="system", content=request.system_prompt)
            )
        return self.messages

    async def persist_llm_response(self, response: LLMResponse) -> None:
        """运行响应钩子，保存准备交付给流水线的最终响应。

        Args:
            response: 已完成回合的最终响应。
        """
        self.event.record_stage("MainAgentSession.persist_llm_response")
        self.event.record_stage("OnLLMResponseEvent")
        await self.ctx.plugin_manager.call_event(
            EventType.OnLLMResponseEvent, self.event, response
        )
        if self.event.is_stopped():
            return
        # 将钩子修改的正文写回最后一条 assistant 消息，保存时跳过本轮临时系统指令。
        self.messages[-1].content = response.completion_text
        history = self.messages[1:] if self.has_system_prompt else self.messages
        self.ctx.conversation_manager.save_history(
            self.session_id, [message.to_dict() for message in history]
        )
        logger.info("[conversation] Saved complete assistant and tool message history.")
