"""【第二阶段新增文件】Agent 请求子阶段，由原 ProcessStage 的聊天分支拆出。

加载历史副本 → 追加请求正文 → 运行 Agent → 成功后保存 → 准备回复。
深拷贝和失败不提交的原则在第一阶段就存在，新增的是独立的职责边界与 ProviderRequest 入口。
会话互斥由 EventBus 在流水线外层保证，本类本身没有加锁；直接并发调用需自行处理互斥。
"""

import logging
from collections.abc import AsyncGenerator

from ....platform.astr_message_event import AstrMessageEvent
from ....provider.entities import ProviderRequest
from ....star.star_handler import EventType
from ...stage import Stage

logger = logging.getLogger(__name__)


class AgentRequestSubStage(Stage[None]):
    """【第二阶段新增类】把历史加载、Agent 运行与成功后保存放在同一职责内。"""

    async def process(self, event: AstrMessageEvent) -> AsyncGenerator[None, None]:
        """执行已准备的请求，成功保存完整协议历史，失败只准备错误回复。

        Args:
            event: extras 中应有 provider_request 的事件。

        Yields:
            回复或错误已经准备就绪的控制信号。

        Raises:
            TypeError: provider_request 不是 ProviderRequest 对象。
        """
        logger.debug("[agentRequestSubStage_check] Received event:\n%s", event)
        # 从事件读取前一层准备的请求。/ask 的正文和普通聊天在这里已经具有相同的数据结构。
        request = event.get_extra("provider_request")
        if not isinstance(request, ProviderRequest):
            raise TypeError("Agent requests require a ProviderRequest.")
        session_id = event.unified_msg_origin
        # 返回深拷贝。Runner 可以追加工具协议消息；本轮失败时丢弃副本，不污染已保存的历史。
        messages = self.ctx.conversation_manager.get_history(session_id)
        logger.info("[conversation] Loaded %s history messages.", len(messages))
        messages.append({"role": "user", "content": request.prompt})
        try:
            # Return a structured response and update the full protocol messages.
            # 工具调用全在 run 里边， 而插件在run 外边， 是外边维度的了
            response = await self.ctx.agent_runner.run(
                messages, max_steps=self.ctx.config.max_agent_steps
            )
        # 模型通信或协议失败转为用户回复；不进入 else 保存历史，因此不会留下半轮工具调用。
        except RuntimeError as exc:
            logger.error(
                "[provider] Request failed; keeping the saved history unchanged."
            )
            event.set_result(event.plain_result(str(exc)))
        else:  # 在异常捕获代码块里， else 表示没有异常的分支
            """
            ！！！HOOK 是 AOP 编程的体现 ！！！
            也可以通过设置event的某个字段的方式， 将某些内容交给插件, 把event 当成容器
            可是 Astrbot 使用 hook
            问题： 为什么Astrbot 不把event当容器， 为什么不用event给插件提供访问模型回复的接口？ 
                实际上，原版 AstrBot 已经把 event 用作消息上下文和数据容器，提供了：
                    event.set_extra(key, value)
                    event.get_extra(key)
                hook 和 这种机制能够一起使用。我们现在就是在 hook 中把响应保存进 event，供暂停中的命令恢复后读取。
            Hook 可以理解为“框架预留的调用时机”，插件（可以通过装机器）注册到这个时机的函数就是回调。
            """ 
            # Hooks receive the final structured response before history and delivery. 
            for handler in self.ctx.plugin_manager.star_handlers:
                if handler.event_type is EventType.OnLLMResponseEvent:
                    try:
                        await handler.handler(event, response)
                    except Exception as exc:
                        logger.error(
                            "[plugin] LLM response hook %s failed: %s",
                            handler.handler_full_name,
                            exc,
                        )
                    if event.is_stopped():
                        event.clear_result()
                        event.set_extra("provider_request", None)    
                        return
            messages[-1]["content"] = response.completion_text
            # 只有 Agent 成功返回才提交本轮副本；保存的是模型协议数据，尚未添加展示用机器人前缀。
            self.ctx.conversation_manager.save_history(session_id, messages)
            logger.info(
                "[conversation] Saved complete assistant and tool message history."
            )
            event.set_result(event.plain_result(response.completion_text))
        try:
            # 回复已准备好，暂停本子阶段，让 ProcessStage 和调度器完成装饰与发送；这不是 return。
            yield
        finally:
            event.clear_result()
            # 下游结束、异常或取消后清掉请求交接数据；同一插件后续 yield 可以继续发起另一轮请求。
            event.set_extra("provider_request", None)
