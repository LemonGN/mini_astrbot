"""组装小项目的各层，并用同一个异步队列连接消息生产端和消费端。

平台负责生产事件，事件总线负责消费事件，流水线负责处理事件。
插件与 Agent 是流水线调用的两条处理路径；Provider 由 Agent 调用。


PipelineScheduler
│
├── WakingCheckStage：检查输入、匹配命令
│
├── ProcessStage
│   ├── 命令消息 → 执行插件
│   └── 普通消息 → 调用 ToolLoopAgentRunner
│                  └── 请求模型 → 执行工具 → 再请求模型
│
├── ResultDecorateStage：装饰回复
│
└── RespondStage：发送回复



"""

import asyncio

from .agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from .config import AstrBotConfig
from .conversation_mgr import ConversationManager
from .event_bus import EventBus
from .pipeline.context import PipelineContext
from .pipeline.scheduler import PipelineScheduler
from .platform.astr_message_event import AstrMessageEvent
from .platform.manager import PlatformManager
from .provider.manager import ProviderManager
from .star.context import Context
from .star.star_manager import PluginManager


class AstrBotCoreLifecycle:
    """持有贯穿应用生命周期的组件，明确它们的创建顺序和依赖关系。"""

    async def initialize(self, config: AstrBotConfig) -> None:
        """先准备共享服务，再组装流水线、事件总线和终端平台。

        Args:
            config: 运行配置，包含模型来源、机器人名称及 Agent 步数上限。
        """
        print("[startup] Initializing configuration and managers.")
        self.config = config

        # 平台和总线必须引用同一个队列；None 是结束标记，不代表一条空消息。
        self.event_queue: asyncio.Queue[AstrMessageEvent | None] = asyncio.Queue()
        self.conversation_manager = ConversationManager()

        # Provider 先就绪，再交给 Agent 使用；初始化失败会由 InitialLoader 清理。
        self.provider_manager = ProviderManager(self.config)
        await self.provider_manager.initialize()

        # 插件 Context 仅暴露插件需要的服务，这里是共享的会话管理器。
        self.plugin_manager = PluginManager(Context(self.conversation_manager))
        await self.plugin_manager.reload()
        
        runner = ToolLoopAgentRunner(self.provider_manager.get_provider())

        # 流水线 Context 汇集各阶段的依赖，无须让阶段自行创建新的管理器。
        context = PipelineContext(
            self.config, self.plugin_manager, self.conversation_manager, runner
        )
        self.scheduler = PipelineScheduler(context)

        # 总线拿到处理器，平台拿到队列；平台因此不必了解插件或模型的细节。
        self.event_bus = EventBus(self.event_queue, self.scheduler)
        self.platform_manager = PlatformManager(self.event_queue)
        await self.platform_manager.initialize()

    async def start(self, demo: bool = False) -> None:
        """启动事件总线任务，同时运行终端输入流程，并在结束时回收任务。

        Args:
            demo: 是否让终端适配器重放内置对话样例。
        """
        # create_task 将总线协程交给事件循环调度，不会在此等待它永久运行结束。
        dispatch_task = asyncio.create_task(self.event_bus.dispatch())  #立即启动异步任务
        try:
            # 平台提交一条事件后等待 completed，总线此时获得机会处理该事件。
            await self.platform_manager.run(demo=demo)
            # 平台退出时会提交 None；等待总线消费结束标记，完成正常收尾。
            await dispatch_task
        finally:
            # 异常退出也要取消并等待后台任务，避免遗留任务或未取出的取消异常。
            dispatch_task.cancel()
            await asyncio.gather(dispatch_task, return_exceptions=True)
            print("[shutdown] Event bus stopped.")
