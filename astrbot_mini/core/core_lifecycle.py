"""系统装配入口：创建组件、连接共享引用，并管理运行任务和退出顺序。

阅读本文件时先区分三件事：创建普通对象、await 异步初始化、create_task 启动任务。
同一个 event_queue 连接平台与总线，同一个 ConversationManager 同时供插件和 Agent 使用。
【第二阶段调整】流水线新增异步初始化；平台与总线任务一起受监管。
【第二阶段新增】_tasks、_stopped 和 stop() 将任务回收与组件清理集中在本类。


注意： 在这里， 插件上下文叫 Context，流水线上下文叫 PipelineContext
    他们不是父子关系， 只是名字不对称，起得不好。 他们是对各种管理器、配置的打包
    进而方便传参（只需要传一个context， 而不是传一堆管理器、配置对象什么的）


done, pending = await asyncio.wait(
    self._tasks,
    return_when=asyncio.FIRST_COMPLETED,
)
wait() 返回两个集合：
返回值	内容
done	已经结束的 Task 对象
pending	尚未结束的 Task 对象

这里用 _ 接收第二个集合，表示后续代码不需要使用它。_ 只是普通变量名，不会取消任务。
FIRST_COMPLETED 表示至少一个任务结束就满足等待条件。

Task 任务对象： .done()返回是否结束T/F
任务对象中的异常会被封存， 使用.result()可以在发生异常时抛出异常， 如果没有异常则是 return 的值。


"""

import asyncio
import logging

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

logger = logging.getLogger(__name__)


class AstrBotCoreLifecycle:
    """持有各管理器和共享队列，负责应用级资源的完整生命周期。

    Attributes:
        config: 当前配置，传给 Provider 与流水线使用同一份引用。
        event_queue: 平台和总线共用的消息队列，None 表示输入结束。
        conversation_manager: 插件和 Agent 共用的内存历史管理器。
        provider_manager: 所选模型服务的创建、获取和关闭入口。
        plugin_manager: 插件实例、命令与处理器元数据的管理器。
        scheduler: 已初始化的四阶段流水线。
        event_bus: 消费队列并创建事件执行任务的总线。
        platform_manager: Manager for the selected terminal or web input adapter.
        _tasks: 【第二阶段新增】受本对象监管的平台与总线任务。
        _stopped: 【第二阶段新增】避免重复执行全局清理的标志。
    """

    def __init__(self) -> None:
        """先准备任务容器和清理标志，以兼容后续只完成一部分的初始化。"""
        # 【第二阶段新增】这里保存“已启动的任务”，与下面保存“普通组件对象”的成员不同。
        self._tasks: list[asyncio.Task[None]] = []
        # 重复调用 stop 时只清理一次。标志不是消息的 stopped，它属于整个应用。
        self._stopped = False

    async def initialize(self, config: AstrBotConfig) -> None:
        """先创建共享服务，再初始化插件、流水线和平台。

        Args:
            config: 包含 Provider 选择、机器人名称与 Agent 步数上限的运行配置。
        """
        logger.info("[startup] Initializing configuration and managers.")
        self.config = config
        # 所有生产端和消费端必须共享这个队列。None 是输入结束哨兵，不是空白消息事件。
        self.event_queue: asyncio.Queue[AstrMessageEvent | None] = asyncio.Queue()
        # 只创建一个会话服务，再把它传给插件 Context 与 PipelineContext；传递引用不会复制历史。
        self.conversation_manager = ConversationManager()
        self.provider_manager = ProviderManager(config)
        await self.provider_manager.initialize()
        # Context 面向插件暴露较小的服务集合；插件通过它使用历史服务，不自行创建管理器。
        # 例如 /reset 需要使用插件管理器
        self.plugin_manager = PluginManager(Context(self.conversation_manager))
        await self.plugin_manager.reload()
        # runner 和 context 是本方法的局部变量，最终经 scheduler.ctx 保持可达。
        # Runner 引用 ProviderManager 已创建的同一个 Provider，不再次初始化模型客户端。
        runner = ToolLoopAgentRunner(self.provider_manager.get_provider())
        context = PipelineContext(
            config, self.plugin_manager, self.conversation_manager, runner
        )
        self.scheduler = PipelineScheduler(context)
        # 先完成阶段注册、实例化和 initialize，再允许事件进入流水线。
        await self.scheduler.initialize()
        # 总线拿到队列与处理器，平台只拿到队列；这样平台无须了解插件、Agent 或模型实现。
        self.event_bus = EventBus(self.event_queue, self.scheduler)

        # 先把里边系统运行起来， 再打开入口，让消息进来
        self.platform_manager = PlatformManager(self.event_queue, config)
        await self.platform_manager.initialize()

    async def start(self, demo: bool = False) -> None:
        """【第二阶段调整】共同监管平台任务和总线任务，让异常能够传回入口。

        Args:
            demo: 是否重放固定输入样例。

        Raises:
            RuntimeError: 总线先退出，但终端仍可能等待事件完成。
        """
        # create_task 把协程排入事件循环；不会在这一行等待它运行到结束。
        # 平台与总线可以在异步等待时交错推进，仍运行在同一个事件循环中，不是两个线程。
        # task 可以看做驱动系统运行的马达，提供动力
        # 知识点： 关于“任务对象”
        dispatch_task = asyncio.create_task(self.event_bus.dispatch())  # 总线
        platform_task = asyncio.create_task(
            self.platform_manager.run(demo=demo)
        )  # 平台
        self._tasks = [dispatch_task, platform_task]
        # （新）关注平台和总线这两个任务，等到至少一个任务结束，就让 start() 继续往下执行，检查发生了什么
        # （新）等待任一入口任务结束，便能及时发现总线异常，避免终端永远等待 completed。
        # wait 返回时不会自动取消另一个任务；剩余任务由后续等待或 stop 负责收尾。
        done, pending = await asyncio.wait(
            self._tasks, return_when=asyncio.FIRST_COMPLETED
        )
        for task in done:
            # 取出已完成任务的结果；如果任务失败，这里重新抛出异常，交由 InitialLoader 的 finally 清理。
            task.result()
        if dispatch_task in done and not platform_task.done():  # 异常情况检测
            raise RuntimeError("Event bus stopped before platform input ended.")
        # 正常输入结束时，平台会入队 None；总线收到后等待已提交的消息执行完，再结束自身。
        await dispatch_task

    async def stop(self) -> None:
        """【第二阶段新增】先回收任务，再释放插件和模型资源。

        此方法兼容部分初始化与重复调用；第一阶段的清理分散在启动器与入口衔接层。
        """
        if self._stopped:
            return
        self._stopped = True
        # 先请求取消入口任务，再等待取消真正完成；不能在消息仍使用插件或模型时关闭这些资源。
        for task in self._tasks:
            if not task.done():
                task.cancel()
        # gather 回收所有入口任务的结束状态。总线自身还会回收它创建的每条事件子任务。
        await asyncio.gather(*self._tasks, return_exceptions=True)
        logger.info("[shutdown] Event bus stopped.")
        try:
            # initialize 可能尚未执行到插件或 Provider 的赋值，因此通过 getattr 兼容部分初始化。
            if plugins := getattr(self, "plugin_manager", None):
                await plugins.terminate()
        finally:
            # 嵌套 finally 保证插件销毁失败也不会跳过模型客户端的关闭。
            if manager := getattr(self, "provider_manager", None):
                await manager.terminate()
