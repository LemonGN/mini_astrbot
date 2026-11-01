# Mini AstrBot 核心类图

本图对应当前 `mini_astrbot` 的实现。先看总图，再看局部图；新增的 Flask 适配器及线程交接见第 5 节。同名类在不同图中重复出现，是为了展示不同关系，不表示创建了多份实例。

项目类的成员按当前源码完整列出，包括持有的对象、容器和状态；方法仍只保留关键接口，省略构造函数和次要方法。标准库类只展示本项目用到的接口。`+` 表示对外接口，`-` 表示内部成员；Python 的下划线成员是约定上的内部实现，并非语言强制私有。方法名保留源码写法，省略 `async` 和返回类型；涉及 `yield` 的方法另在图下注明。

为方便逐图阅读，同一个类在所有图中列出相同的成员。子类也显式列出继承的成员，例如 `TerminalAdapter.event_queue`、各阶段的 `ctx` 和插件的 `context`；这些引用由父类定义，并不是子类又创建了一份。`message_str`、`unified_msg_origin` 和 `handler_full_name` 是计算属性。`Optional~T~` 表示成员可以为 `None`，`list~T~` 表示保存 T 对象的列表。

## 箭头怎么读

| 图中符号 | UML 含义 | 阅读方式 |
| --- | --- | --- |
| `A *-- B` | 组合 | A 创建并管理 B 的实例或生命周期；实心菱形在 A 一侧 |
| `A --> B` | 单向关联 | A 持有 B 的引用；B 可以同时被其他对象引用 |
| `A ..> B` | 依赖 | A 创建、调用或临时使用 B，不一定保存为自己的成员 |
| `A <|-- B` | 泛化／继承 | B 继承 A；空心三角指向父类 A |
| `"1"`、`"0..1"`、`"0..*"` | 多重性 | 分别表示一个、零或一个、零到多个 |

组合在这里表达应用层的管理职责，不表示 Python 会在删除一个对象时立即销毁其他对象。所有箭头后面都附有具体关系说明。**类图表达结构关系，不表达严格的调用先后顺序。**

## 1. 总图：谁组装系统，谁持有共享服务

```mermaid
classDiagram
    direction TB

    class InitialLoader {
        +start(demo, provider_name, platform_name, web_port)
    }
    class AstrBotCoreLifecycle {
        +config : AstrBotConfig
        +event_queue : Queue
        +conversation_manager : ConversationManager
        +provider_manager : ProviderManager
        +plugin_manager : PluginManager
        +scheduler : PipelineScheduler
        +event_bus : EventBus
        +platform_manager : PlatformManager
        -_tasks : list~Task~
        -_stopped : bool
        +initialize(config)
        +start(demo)
        +stop()
    }
    class AstrBotConfig {
        +bot_name : str
        +provider_name : str
        +max_agent_steps : int
        +deepseek_api_key : str
        +deepseek_model : str
        +deepseek_base_url : str
        +system_prompt : str
        +platform_name : str
        +web_port : int
    }
    class EventQueue {
        <<library>>
        +put_nowait(event)
        +get()
        +task_done()
    }
    class PlatformManager {
        +event_queue : Queue
        +config : AstrBotConfig
        +adapter : Platform
        +initialize()
        +run(demo)
    }
    class EventBus {
        +event_queue : Queue
        +scheduler : PipelineScheduler
        -_pending_tasks : dict
        -_session_locks : dict
        +dispatch()
        -_execute(event, lock)
        -_on_task_done(task)
    }
    class PipelineScheduler {
        +ctx : PipelineContext
        +stages : list~Stage~
        +initialize()
        +execute(event, from_stage)
    }
    class PipelineContext {
        +config : AstrBotConfig
        +plugin_manager : PluginManager
        +conversation_manager : ConversationManager
        +agent_runner : ToolLoopAgentRunner
    }
    class PluginManager {
        +context : Context
        +plugins : list~Star~
        +star_handlers : list~StarHandlerMetadata~
        +handlers : dict
        +reload()
        +terminate()
    }
    class ConversationManager {
        +histories : dict
        +get_history(session_id)
        +save_history(session_id, messages)
        +clear(session_id)
    }
    class ProviderManager {
        +config : AstrBotConfig
        +provider : Optional~Provider~
        +initialize()
        +get_provider()
        +terminate()
    }
    class ToolLoopAgentRunner {
        +provider : Provider
        +tools : dict
        +run(messages, max_steps)
    }
    class Provider {
        <<abstract>>
        +text_chat(messages, tools)
        +close()
    }

    InitialLoader ..> AstrBotCoreLifecycle : 创建局部实例并调用初始化、启动、停止
    AstrBotCoreLifecycle --> AstrBotConfig : config 保存传入配置
    AstrBotCoreLifecycle *-- "1" EventQueue : event_queue 创建应用共享队列
    AstrBotCoreLifecycle *-- PlatformManager : platform_manager 创建并管理平台入口
    AstrBotCoreLifecycle *-- EventBus : event_bus 创建并监管分发任务
    AstrBotCoreLifecycle *-- PipelineScheduler : scheduler 创建并初始化流水线
    AstrBotCoreLifecycle *-- PluginManager : plugin_manager 创建并在退出时清理插件
    AstrBotCoreLifecycle *-- ConversationManager : conversation_manager 创建应用共享的历史服务
    AstrBotCoreLifecycle *-- ProviderManager : provider_manager 创建并在退出时关闭模型服务
    AstrBotCoreLifecycle ..> ToolLoopAgentRunner : 创建后注入 PipelineContext
    PlatformManager --> EventQueue : 持有 event_queue 并传给适配器入队
    EventBus --> EventQueue : 持有同一个 event_queue 并消费事件
    EventBus --> PipelineScheduler : 持有 scheduler 并调用 execute
    PipelineScheduler --> PipelineContext : 持有 ctx 共享服务引用
    PipelineContext --> AstrBotConfig : 引用同一份配置
    PipelineContext --> PluginManager : 引用同一个插件管理器
    PipelineContext --> ConversationManager : 引用同一个会话管理器
    PipelineContext --> ToolLoopAgentRunner : 持有共享 Agent 执行器
    ProviderManager *-- "0..1" Provider : provider 创建并关闭所选实现
    ToolLoopAgentRunner --> Provider : provider 引用管理器提供的同一个实例
```

读图重点：

- `AstrBotCoreLifecycle` 的七条组合边分别对应 `event_queue`、`platform_manager`、`event_bus`、`scheduler`、`plugin_manager`、`conversation_manager`、`provider_manager`。它还保存配置 `config`、任务列表 `_tasks` 和停止状态 `_stopped`。
- `InitialLoader` 中的 `lifecycle`，以及生命周期初始化中的 `runner`、`context`，都是局部变量，不额外画成这些类的成员；`runner` 最终由 `PipelineContext.agent_runner` 持有。
- `EventQueue` 是标准库 `asyncio.Queue` 的图中别名，不是项目新增的类。`PlatformManager` 与 `EventBus` 没有直接持有对方，它们通过同一个队列协作，平台入队，总线出队。
- 两个 Context 都是服务引用的集合。把服务传入 Context，不会复制服务实例。
- `ProviderManager` 管理 Provider，`ToolLoopAgentRunner` 使用 Provider；它们都没有继承 Provider。

源码入口：[core_lifecycle.py](astrbot_mini/core/core_lifecycle.py)、[event_bus.py](astrbot_mini/core/event_bus.py)、[pipeline/context.py](astrbot_mini/core/pipeline/context.py)。

## 2. 平台、事件与流水线：一条消息由谁携带、处理和发送

```mermaid
classDiagram
    direction TB

    class PlatformManager {
        +event_queue : Queue
        +config : AstrBotConfig
        +adapter : Platform
        +run(demo)
    }
    class Platform {
        +event_queue : Queue
        +commit_event(event)
    }
    class TerminalAdapter {
        +event_queue : Queue
        +run(demo)
    }
    class AstrBotMessage {
        +message_str : str
        +sender_id : str
        +session_id : str
    }
    class AstrMessageEvent {
        +message_obj : AstrBotMessage
        +platform_id : str
        +result : Optional~MessageEventResult~
        +stopped : bool
        +error : Optional~str~
        +completed : Event
        +extras : dict
        +message_str : str
        +unified_msg_origin : str
        +request_llm(prompt) ProviderRequest
        +set_result(result)
        +clear_result()
        +set_extra(key, value)
        +get_extra(key, default)
        +stop_event()
        +send(result)
    }
    class TerminalMessageEvent {
        +message_obj : AstrBotMessage
        +platform_id : str
        +result : Optional~MessageEventResult~
        +stopped : bool
        +error : Optional~str~
        +completed : Event
        +extras : dict
        +message_str : str
        +unified_msg_origin : str
        +send(result)
    }
    class MessageEventResult {
        +text : str
    }
    class PipelineScheduler {
        +ctx : PipelineContext
        +stages : list~Stage~
        +execute(event, from_stage)
    }
    class Stage {
        <<abstract>>
        +ctx : PipelineContext
        +initialize(ctx)
        +process(event)
    }
    class WakingCheckStage {
        +ctx : PipelineContext
        +process(event)
    }
    class ProcessStage {
        +ctx : PipelineContext
        +star_request_sub_stage : StarRequestSubStage
        +agent_sub_stage : AgentRequestSubStage
        +initialize(ctx)
        +process(event)
    }
    class ResultDecorateStage {
        +ctx : PipelineContext
        +process(event)
    }
    class RespondStage {
        +ctx : PipelineContext
        +process(event)
    }

    PlatformManager *-- "0..1" TerminalAdapter : terminal 模式创建并运行终端适配器
    Platform <|-- TerminalAdapter : 继承入队接口和队列引用
    TerminalAdapter ..> AstrBotMessage : 将输入规范化为消息数据
    TerminalAdapter ..> TerminalMessageEvent : 创建事件并等待 completed
    AstrMessageEvent <|-- TerminalMessageEvent : 继承事件状态并重写 send
    AstrMessageEvent --> "1" AstrBotMessage : message_obj 引用收到的消息
    AstrMessageEvent --> "0..1" MessageEventResult : result 引用当前待发送回复
    PipelineScheduler *-- "4" Stage : stages 保存四个顶层阶段并按顺序驱动
    Stage <|-- WakingCheckStage : 继承阶段接口并实现唤醒与匹配
    Stage <|-- ProcessStage : 继承阶段接口并实现处理分流
    Stage <|-- ResultDecorateStage : 继承阶段接口并实现回复装饰
    Stage <|-- RespondStage : 继承阶段接口并实现发送
    Stage ..> AstrMessageEvent : process 接收并修改同一条事件
    WakingCheckStage ..> AstrMessageEvent : 在 extras 写入 activated_handlers
    ResultDecorateStage ..> MessageEventResult : 为 text 添加机器人名称
    RespondStage ..> AstrMessageEvent : 调用事件的 send 交给具体平台
```

这张图中最容易混淆的三点：

1. `AstrBotMessage` 是收到的消息数据，`AstrMessageEvent` 引用它并增加处理状态，二者没有继承关系。
2. `unified_msg_origin` 是计算得到的属性；`completed` 表示整条事件处理完成，`stopped` 表示停止继续传播。
3. `set_result()` 只是准备回复。`RespondStage` 调用 `send()` 后，才由 `TerminalMessageEvent` 实际打印到终端。

顶层执行顺序由 `STAGES_ORDER` 决定：`WakingCheckStage → ProcessStage → ResultDecorateStage → RespondStage`。这些阶段之间没有“前一个持有后一个”的成员关系，所以不使用关联箭头表示这个顺序。`ProcessStage.process()` 是异步生成器，每次 `yield` 都由调度器执行一次下游，再回来继续。

源码入口：[astr_message_event.py](astrbot_mini/core/platform/astr_message_event.py)、[scheduler.py](astrbot_mini/core/pipeline/scheduler.py)、[stage_order.py](astrbot_mini/core/pipeline/stage_order.py)。

## 3. 插件与子阶段：声明、匹配、调用怎样分开

```mermaid
classDiagram
    direction TB

    class PluginManager {
        +context : Context
        +plugins : list~Star~
        +star_handlers : list~StarHandlerMetadata~
        +handlers : dict
        +reload()
        +terminate()
    }
    class Context {
        +conversation_manager : ConversationManager
        +commands : list~str~
    }
    class Star {
        +context : Context
        +plugin_metadata : dict
        +initialize()
        +terminate()
    }
    class Main {
        +context : Context
        +plugin_metadata : dict
        +help(event)
        +sid(event)
        +reset(event)
        +ask(event)
    }
    class MyPlugin {
        +context : Context
        +plugin_metadata : dict
        +initialize()
        +helloworld(event)
        +terminate()
    }
    class StarHandlerMetadata {
        +handler : Callable
        +event_filters : list~HandlerFilter~
        +handler_name : str
        +event_type : EventType
        +handler_full_name : str
    }
    class HandlerFilter {
        <<abstract>>
        +filter(event, cfg) bool
    }
    class CommandFilter {
        +command_name : str
        +filter(event, cfg) bool
    }
    class WakingCheckStage {
        +ctx : PipelineContext
        +process(event)
    }
    class Stage {
        <<abstract>>
        +ctx : PipelineContext
        +initialize(ctx)
        +process(event)
    }
    class ProcessStage {
        +ctx : PipelineContext
        +star_request_sub_stage : StarRequestSubStage
        +agent_sub_stage : AgentRequestSubStage
        +process(event)
    }
    class StarRequestSubStage {
        +ctx : PipelineContext
        +process(event)
    }
    class AgentRequestSubStage {
        +ctx : PipelineContext
        +process(event)
    }
    class ProviderRequest {
        +prompt : str
    }

    PluginManager --> Context : context 保存并向插件注入共享 Context
    PluginManager *-- "0..*" Star : plugins 保存实例并负责初始化与逆序清理
    PluginManager *-- "0..*" StarHandlerMetadata : star_handlers 保存绑定方法和过滤条件
    Star --> Context : 通过 context 使用框架服务
    Star <|-- Main : 内置命令插件继承 Star
    Star <|-- MyPlugin : Hello World 插件继承 Star
    StarHandlerMetadata --> Star : handler 的 __self__ 引用具体插件实例
    StarHandlerMetadata --> "1..*" HandlerFilter : event_filters 引用声明时附加的过滤条件
    HandlerFilter <|-- CommandFilter : 实现命令首词匹配
    WakingCheckStage ..> StarHandlerMetadata : 检查过滤条件后写入事件 extras
    WakingCheckStage ..> HandlerFilter : 调用 filter 判断是否激活
    Stage <|-- StarRequestSubStage : 继承上下文与阶段接口
    Stage <|-- AgentRequestSubStage : 继承上下文与阶段接口
    ProcessStage *-- "1" StarRequestSubStage : star_request_sub_stage 创建并委托插件调用
    ProcessStage *-- "1" AgentRequestSubStage : agent_sub_stage 创建并委托模型请求
    StarRequestSubStage ..> StarHandlerMetadata : 读取 handler 并调用绑定方法
    Main ..> ProviderRequest : ask 方法创建并 yield 模型请求
    ProcessStage ..> ProviderRequest : 识别插件请求或为普通聊天创建请求
    AgentRequestSubStage ..> ProviderRequest : 从 extras 读取 prompt
```

`Context.conversation_manager` 引用的就是总图中那一个 `ConversationManager`。这里的 `Main` 指内置命令插件，`MyPlugin` 指 `data/plugins/helloworld/main.py` 中的插件类。

- `@command(...)` 是函数装饰器，不是类；它给函数附加 `CommandFilter` 等元数据。
- `PluginManager.reload()` 从实例上取得绑定方法，再把方法与过滤器放入 `StarHandlerMetadata`。绑定方法已经包含 `self`，执行时只需要传入 `event`。
- `WakingCheckStage` 负责选中处理器；`StarRequestSubStage` 才实际调用它。
- `Main.ask()` 产出 `ProviderRequest`，`MyPlugin.helloworld()` 产出 `MessageEventResult`。`ProcessStage` 根据产出类型决定是否进入 Agent 子阶段。
- 两个子阶段都继承 `Stage`，但**不在顶层 `scheduler.stages` 中**，它们由 `ProcessStage` 持有和驱动。两个子阶段的 `process()` 也都是异步生成器。

源码入口：[star_manager.py](astrbot_mini/core/star/star_manager.py)、[star_handler.py](astrbot_mini/core/star/star_handler.py)、[process_stage/stage.py](astrbot_mini/core/pipeline/process_stage/stage.py)。

## 4. Agent、Provider 与工具：谁请求模型，谁执行工具

```mermaid
classDiagram
    direction TB

    class AgentRequestSubStage {
        +ctx : PipelineContext
        +process(event)
    }
    class PipelineContext {
        +config : AstrBotConfig
        +plugin_manager : PluginManager
        +conversation_manager : ConversationManager
        +agent_runner : ToolLoopAgentRunner
    }
    class ConversationManager {
        +histories : dict
        +get_history(session_id)
        +save_history(session_id, messages)
        +clear(session_id)
    }
    class ToolLoopAgentRunner {
        +provider : Provider
        +tools : dict
        +run(messages, max_steps) LLMResponse
    }
    class Provider {
        <<abstract>>
        +text_chat(messages, tools) LLMResponse
        +close()
    }
    class DeepSeekProvider {
        +config : AstrBotConfig
        +client : AsyncOpenAI
        +text_chat(messages, tools) LLMResponse
        +close()
    }
    class MockProvider {
        +text_chat(messages, tools) LLMResponse
    }
    class LLMResponse {
        +completion_text : str
        +tool_calls : list~ToolCall~
        +reasoning_content : Optional~str~
    }
    class ToolCall {
        +id : str
        +name : str
        +arguments : dict
    }
    class FunctionTool {
        +name : str
        +description : str
        +parameters : dict
        +handler : Callable
        +to_openai_tool() dict
    }

    AgentRequestSubStage --> PipelineContext : 通过继承的 ctx 访问共享服务
    PipelineContext --> ConversationManager : 持有历史管理器引用
    PipelineContext --> ToolLoopAgentRunner : 持有执行器引用
    AgentRequestSubStage ..> ConversationManager : 读取历史副本并在 Agent 成功后保存
    AgentRequestSubStage ..> ToolLoopAgentRunner : 调用 run 得到最终回复
    ToolLoopAgentRunner --> Provider : 持有并调用统一模型接口
    Provider <|-- DeepSeekProvider : 通过 SDK 实现真实模型请求
    Provider <|-- MockProvider : 通过规则实现离线响应
    Provider ..> LLMResponse : 返回统一响应数据
    LLMResponse --> "0..*" ToolCall : tool_calls 保存本轮所有工具请求
    ToolLoopAgentRunner ..> LLMResponse : 检查文本和工具调用以推动循环
    ToolLoopAgentRunner --> "0..*" FunctionTool : tools 按名称保存可用工具
    ToolLoopAgentRunner ..> ToolCall : 按 name 查工具并传入 arguments
    Provider ..> FunctionTool : 使用工具定义且不执行 handler
```

这里有两种不同的“请求”：

| 数据类 | 谁产生 | 谁消费 | 含义 |
| --- | --- | --- | --- |
| `ProviderRequest` | 插件或 `ProcessStage` | `AgentRequestSubStage` | 框架准备交给 Agent 的用户提示 |
| `ToolCall` | Provider 将模型响应转换后产生 | `ToolLoopAgentRunner` | 模型要求宿主执行的某个工具 |

`FunctionTool` 则是宿主事先提供的**工具定义与实现**：`parameters` 描述参数结构，`handler` 指向异步函数。默认 `CALCULATE_TOOL` 是一个 `FunctionTool` 实例，绑定到 `core/tools/calculate.py` 中的 `calculate()` 函数；它们都不是新的类，所以没有额外画成类框。

会话历史保存在 `ConversationManager`，本轮工作消息列表是 `run(messages, ...)` 的参数，不是 Runner 的持久成员。Runner 负责“模型 → 工具 → 模型”循环，Provider 负责模型通信和响应转换。

源码入口：[agent_request.py](astrbot_mini/core/pipeline/process_stage/method/agent_request.py)、[tool_loop_agent_runner.py](astrbot_mini/core/agent/runners/tool_loop_agent_runner.py)、[provider/entities.py](astrbot_mini/core/provider/entities.py)、[agent/tool.py](astrbot_mini/core/agent/tool.py)。

## 建议的读图顺序

先用总图区分“创建组件”和“引用服务”，再用第二张图区分“消息数据”“事件状态”和“待发送结果”。随后跟踪 `/sid` 看插件匹配与执行，跟踪 `/ask calc 12 + 30` 看插件怎样进入 Agent 与工具循环。配套的逐步阅读说明见 [README_ARCHITECTURE.md](README_ARCHITECTURE.md)。

在支持 Mermaid 的 Markdown 预览中打开本文件即可查看图形；若编辑器没有渲染图形，需要启用 Mermaid 预览支持。

## 5. Flask 网页适配器：HTTP 线程与共享事件循环

```mermaid
classDiagram
    class Platform {
        +event_queue : Queue
        +commit_event(event)
    }
    class PlatformManager {
        +event_queue : Queue
        +config : AstrBotConfig
        +adapter : Platform
        +initialize()
        +run(demo)
    }
    class WebAdapter {
        +event_queue : Queue
        +port : int
        +ready : Event
        +app : Flask
        -_loop : Optional~AbstractEventLoop~
        -_closing : bool
        -_request_ids : set
        -_updates : dict
        -_update_lock : Lock
        -_completion_tasks : set~Task~
        +index()
        +receive()
        +updates()
        +submit(client_id, request_id, session_id, text)
        +notify_completion(event)
        +run(demo)
    }
    class AstrMessageEvent {
        +message_obj : AstrBotMessage
        +platform_id : str
        +result : Optional~MessageEventResult~
        +stopped : bool
        +error : Optional~str~
        +completed : Event
        +extras : dict
        +message_str : str
        +unified_msg_origin : str
        +set_result(result)
        +clear_result()
        +set_extra(key, value)
        +get_extra(key, default)
        +stop_event()
        +send(result)
    }
    class WebMessageEvent {
        +message_obj : AstrBotMessage
        +platform_id : str
        +result : Optional~MessageEventResult~
        +stopped : bool
        +error : Optional~str~
        +completed : Event
        +extras : dict
        +message_str : str
        +unified_msg_origin : str
        +request_id : str
        +updates : list
        +update_lock : Lock
        +submitted_at : float
        +publish(kind, text)
        +send(result)
    }
    class Flask {
        <<library>>
    }
    Platform <|-- WebAdapter : 继承共享队列与事件提交接口
    PlatformManager *-- "0..1" WebAdapter : web 模式创建并运行网页适配器
    WebAdapter *-- Flask : app 保存路由与静态资源配置
    WebAdapter ..> WebMessageEvent : submit 在主事件循环中创建事件
    AstrMessageEvent <|-- WebMessageEvent : 继承处理状态并重写发送方式
```

`PlatformManager` 每次选择一个适配器：终端或网页。`WebAdapter.run()` 中的 HTTP server 和 thread 为局部变量，由该方法启动并在 `finally` 中回收。Flask 请求运行在 HTTP 线程；`receive()` 用 `asyncio.run_coroutine_threadsafe()` 把 `submit()` 交回原有主事件循环，不在 HTTP 线程直接操作异步队列。

`WebMessageEvent.publish()` 在入队、每条回复和处理完成时向浏览器更新列表追加通知。这里的 `threading.Lock` 只保护 HTTP 线程与事件循环之间的更新列表；总线中的 `asyncio.Lock` 按会话控制整条消息的执行顺序，两种锁用途不同。

浏览器通过 `/api/updates` 的游标增量读取通知，不占用消息执行任务。网页会话仍经过同一个 EventBus 和四阶段流水线，插件、Agent、历史管理器与工具执行器均复用原有实现。

源码入口：[web_adapter.py](astrbot_mini/core/platform/sources/web/web_adapter.py)、[web_event.py](astrbot_mini/core/platform/sources/web/web_event.py)。
