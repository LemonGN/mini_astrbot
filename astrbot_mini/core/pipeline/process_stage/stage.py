"""处理分流：把插件输出和普通聊天路由到对应的子阶段。

【第二阶段调整】第一阶段直接在此调用插件、读写历史、运行 Agent；现在本阶段只做协调。
【第二阶段新增】StarRequestSubStage 负责插件调用，AgentRequestSubStage 负责模型请求。
插件产出的 ProviderRequest 会转交 Agent；普通文本也先包装为同样的请求对象。
本层的空 yield 交出执行权，真正的回复数据已存入 event.result。
"""

import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing

from ...platform.astr_message_event import AstrMessageEvent
from ...provider.entities import ProviderRequest
from ..context import PipelineContext
from ..stage import Stage, register_stage
from .method.agent_request import AgentRequestSubStage
from .method.star_request import StarRequestSubStage

logger = logging.getLogger(__name__)


@register_stage
class ProcessStage(Stage[None]):
    """协调插件调用与 Agent 请求，把准备好的结果交给后续阶段。"""

    async def initialize(self, ctx: PipelineContext) -> None:
        """【第二阶段新增】创建两个子阶段并注入同一组共享服务。

        Args:
            ctx: 生命周期组装的流水线上下文。
        """
        # 先由 Stage 保存 ctx；两个子阶段也注入同一个上下文，不另建管理器。
        await super().initialize(ctx)
        # 【第四次调整】Agent 请求子阶段在初始化时选择内置实现或第三方离线演示。
        self.star_request_sub_stage = StarRequestSubStage()
        self.agent_sub_stage = AgentRequestSubStage()
        await self.star_request_sub_stage.initialize(ctx)
        await self.agent_sub_stage.initialize(ctx)

    async def process(self, event: AstrMessageEvent) -> AsyncGenerator[None, None]:
        """选择插件、未知命令或普通聊天路径，并把结果交给下游发送。

        【第四次调整】补充分流伪代码：
            若唤醒阶段留下过滤错误 → 准备错误回复 → yield → 停止
            若有匹配插件 → 逐个消费插件产出
                插件产出 ProviderRequest → 交给 Agent → 每次有回复时 yield
                其他产出 → yield 让调度器处理当前插件结果
            若插件已处理或消息已停止 → 返回
            若是未知命令 → 准备提示 → yield → 返回
            使用普通文本构造 ProviderRequest → 交给 Agent → 有回复时 yield

        Args:
            event: 已经经过唤醒匹配的事件。

        Yields:
            不携带数据的控制信号，通知调度器执行装饰与发送；回复数据位于 event.result。
        """
        logger.debug("[processStage_check] Received event:\n%s", event)
        # 【第三次调整】新增过滤错误回复分支，发送完成后停止本条事件继续传播。
        if error := event.get_extra("filter_error"):
            event.set_result(event.plain_result(error))
            try:
                yield
            finally:
                event.clear_result()
                event.stop_event()
            return
        # 路径一：如果已经匹配了handler, 那么先执行已匹配的插件处理器(handler)，是否继续默认聊天由下方的处理状态决定。
        if event.get_extra("activated_handlers"):
            # aclosing 能够确保异步生成器在 break 的时候也能使用 finally 正常关闭
            # 下面这两行是标准写法， output 是个异步上下文管理器， 对它for循环就对了
            async with aclosing(self.star_request_sub_stage.process(event)) as output:
                async for response in output:
                    # 【第二阶段新增】插件产出的是模型请求数据，不是文本回复，需要先交给 Agent 准备结果。
                    if isinstance(response, ProviderRequest):
                        event.set_extra("provider_request", response)
                        async with aclosing(  # 使用 aclosing来使用异步生成器
                            self.agent_sub_stage.process(
                                event
                            )  # 如果产生了模型调用， 在这里处理
                            # 好处是， 让 # 路径一 这块代码就解决了AdapterMessageEvent时机的所有handler
                            # 更模块化了，边界清晰
                        ) as agent:
                            # Agent 子阶段已把回复放入 event.result；本层再 yield，把控制权交到调度器的装饰与发送阶段。
                            async for _ in agent:
                                yield
                        if event.is_stopped():
                            return
                    else:
                        yield
            # 【第三次调整】如果插件没产生结果或者模型调用， 才继续往下走
            if event.is_stopped() or event.get_extra("plugin_handled", False):
                return
        # 路径二：没有匹配的斜杠命令就提示用法，不把未知命令加入模型历史。
        if event.message_str.startswith("/"):
            event.set_result(event.plain_result("未知命令，输入 /help 查看帮助。"))
            # 生成器中遇到 yield 会正常返回，但是用 return 会
            yield  # 先把提示交给下游，再结束当前生成器。
            return
        # The default Agent path needs text. Plugins can request a model explicitly.
        if not event.message_str:
            return
        # 路径三：【第二阶段调整】普通聊天也包装成 ProviderRequest，与插件请求共用同一个 Agent 入口。
        event.set_extra("provider_request", ProviderRequest(prompt=event.message_str)) # 把providerrequest挂载事件对象身上了
        async with aclosing(self.agent_sub_stage.process(event)) as output:  # AgentSubStage的process返回的是一个异步生成器
            async for _ in output:
                # The scheduler sends this reply before requesting the next one.
                yield
