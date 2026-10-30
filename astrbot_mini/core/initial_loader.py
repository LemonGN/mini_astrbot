"""启动衔接层：把命令行参数交给核心生命周期，并统一回收插件和模型资源。

阅读顺序为 main.py → 本文件 → core_lifecycle.py。这里不处理单条消息，
只保证先完成组件初始化，再启动持续运行的输入与事件分发流程。
"""

from .config import AstrBotConfig
from .core_lifecycle import AstrBotCoreLifecycle


class InitialLoader:
    """组织整个应用的初始化、运行和退出清理。"""

    async def start(self, demo: bool = False, provider_name: str = "deepseek") -> None:
        """按顺序初始化并运行终端应用，退出或出错时释放已创建的资源。

        Args:
            demo: 为 True 时重放内置对话样例，否则从键盘读取输入。
            provider_name: 本次应用使用的模型来源，支持 deepseek 和 mock。
        """
        lifecycle = AstrBotCoreLifecycle()
        try:
            # 实例化只创建对象；await 才真正执行初始化，包括插件的异步初始化。
            await lifecycle.initialize(AstrBotConfig(provider_name=provider_name))
            await lifecycle.start(demo=demo)
        finally:
            # 初始化可能只完成了一部分，例如客户端已打开，但插件加载失败。
            # getattr 允许清理逻辑同时覆盖“正常退出”和“部分初始化失败”。
            try:
                if plugins := getattr(lifecycle, "plugin_manager", None):
                    await plugins.terminate()
            finally:
                # 嵌套 finally 保证插件销毁即使抛错，模型客户端仍有机会关闭。
                if manager := getattr(lifecycle, "provider_manager", None):
                    await manager.terminate()



"""

建议围绕 “一条消息怎样进入系统、被处理、再发送” 来阅读。先掌握下面这些核心类，再补充数据类和接口细节。
建议顺序	核心类	需要理解的职责
1	[InitialLoader](astrbot_mini/core/initial_loader.py)	安排初始化、运行和退出清理的顺序
2	[AstrBotCoreLifecycle](astrbot_mini/core/core_lifecycle.py)	创建并连接组件，启动和回收任务
3	[TerminalAdapter](astrbot_mini/core/platform/sources/terminal/terminal_adapter.py)	接收输入、创建消息事件、提交队列、等待完成
4	[AstrMessageEvent](astrbot_mini/core/platform/astr_message_event.py)	保存输入、处理器、回复结果、停止标记等状态
5	[EventBus](astrbot_mini/core/event_bus.py)	从队列取事件，交给流水线，通知处理完成
6	[PipelineScheduler](astrbot_mini/core/pipeline/scheduler.py)	按阶段推动处理，处理协程和生成器的执行
7	[Stage 及 四个阶段](strbot/astrbot_mini/core/pipeline/stage_order.py)	唤醒检查 → 执行插件或 Agent → 装饰结果 → 发送
8	[PluginManager](astrbot_mini/core/star/star_manager.py)	发现插件、创建实例、收集命令、初始化和销毁插件
9	[ToolLoopAgentRunner](astrbot_mini/core/agent/runners/tool_loop_agent_runner.py)	推动“模型 → 工具 → 模型”的循环
10	[ProviderManager](astrbot_mini/core/provider/manager.py)	选择、创建和关闭模型服务；具体请求由 Provider 实现
11	[ConversationManager](astrbot_mini/core/conversation_mgr.py)	按会话读取、保存和清空历史


项目中实际存在的继承关系如下，缩进下面的是子类：

Platform                              平台普通基类
└── TerminalAdapter                   终端输入适配器 

Provider                              提供商的抽象基类
├── DeepSeekProvider                  请求真实 DeepSeek API
└── MockProvider                      离线模拟模型响应

AstrMessageEvent                      消息事件普通基类
└── TerminalMessageEvent              覆盖 send()，向终端输出回复

Stage                                 阶段的抽象基类
├── WakingCheckStage                  清理输入、过滤空消息、匹配命令
├── ProcessStage                      执行插件或 Agent
├── ResultDecorateStage               添加机器人名称前缀
└── RespondStage                      调用事件的 send()

Star                                  插件普通基类
├── Main                              内置插件：/help、/sid、/reset
└── MyPlugin                          独立 Hello World 插件

这里有两个容易混淆的地方：
- Manager 与它管理的类之间，是管理关系。 例如 ProviderManager 持有一个 Provider 实例，它没有继承 Provider；PluginManager 也没有继承 Star。
- AstrBotMessage 与 AstrMessageEvent 是包含关系。 事件通过 event.message_obj 保存消息对象，两者没有父子关系。
第二遍阅读时，再重点认识这些承载数据或共享依赖的类：
类	保存什么
AstrBotConfig	模型选择、密钥、名称、Agent 步数等配置
AstrBotMessage	收到的文本、发送者 ID、会话 ID
MessageEventResult	准备发送的回复文本
LLMResponse	模型返回的文本、工具请求、思考字段
ToolCall	一次工具调用的名称、参数和 ID
Context	插件使用的会话管理器和命令列表
PipelineContext	流水线使用的配置、插件管理器、会话管理器和 Agent


Context 和 PipelineContext 之间也没有继承关系。 它们分别为插件和流水线集中保存所需的对象引用。

阅读时可以分三遍跟踪：
1. 输入 /sid：看事件怎样经过队列、总线、流水线和插件，最后打印回复。
2. 输入普通聊天消息：看 ProcessStage 怎样读取历史，再调用 Agent 和 Provider。
3. 输入 calc 12 + 30：看 ToolLoopAgentRunner 怎样执行工具、追加工具结果并再次请求模型。
第一遍最值得反复查看的是 AstrBotCoreLifecycle、AstrMessageEvent、EventBus、PipelineScheduler 和 ProcessStage：它们把整个系统的主线连接起来。


| 类 | 怎样驱动系统 |
|---|---|
| [InitialLoader] | 启动入口：安排初始化、运行和退出清理 |
| [AstrBotCoreLifecycle] | 总体组织者：组装组件，创建事件总线任务，启动平台输入流程 |
| [TerminalAdapter] | 输入驱动：循环读取输入，构造事件并放入队列 |
| [EventBus] | 消息驱动：循环从队列取出事件，交给流水线处理 |
| [PipelineScheduler]  | 流程驱动：推进各个阶段，在插件每次 `yield` 后运行后续阶段 |
| [ToolLoopAgentRunner]  | Agent 内部驱动：反复执行“请求模型 → 执行工具 → 再请求模型” |


"""


