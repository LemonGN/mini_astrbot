"""使用 Mini 公共接口移植 Hello World，演示独立插件的一次完整执行。

PluginManager 扫描此目录并导入模块后，创建 MyPlugin 并等待 initialize。
用户发送 /helloworld 时，流水线匹配命令、迭代异步生成器，并统一装饰和发送回复。
这里使用 astrbot_mini.api，不依赖大项目的 astrbot 包。
"""

# 【第二阶段调整】插件写法不变，产出的结果现在由 StarRequestSubStage 接收，再交给外层调度器。
# 三次 yield 用于观察暂停和恢复；发送三条回复并不需要插件自己调用 send。
import asyncio
from collections.abc import AsyncGenerator

from astrbot_mini.api import logger
from astrbot_mini.api.event import AstrMessageEvent, MessageEventResult, filter
from astrbot_mini.api.star import Context, Star, register


# 类装饰器记录插件信息；导入模块时执行它，不代表此时已经收到用户消息。
@register("helloworld", "YourName", "一个简单的 Hello World 插件", "1.0.0")
class MyPlugin(Star):
    """展示类注册、生命周期钩子和通过 yield 产出回复的命令方法。"""

    def __init__(self, context: Context) -> None:
        """接收插件管理器传入的上下文，交由 Star 基类保存。

        Args:
            context: 当前应用共享的会话管理器和命令列表等插件服务。
        """
        # 调用基类后即可通过 self.context 访问服务；构造函数本身不能 await。
        super().__init__(context)

    async def initialize(self) -> None:
        """在当前实例创建后由管理器等待执行，本例只记录初始化日志。

        真正的插件可以在这里准备需要 await 的资源；此钩子不会在每条消息时执行。
        """
        logger.info("HelloWorld initialized.")

    # 方法装饰器建立命令名标记，PluginManager 会将它收集为绑定到当前实例的方法。
    @filter.command("helloworld")
    async def helloworld(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """产出问候结果，交给后续流水线阶段添加机器人名称并发送。

        async def 中包含 yield，因此调用此方法得到异步生成器，而不是普通协程。
        【第二阶段调整】StarRequestSubStage 使用 async for 读取数据，ProcessStage 再暂停让调度器发送。

        Args:
            event: 当前命令事件，提供发送者信息、原始文本和简化消息链。

        Yields:
            包含发送者名称和完整命令文本的纯文本回复结果。
        """
        user_name = event.get_sender_name()
        # message_str 保留整条输入，例如 /helloworld 你好，而不只是命令后面的参数。
        message_str = event.message_str
        # Mini 把消息链简化为纯文本列表；这里仅用它演示插件如何读取消息内容。
        message_chain = event.get_messages()
        logger.info(
            "HelloWorld received a message chain with %d item(s).", len(message_chain)
        )
        # plain_result 只创建结果对象，yield 将它交回框架，不会在插件里直接打印回复。
        # yield 先交出第一条数据；下游发送完成后才恢复到 sleep，再继续第二、第三条。
        # 因此等待时间属于同一条事件的插件执行过程，completed 要等三条都处理完才置位。
        # 注意： 插件里，还是直接通过 yield 返回结果的， 结果类型是 MessageEventResult/ ProviderRequest
        # （这两个类型可以同时混着用也没问题， 例如可以先调用模型， 然后从event里拿到回复再决定下一步）
        # （那么， 是不是也可以调用astrbot上已安装的工具？ ）
        # 对于前者，在StarRequestSubStage中装进result里边
        # 对于后者，在StarRequestSubStage中继续yield出去， 到ProcessStage中，交给AgentRequestSubStage请求到结果，再装进result里边
        yield event.plain_result(f"Hello, {user_name}, 你发了 {message_str}!（第一次）")
        await asyncio.sleep(0.5)
        yield event.plain_result(f"Hello, {user_name}, 你发了 {message_str}!（第二次）")
        await asyncio.sleep(0.5)
        yield event.plain_result(f"Hello, {user_name}, 你发了 {message_str}! (第三次)")

    async def terminate(self) -> None:
        """由插件管理器在卸载或退出时等待执行，本例只记录销毁日志。

        如果 initialize 创建了插件专属资源，应在此处与之配对释放。
        """
        logger.info("HelloWorld terminated.")
