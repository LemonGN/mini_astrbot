# Mini AstrBot 核心类图

用一条消息串起这些类。先看平台、EventBus 和插件共享哪些服务，再看消息怎样进入 Agent，最后区分模型对话、群聊上下文和平台存档。图中沿用源码的类名与方法名，省略启动装配层。需要核对实例的创建位置时，可从 [AstrBotCoreLifecycle.initialize()](astrbot_mini/core/core_lifecycle.py) 进入。

| 想弄清的问题 | 读哪一节 |
| --- | --- |
| 哪些对象会跨消息复用？ | [1 共享服务](#1-共享服务) |
| 消息段、事件和回复有何关系？为什么发送阶段会多次出现？ | [2 消息与流水线](#2-消息与流水线) |
| 命令、监听器和钩子怎么注册、匹配、执行？ | [3 插件与子阶段](#3-插件与子阶段) · [4 过滤器与权限](#4-过滤器与权限) |
| T1、T2、T3 各运行什么？工具调用怎样回到模型？ | [5 内置 Agent 与工具循环](#5-内置-agent-与工具循环) |
| 两个 `Main` 各管什么？`/reset` 清理哪部分历史？ | [6 内置插件与群聊历史](#6-内置插件与群聊历史) |
| WebUI 怎么模拟群聊？执行树由谁记录？ | [7 WebUI 与事件追踪](#7-webui-与事件追踪) |

每张图只展开当前主题涉及的成员，子类可省略继承项。方法省略 `self`、默认值和参数类型。`Optional~T~` 表示可为 `None`，`list~T~` 表示列表。`Stage[T]` 统一写作 `Stage`。`AstrMessageEvent.message_str`、`unified_msg_origin`、`MessageEventResult.text` 和 `StarHandlerMetadata.handler_full_name` 都是属性。

## 图例与同名类

| 图中符号 | 含义 | 阅读方式 |
| --- | --- | --- |
| `A *-- B` | 组合 | A 创建并管理 B 的生命周期，实心菱形在 A 一侧 |
| `A --> B` | 单向关联 | A 保存对 B 的引用，其他对象也可以共享 B |
| `A ..> B` | 依赖 | A 在某个方法中创建、调用或临时使用 B |
| `A <|-- B` | 继承 | B 继承 A，空心三角指向父类 A |
| `0..1` / `0..*` | 多重性 | 零或一个 / 零到多个 |
| `+` / `-` | 可见性 | 公开接口 / 按 Python 命名约定供内部使用的成员 |

箭头表达类之间的关系。要看一次执行的先后、耗时或任务切换，请对照 [事件流学习指南](EVENT_FLOW.md) 和事件追踪插件。下面用图内别名区分同名类。

| 图内标识 | 实际源码 | 用途 |
| --- | --- | --- |
| `RuntimeConfig` | [core/config.py](astrbot_mini/core/config.py) 中的 `AstrBotConfig` | 保存模型、平台、消息策略和群聊配置的数据类 |
| `PluginConfig` | [core/star/config.py](astrbot_mini/core/star/config.py) 中的 `AstrBotConfig` | 继承 `dict`，供单个插件读取和保存配置 |
| `BotMain` | [builtin_stars/astrbot/main.py](astrbot_mini/builtin_stars/astrbot/main.py) 中的 `Main` | 处理空提及、群消息和三个框架钩子 |
| `CommandMain` | [builtin_stars/builtin_commands/main.py](astrbot_mini/builtin_stars/builtin_commands/main.py) 中的 `Main` | 处理 `/help`、`/sid`、`/reset` 和 `/ask` |

## 1. 共享服务

```mermaid
classDiagram
    direction TB

    class RuntimeConfig["AstrBotConfig（运行配置）"] {
        +bot_name : str
        +provider_name : str
        +max_agent_steps : int
        +deepseek_api_key : str
        +deepseek_model : str
        +deepseek_base_url : str
        +system_prompt : str
        +platform_name : str
        +web_port : int
        +admins_id : list~str~
        +session_allowlist : list~str~
        +disabled_sessions : list~str~
        +blocked_keywords : list~str~
        +rate_limit_count : int
        +rate_limit_seconds : float
        +rate_limit_strategy : str
        +agent_runner_type : str
        +provider_ltm_settings : dict
    }

    class EventQueue["asyncio.Queue"] {
        <<library>>
        +put_nowait(event)
        +get()
        +task_done()
    }

    class PlatformManager {
        +event_queue : Queue
        +config : RuntimeConfig
        +plugin_manager : Optional~PluginManager~
        +adapter : Platform
        +initialize()
        +run()
    }

    class EventBus {
        +event_queue : Queue
        +scheduler : PipelineScheduler
        -_pending_tasks : dict
        +dispatch()
        -_on_task_done(task)
    }

    class PipelineScheduler {
        +ctx : PipelineContext
        +stages : list~Stage~
        +initialize()
        +execute(event, from_stage)
        -_process_stages(event, from_stage)
    }

    class PipelineContext {
        +config : RuntimeConfig
        +plugin_manager : PluginManager
        +conversation_manager : ConversationManager
        +provider : Provider
        +agent_runtimes : dict
    }

    class PluginManager {
        +context : Context
        +plugins : list~Star~
        +star_handlers : list~StarHandlerMetadata~
        +handlers : dict
        +command_groups : list~CommandGroupFilter~
        +llm_tools : list~FunctionTool~
        +reload()
        +call_event(event_type, args)
        +terminate()
    }

    class Context {
        +conversation_manager : ConversationManager
        +commands : list~str~
        +provider_ltm_settings : dict
        +message_history_manager : PlatformMessageHistoryManager
    }

    class ConversationManager {
        +histories : dict
        +get_history(session_id)
        +save_history(session_id, messages)
        +clear(session_id)
    }

    class ProviderManager {
        +config : RuntimeConfig
        +provider : Optional~Provider~
        +initialize()
        +get_provider()
        +terminate()
    }

    class AstrAgentRuntime {
        -_sessions : dict
        +open_session(umo) MainAgentSession
    }

    class Provider {
        <<abstract>>
        +text_chat(messages, tools) LLMResponse
        +close()
    }

    class PlatformMessageHistoryManager {
        +path : Path
        +insert_message_chain(...)
        +get(platform_id, user_id, page, page_size)
    }

    PlatformManager --> EventQueue : event_queue
    PlatformManager --> RuntimeConfig : config
    PlatformManager --> "0..1" PluginManager : plugin_manager
    EventBus --> EventQueue : event_queue
    EventBus --> PipelineScheduler : scheduler
    PipelineScheduler --> PipelineContext : ctx
    PipelineContext --> RuntimeConfig : config
    PipelineContext --> PluginManager : plugin_manager
    PipelineContext --> ConversationManager : conversation_manager
    PipelineContext --> AstrAgentRuntime : agent_runtimes
    PluginManager --> Context : context
    Context --> ConversationManager : conversation_manager
    Context --> PlatformMessageHistoryManager : message_history_manager
    ProviderManager --> RuntimeConfig : config
    ProviderManager *-- "0..1" Provider : provider
    PipelineContext --> Provider : provider
```

- `EventQueue` 是标准库 `asyncio.Queue`。平台把事件放进队列，`EventBus` 取出事件后创建消息任务。`_pending_tasks` 保存任务与事件的对应关系，消息完成后回调通知等待者。
- `Context` 面向插件，`PipelineContext` 面向流水线。两者共享同一个 `ConversationManager`。插件还可通过 `Context.message_history_manager` 访问群消息存档。`Context.provider_ltm_settings` 引用运行配置中的同一个字典。
- `PipelineContext` 共享 Provider 和内置 `AstrAgentRuntime`。同一个 UMO 复用主会话，锁在会话中。每个回合创建自己的 Runner。
- [cmd_config.json](data/cmd_config.json) 中的消息策略和群聊参数由 [InitialLoader](astrbot_mini/core/initial_loader.py) 加载。`admins_id`、模型密钥等字段另有来源，完整默认值见 [运行配置](astrbot_mini/core/config.py)。

源码入口见 [EventBus](astrbot_mini/core/event_bus.py)、[PipelineContext](astrbot_mini/core/pipeline/context.py)、[Context](astrbot_mini/core/star/context.py) 和 [PlatformManager](astrbot_mini/core/platform/manager.py)。

## 2. 消息与流水线

### 2.1 从平台输入到回复

```mermaid
classDiagram
    direction LR

    class Platform {
        +event_queue : Queue
        +commit_event(event)
    }

    class TerminalAdapter {
        +run()
    }

    class TerminalMessageEvent {
        +send(result)
    }

    class MessageMember {
        +user_id : str
        +nickname : Optional~str~
    }

    class AstrBotMessage {
        +message_str : str
        +sender : MessageMember
        +session_id : str
        +type : MessageType
        +group_id : str
        +self_id : str
        +message : list~BaseMessageComponent~
    }

    class MessageType {
        <<enumeration>>
        +GROUP_MESSAGE
        +FRIEND_MESSAGE
        +OTHER_MESSAGE
    }

    class AstrMessageEvent {
        +message_obj : AstrBotMessage
        +platform_id : str
        +result : Optional~MessageEventResult~
        +stopped : bool
        +error : Optional~str~
        +completed : Event
        +extras : dict
        +role : str
        +stage_trace : list~str~
        +is_at_or_wake_command : bool
        +trace : TraceSpan
        -_has_send_oper : bool
        +call_llm : bool
        +should_call_llm(call_llm)
        +message_str : str
        +unified_msg_origin : str
        +record_stage(name)
        +get_message_str() str
        +get_sender_id() str
        +get_sender_name() str
        +get_group_id() str
        +get_message_type() MessageType
        +get_platform_name() str
        +get_platform_id() str
        +get_self_id() str
        +get_messages() list~BaseMessageComponent~
        +is_private_chat() bool
        +is_admin() bool
        +get_result() Optional~MessageEventResult~
        +chain_result(chain) MessageEventResult
        +plain_result(text) MessageEventResult
        +make_result() MessageEventResult
        +request_llm(prompt, system_prompt, contexts) ProviderRequest
        +set_result(result)
        +clear_result()
        +set_extra(key, value)
        +get_extra(key, default)
        +stop_event()
        +is_stopped() bool
        +send(result)
    }

    class MessageEventResult {
        +text : str
    }

    Platform <|-- TerminalAdapter
    TerminalAdapter ..> AstrBotMessage : 构造输入
    TerminalAdapter ..> TerminalMessageEvent : 创建并提交
    AstrMessageEvent <|-- TerminalMessageEvent
    AstrMessageEvent --> "1" AstrBotMessage : message_obj
    AstrBotMessage *-- MessageMember : sender
    AstrBotMessage --> MessageType : type
    AstrMessageEvent --> "0..1" MessageEventResult : result
    AstrMessageEvent ..> ProviderRequest : request_llm
    MessageChain <|-- MessageEventResult
```

`AstrBotMessage` 保存平台输入，`AstrMessageEvent` 贯穿整条流水线，`MessageEventResult` 表示当前待发的一条回复。一次事件可以依次产生多条回复。`event.clear_result()` 只清掉当前结果，`stop_event()` 停止传播，`completed.set()` 由总线任务回调在处理结束时调用。

`unified_msg_origin`（UMO）由 `platform_id`、`message_obj.type.value` 和 `session_id` 拼成。例如同一群里的小林和小周有不同的 `message_obj.sender.user_id`，但共用 `web:GroupMessage:G1`。`role` 表示发送者在框架里的权限，与第 5 节模型协议中的 `Message.role` 含义不同。

### 2.2 一条消息里的多个消息段

```mermaid
classDiagram
    direction TB

    class AstrBotMessage {
        +message : list~BaseMessageComponent~
        +message_str : str
    }
    class MessageChain {
        +chain : list~BaseMessageComponent~
        +message(text) MessageChain
        +get_plain_text(with_other_comps_mark) str
    }
    class MessageEventResult {
        +text : str
    }
    class BaseMessageComponent {
        +type : ComponentType
    }
    class ComponentType {
        <<enumeration>>
        +Plain
        +At
        +Image
        +Reply
        +Record
        +Unknown
    }
    class Plain {
        +text : str
    }
    class At {
        +qq : str | int
        +name : Optional~str~
    }
    class AtAll {
        +qq : str
    }
    class Image {
        +file : Optional~str~
        +url : Optional~str~
    }
    class Record {
        +file : Optional~str~
        +url : Optional~str~
    }
    class Reply {
        +id : str | int
        +chain : Optional~list~
        +sender_id : str
        +sender_nickname : str
        +message_str : str
    }

    AstrBotMessage --> "0..*" BaseMessageComponent : message
    MessageChain --> "0..*" BaseMessageComponent : chain
    MessageChain <|-- MessageEventResult
    BaseMessageComponent --> ComponentType : type
    BaseMessageComponent <|-- Plain
    BaseMessageComponent <|-- At
    BaseMessageComponent <|-- Image
    BaseMessageComponent <|-- Record
    BaseMessageComponent <|-- Reply
    At <|-- AtAll
```

以群里「@机器人 看看这张图」为例，`event.get_messages()` 返回按顺序排列的 `At`、`Plain`、`Image` 对象，`event.message_str` 提供可用于命令匹配的正文。`AtAll` 继承 `At`，默认 `qq="all"`。

`event.chain_result([Plain("示例图片"), Image(url=...)])` 构造图文回复。`MessageEventResult` 继承 `MessageChain`，`text` 属性读取纯文本，修改时保留非文本段。装饰阶段在链首插入前缀，`RespondStage` 再调用具体平台事件的 `send()`。

源码入口见 [消息段](astrbot_mini/core/message/components.py)、[消息链与回复](astrbot_mini/core/message/message_event_result.py)、[平台消息](astrbot_mini/core/platform/astrbot_message.py) 和 [事件](astrbot_mini/core/platform/astr_message_event.py)。

### 2.3 九个顶层阶段

```mermaid
classDiagram
    direction LR

    class PipelineScheduler {
        +ctx : PipelineContext
        +stages : list~Stage~
        +initialize()
        +execute(event, from_stage)
        -_process_stages(event, from_stage)
    }
    class Stage {
        <<abstract>>
        +ctx : PipelineContext
        +initialize(ctx)
        +process(event)
    }
    class RateLimitStage {
        +timestamps : dict
        +process(event)
    }
    class ProcessStage {
        +star_request_sub_stage : StarRequestSubStage
        +agent_sub_stage : AgentRequestSubStage
        +initialize(ctx)
        +process(event)
    }

    PipelineScheduler *-- "9" Stage : stages
    Stage ..> AstrMessageEvent : process
    Stage <|-- WakingCheckStage : 1 唤醒与匹配
    Stage <|-- WhitelistCheckStage : 2 白名单
    Stage <|-- SessionStatusCheckStage : 3 会话状态
    Stage <|-- RateLimitStage : 4 滑动窗口
    Stage <|-- ContentSafetyCheckStage : 5 关键词
    Stage <|-- PreProcessStage : 6 换行规范化
    Stage <|-- ProcessStage : 7 插件和 Agent
    Stage <|-- ResultDecorateStage : 8 装饰
    Stage <|-- RespondStage : 9 发送
```

图中数字与 [stage_order.py](astrbot_mini/core/pipeline/stage_order.py) 的顺序对应。`PipelineScheduler.execute()` 校验初始化状态后进入 [`_process_stages()`](astrbot_mini/core/pipeline/scheduler.py)。其中八个顶层阶段使用协程，`ProcessStage.process()` 使用异步生成器。调度器在每次 `yield` 处递归执行下游，生成器耗尽后原来的循环还会继续向后走。

在默认私聊发送「你好」，装饰和发送阶段各进入三次。第一次来自空提及监听器的空信号，第二次发送模型答复，第三次来自 `ProcessStage` 耗尽后的顺序遍历。只有第二次调用平台的 `send()`。`event.stage_trace` 记录阶段入口和显式标记，任务归属与调用树见第 7 节。

相关说明见 [流水线递归](EVENT_FLOW.md#5-九个顶层阶段与真正的递归) 和 [阶段测试](tests/test_stages.py)。

## 3. 插件与子阶段

### 3.1 注册表与插件配置

```mermaid
classDiagram
    direction TB

    class PluginManager {
        +context : Context
        +plugins : list~Star~
        +star_handlers : list~StarHandlerMetadata~
        +handlers : dict
        +command_groups : list~CommandGroupFilter~
        +llm_tools : list~FunctionTool~
        +reload()
        +call_event(event_type, args)
        +terminate()
    }

    class Context {
        +conversation_manager : ConversationManager
        +commands : list~str~
        +provider_ltm_settings : dict
        +message_history_manager : PlatformMessageHistoryManager
    }

    class ConversationManager {
        +histories : dict
        +get_history(session_id)
        +save_history(session_id, messages)
        +clear(session_id)
    }

    class Star {
        +context : Context
        +config : Optional~PluginConfig~
        +logger : Logger
        +plugin_metadata : dict
        +initialize()
        +terminate()
    }

    class PluginConfig["AstrBotConfig（插件配置）"] {
        +config_path : Path
        +save_config()
    }

    class Dictionary["dict"] {
        <<library>>
    }

    class StarHandlerMetadata {
        +handler : Callable
        +event_filters : list~HandlerFilter~
        +handler_name : str
        +event_type : EventType
        +extras_configs : dict
        +handler_full_name : str
    }

    class EventType {
        <<enumeration>>
        +AdapterMessageEvent
        +OnLLMRequestEvent
        +OnLLMResponseEvent
        +OnDecoratingResultEvent
        +OnAfterMessageSentEvent
        +OnAstrBotLoadedEvent
    }

    PluginManager --> Context : context
    PluginManager *-- "0..*" Star : plugins
    PluginManager *-- "0..*" StarHandlerMetadata : star_handlers
    PluginManager ..> PluginConfig : 按配置结构创建
    Star --> Context : context
    Context --> ConversationManager : conversation_manager
    Context --> PlatformMessageHistoryManager : message_history_manager
    Dictionary <|-- PluginConfig
    Star --> "0..1" PluginConfig : config
    StarHandlerMetadata --> Star : handler 绑定方法
    StarHandlerMetadata --> EventType : event_type
```

1. `PluginManager.reload()` 先加载内置消息插件和命令插件，再扫描 `data/plugins`。它读取元数据，按需合并 `_conf_schema.json` 默认值和保存的插件配置。`PluginConfig` 继承字典，`save_config()` 将当前值写到 `config_path`。
2. `@filter.command`、`@filter.on_llm_request` 和 `@filter.llm_tool` 等装饰器给方法附加声明。管理器绑定方法后，分别建立命令索引 `handlers`、处理器元数据列表 `star_handlers` 和插件工具列表 `llm_tools`。指令组声明另存于 `command_groups`。
3. `star_handlers` 按优先级从高到低排列。`WakingCheckStage` 只筛选 `AdapterMessageEvent`。其他五种时机由框架调用 `PluginManager.call_event()` 分发给协程钩子。管理器重载时重新创建插件实例，修改源码后需重启。

源码入口见 [PluginManager](astrbot_mini/core/star/star_manager.py)、[StarHandlerMetadata](astrbot_mini/core/star/star_handler.py) 和 [插件配置](astrbot_mini/core/star/config.py)。

### 3.2 两条请求路径与三个子阶段

```mermaid
classDiagram
    direction TB

    class Stage {
        <<abstract>>
        +ctx : PipelineContext
        +initialize(ctx)
        +process(event)
    }
    class ProcessStage {
        +star_request_sub_stage : StarRequestSubStage
        +agent_sub_stage : AgentRequestSubStage
        +initialize(ctx)
        +process(event)
    }
    class StarRequestSubStage {
        +process(event)
    }
    class AgentRequestSubStage {
        +runtime_sub_stage : InternalAgentSubStage
        +initialize(ctx)
        +process(event)
    }
    class InternalAgentSubStage {
        +process(event)
    }
    class ProviderRequest {
        +prompt : str
        +system_prompt : str
        +contexts : Optional~list~
        +image_urls : list~str~
        +extra_user_content_parts : list~dict~
    }

    Stage <|-- ProcessStage
    Stage <|-- StarRequestSubStage
    Stage <|-- AgentRequestSubStage
    Stage <|-- InternalAgentSubStage
    ProcessStage *-- "1" StarRequestSubStage : star_request_sub_stage
    ProcessStage *-- "1" AgentRequestSubStage : agent_sub_stage
    StarRequestSubStage ..> ProviderRequest : 转交插件请求
    ProcessStage ..> ProviderRequest : 写入事件
    AgentRequestSubStage *-- InternalAgentSubStage : runtime_sub_stage
    InternalAgentSubStage ..> AstrAgentRuntime : 打开主会话
```

- **插件路径**　`StarRequestSubStage` 用 `call_handler()` 统一接收协程的返回值和异步生成器的产出。插件给出 `ProviderRequest` 时，`ProcessStage` 把它挂到 `event.extras["provider_request"]`，再转交 Agent。插件只给出回复时，装饰和发送阶段直接消费 `event.result`。
- **默认聊天路径**　事件已唤醒、未停止、未发送且 `call_llm` 为假时，`ProcessStage` 进入默认 Agent。普通消息在主会话中构建请求。
- **三个子阶段**　都继承 `Stage`，以异步生成器逐次交出结果。每次 Agent 请求结束时，`finally` 会清理结果并将请求引用置为 `None`。

源码入口见 [ProcessStage](astrbot_mini/core/pipeline/process_stage/stage.py)、[StarRequestSubStage](astrbot_mini/core/pipeline/process_stage/method/star_request.py) 和 [AgentRequestSubStage](astrbot_mini/core/pipeline/process_stage/method/agent_request.py)。

## 4. 过滤器与权限

```mermaid
classDiagram
    direction TB

    class StarHandlerMetadata {
        +handler : Callable
        +event_filters : list~HandlerFilter~
        +handler_name : str
        +event_type : EventType
        +extras_configs : dict
        +handler_full_name : str
    }

    class HandlerFilter {
        <<abstract>>
        +filter(event, cfg) bool
    }

    class CommandFilter {
        +command_name : str
        +alias : set~str~
        +parent : Optional~CommandGroupFilter~
        +handler : Optional~Callable~
        +get_complete_command_names() list~str~
        +filter(event, cfg) bool
    }

    class CommandGroupFilter {
        +command_name : str
        +alias : set~str~
        +parent : Optional~CommandGroupFilter~
        +handler : Optional~Callable~
        +children : list~CommandFilter~
        +event_filters : list~HandlerFilter~
        +command(name, alias, kwargs)
        +group(name, alias, kwargs)
    }

    class GreedyStr {
    }

    class String["str"] {
        <<library>>
    }

    class EventMessageTypeFilter {
        +event_message_type : EventMessageType
        +filter(event, cfg) bool
    }

    class EventMessageType {
        <<enumeration>>
        +GROUP_MESSAGE
        +PRIVATE_MESSAGE
        +OTHER_MESSAGE
        +ALL
    }

    class PermissionTypeFilter {
        +permission_type : PermissionType
        +raise_error : bool
        +filter(event, cfg) bool
    }

    class PermissionType {
        <<enumeration>>
        +ADMIN
        +MEMBER
    }

    class RegexFilter {
        +regex : Pattern
        +filter(event, cfg) bool
    }

    class CustomFilter {
        <<abstract>>
        +raise_error : bool
        +filter(event, cfg) bool
    }

    class HasBody {
        +raise_error : bool
        +filter(event, cfg) bool
    }

    class WakingCheckStage {
        +ctx : PipelineContext
        +process(event)
    }

    StarHandlerMetadata --> "0..*" HandlerFilter : event_filters 保存待检查的条件
    HandlerFilter <|-- CommandFilter : 实现完整命令路径匹配与参数转换
    CommandFilter <|-- CommandGroupFilter : 指令组复用父组和路径信息
    HandlerFilter <|-- EventMessageTypeFilter : 实现消息类别检查
    HandlerFilter <|-- PermissionTypeFilter : 实现角色检查
    HandlerFilter <|-- RegexFilter : 实现正则搜索
    HandlerFilter <|-- CustomFilter : 提供自定义过滤基类
    CustomFilter <|-- HasBody : 检查 observe 前缀后是否有正文
    String <|-- GreedyStr : 用于标记接收剩余文本的参数
    CommandFilter --> "0..1" CommandGroupFilter : parent 引用所属父组
    CommandGroupFilter --> "0..*" CommandFilter : children 引用子命令或子指令组
    CommandGroupFilter --> "0..*" HandlerFilter : event_filters 保存需要传给子命令的父组条件
    EventMessageTypeFilter --> EventMessageType : event_message_type 保存允许的类别组合
    PermissionTypeFilter --> PermissionType : permission_type 保存权限要求
    WakingCheckStage ..> StarHandlerMetadata : 读取条件并选择处理器
    WakingCheckStage ..> HandlerFilter : 调用 filter 判断是否匹配
```

`WakingCheckStage` 在调用处理器之前遍历元数据。同一处理器的条件按 AND 判断，先检查命令路径，再检查其他条件，最后检查权限。`EventMessageType` 允许用 `|` 组合多个消息类别。`PermissionType.MEMBER` 也允许管理员通过，`raise_error=False` 使权限不符的处理器被静默跳过。

| 输入 | `activated_handlers` | `handlers_parsed_params` |
| --- | --- | --- |
| 普通群聊发言 | 包含内置的空提及监听器和两个群消息监听器 | 没有命令参数项，通常为 `{}` |
| `/sid` | 还包含 `Main.sid` | 有 `Main.sid` 对应的键，值为 `{}` |
| `/lab greet 小明 2` | 还包含 `CommandsLab.greet` | 对应值包含 `name="小明"` 和整数 `count=2` |

键使用 `handler_full_name`，包括模块路径。只有过滤器实际写入 `parsed_params` 时，唤醒阶段才保存该项。`Main.on_message` 据此跳过已匹配的命令，避免把 `/sid` 等内容注入群聊上下文。

`CommandFilter.handler` 指向已绑定的插件方法，供参数解析读取签名。命令支持简单标量、默认值和末尾的 `GreedyStr`。`@filter.command_group` 将组函数替换成 `CommandGroupFilter` 对象，组通过 `parent` 和 `children` 组织嵌套路径。注册时，父组的条件会传给子命令。直接输入组名时，框架检查权限并显示帮助。

源码入口见 [过滤器](astrbot_mini/core/star/filter.py)、[唤醒阶段](astrbot_mini/core/pipeline/waking_check/stage.py) 和 [自定义 HasBody](data/plugins/events_lab/main.py)。

## 5. 内置 Agent 与工具循环

### 5.1 一次请求对应一个回合

```mermaid
classDiagram
    direction TB

    class AstrAgentRuntime {
        -_sessions : dict
        +open_session(umo) MainAgentSession
    }
    class AgentSession {
        <<abstract>>
        +umo : str
        -_execution_lock : Lock
        -_turns : set~AgentTurn~
        +run_turn(input) AgentTurn
        +execute_turn(turn) TurnResult
    }
    class NativeAgentSession {
        +execute_turn(turn) TurnResult
        -_finish_turn(turn, result, status)
    }
    class MainAgentSession {
        -_prepare_turn(turn) MainAgentBuildResult
    }
    class MainAgentBuildResult {
        +agent_runner : ToolLoopAgentRunner
        +provider_request : ProviderRequest
    }
    class AgentInput {
        +event : AstrMessageEvent
    }
    class AgentTurn {
        +id : str
        +session : AgentSession
        +input : AgentInput
        -_task : Task
        -_events : list~RuntimeEvent~
        +emit(payload)
        +events()
        +result() TurnResult
        +cancel()
    }
    class RuntimeEvent {
        +event_id : str
        +turn_id : str
        +created_at : datetime
        +payload : RuntimeEventPayload
    }
    AgentSession <|-- NativeAgentSession
    NativeAgentSession <|-- MainAgentSession
    AstrAgentRuntime --> "0..*" MainAgentSession : 按 UMO 复用
    InternalAgentSubStage ..> AstrAgentRuntime : 打开会话
    InternalAgentSubStage ..> AgentTurn : 读取并回收
    AgentSession ..> AgentTurn : run_turn 创建并启动
    AgentTurn --> AgentInput : input
    AgentInput --> AstrMessageEvent : event
    AgentTurn *-- "0..*" RuntimeEvent : 记录事件快照
    AgentTurn ..> TurnResult : 最终状态
    NativeAgentSession ..> ConversationManager : 成功后提交历史
    MainAgentSession ..> MainAgentBuildResult : 每回合创建
    MainAgentBuildResult --> ToolLoopAgentRunner : agent_runner
    MainAgentBuildResult --> ProviderRequest : provider_request
    MainAgentSession ..> PluginManager : 请求钩子
```

`MainAgentSession` 从父类继承 `run_turn()` 和 `execute_turn()`，所以执行树上会出现三个不同的类名。`AgentTurn` 保存单次回合的任务和可回放的事件，`ConversationManager` 保存跨回合的模型协议历史。

| 执行树中的任务 | 入口与职责 | 交给下一层的对象 |
| --- | --- | --- |
| T1 消息任务 | `InternalAgentSubStage.process()` 打开主会话，等待 `session.run_turn(AgentInput(event))` | 得到已启动的 `AgentTurn`，通过 `present_turn()` 读取回复 |
| T2 回合任务 | 持锁进入 `NativeAgentSession.execute_turn()`，调用 `MainAgentSession._prepare_turn()` | `execute_native_loop()` 驱动 `step_until_done()`，将事件写入回合日志 |
| T3 单步任务 | `step()` 通过 `AgentEventStream.run()` 启动 `_native_step()` | 将模型请求和工具执行事件交给 T2，下一轮再创建新的单步任务 |
| T2 收尾 | `_finish_turn()` 在回合成功且事件未停止时提交历史 | 发布 `TurnFinished` |
| T1 读取 | 每个 `MessageCompleted` 最多展示一次，读完后检查 `turn.result()` | 消息链放入 `event.result`，通过 `yield` 让调度器装饰和发送 |

带工具调用且有正文的中间响应可以提前展示。T3 等待 T2 接收事件，T1 独立读取回合日志。因此平台发送较慢时，工具仍能继续执行。提前退出时，T1 在 `finally` 中回收未完成的回合。

源码入口见 [InternalAgentSubStage](astrbot_mini/core/pipeline/process_stage/method/agent_sub_stages/internal.py)、[present_turn](astrbot_mini/core/agent_output.py)、[AgentSession 与 AgentTurn](astrbot_mini/core/agent/runtime.py)、[NativeAgentSession](astrbot_mini/core/astr_agent_runtime/session.py)、[MainAgentSession](astrbot_mini/core/astr_agent_runtime/main_session.py) 和 [AgentEventStream](astrbot_mini/core/agent/event_stream.py)。

### 5.2 单步事件与模型响应

```mermaid
classDiagram
    direction LR

    class ToolLoopAgentRunner {
        +provider : Provider
        +tools : dict
        +run_context : ContextWrapper
        +final_llm_resp : Optional~LLMResponse~
        +run(messages, max_steps) LLMResponse
        +step_until_done(max_step)
        +step()
        -_native_step()
        -_recorded_responses(messages, tools)
        -_recorded_tool_results(tool, call_id, arguments)
    }
    class RequestStarted {
        +request_id : str
        +model : str
        +streaming : bool
    }
    class RequestFinished {
        +request_id : str
        +status : TurnStatus
        +duration_ms : float
        +error : Optional~RuntimeErrorInfo~
    }
    class ToolStarted {
        +execution_id : str
        +call_id : str
        +name : str
        +arguments : dict
    }
    class ToolFinished {
        +execution_id : str
        +call_id : str
        +status : TurnStatus
        +content : tuple
        +error : Optional~RuntimeErrorInfo~
    }
    class ToolRejected {
        +call_id : str
        +name : str
        +arguments : dict
        +error : RuntimeErrorInfo
        +content : tuple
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

    ToolLoopAgentRunner ..> RequestStarted : 请求前
    ToolLoopAgentRunner ..> RequestFinished : 请求结束
    ToolLoopAgentRunner ..> ToolStarted : 工具开始
    ToolLoopAgentRunner ..> ToolFinished : 工具成功或异常
    ToolLoopAgentRunner ..> ToolRejected : 工具不存在
    ToolLoopAgentRunner ..> MessageCompleted : 可见消息
    ToolLoopAgentRunner --> "0..1" LLMResponse : final_llm_resp
    LLMResponse --> "0..*" ToolCall : tool_calls
```

[events.py](astrbot_mini/core/agent/events.py) 中的 `RunnerEventPayload` 包含请求事件、工具事件、`TextDelta` 和 `MessageCompleted`。`RuntimeEventPayload` 还包含 `TurnStarted`、`TurnPrepared`、`OutputReady` 和 `TurnFinished`。Mini 当前使用非流式模型请求。`OutputReady` 表示最终内容已就绪，不会让平台重复发送。

[ToolLoopAgentRunner](astrbot_mini/core/agent/runners/tool_loop_agent_runner.py) 有三个常用入口。

| 调用方式 | 取得什么 | 使用位置 |
| --- | --- | --- |
| `await runner.run(messages, max_steps)` | 最终的一个 `LLMResponse` | 直接调用 Runner 的便捷接口 |
| `async for payload in runner.step()` | 单轮请求、工具及消息事件 | 执行其中一步 |
| `async for payload in runner.step_until_done(max_step)` | 所有轮次的执行事件 | 内置 Agent 的主路径 |

一次请求可经历多步。每步请求一次 Provider，助手消息可能包含多个 `ToolCall`。Runner 按名称执行工具，把结果写成带 `tool_call_id` 的 `tool` 消息，再发起下一轮请求。`max_agent_steps` 限制允许调用工具的请求轮数。如果最后一轮仍在调用工具，还会禁用工具并再请求一次总结。

### 5.3 请求、协议消息和工具

```mermaid
classDiagram
    direction TB

    class ProviderRequest {
        +prompt : str
        +system_prompt : str
        +contexts : Optional~list~
        +image_urls : list~str~
        +extra_user_content_parts : list~dict~
    }
    class Message {
        +role : str
        +content : str | list | None
        +tool_calls : Optional~list~
        +tool_call_id : Optional~str~
        +reasoning_content : Optional~str~
        +extra_fields : dict
        +from_dict(data) Message
        +to_dict() dict
    }
    class Provider {
        <<abstract>>
        +text_chat(messages, tools) LLMResponse
        +close()
    }
    class DeepSeekProvider {
        +config : RuntimeConfig
        +client : AsyncOpenAI
        +text_chat(messages, tools) LLMResponse
        +close()
    }
    class MockProvider {
        +text_chat(messages, tools) LLMResponse
    }
    class FunctionTool {
        +name : str
        +description : str
        +parameters : dict
        +handler : Callable
        +takes_event : bool
        +from_handler(name, handler) FunctionTool
        +to_openai_tool() dict
    }
    class GetGroupMessageHistoryTool {
        +context : Context
        +call(event, limit, before_id, keyword, sender) str
    }

    MainAgentSession ..> ProviderRequest : 读取并交给请求钩子
    ContextWrapper --> "0..*" Message : messages
    ToolLoopAgentRunner --> ContextWrapper : run_context
    MainAgentSession ..> GetGroupMessageHistoryTool : 按群聊配置创建
    FunctionTool <|-- GetGroupMessageHistoryTool
    PluginManager *-- "0..*" FunctionTool : llm_tools
    ToolLoopAgentRunner --> "0..*" FunctionTool : tools
    ToolLoopAgentRunner --> Provider : provider
    Provider <|-- DeepSeekProvider
    Provider <|-- MockProvider
    Provider ..> Message : 协议消息
    Provider ..> FunctionTool : 工具描述
    Provider ..> LLMResponse : 模型响应
```

- **请求**　`ProviderRequest.contexts=None` 时从历史管理器加载副本，`[]` 表示显式使用空历史。请求钩子可以修改这些数据。`MainAgentSession` 将请求转成 `Message` 列表，当前 `user` 消息依次包含正文、附加内容块和图片。只有普通文本时，`content` 直接保存字符串。请求专属的 `system_prompt` 会在提交历史时去掉。
- **模型**　`Message.role` 可以是 `system`、`user`、`assistant` 或 `tool`。`DeepSeekProvider` 在 SDK 调用前将消息转成协议字典。模型返回的 `ToolCall` 描述这次要执行什么，`FunctionTool` 保存预先注册的说明、参数结构和执行函数。`MockProvider` 供离线测试注入。
- **工具**　`CALCULATE_TOOL` 是默认的 `FunctionTool` 实例。准备回合时复制插件工具列表，按需加入群聊工具。每个 Runner 都有独立的工具索引。
- **当前事件**　调度器在活动事件上下文中绑定 `current_event`。T2 和 T3 继承绑定，`_recorded_tool_results()` 为需要事件的插件工具传入本轮事件。

源码入口见 [请求与响应](astrbot_mini/core/provider/entities.py)、[协议消息](astrbot_mini/core/agent/message.py)、[FunctionTool](astrbot_mini/core/agent/tool.py)、[DeepSeekProvider](astrbot_mini/core/provider/sources/deepseek_source.py) 和 [群历史工具](astrbot_mini/core/tools/message_tools.py)。

## 6. 内置插件与群聊历史

### 6.1 两个 Main 与三种历史

```mermaid
classDiagram
    direction TB

    class Star {
        +context : Context
        +config : Optional~PluginConfig~
        +logger : Logger
        +plugin_metadata : dict
        +initialize()
        +terminate()
    }
    class BotMain["Main（astrbot）"] {
        +settings : dict
        +group_chat_context : GroupChatContext
        +handle_empty_mention(event)
        +persist_group_message(event)
        +on_message(event)
        +decorate_llm_req(event, req)
        +persist_llm_response(event, response)
        +after_message_sent(event)
    }
    class CommandMain["Main（builtin_commands）"] {
        +help(event)
        +sid(event)
        +reset(event)
        +ask(event)
    }
    class Context {
        +conversation_manager : ConversationManager
        +commands : list~str~
        +provider_ltm_settings : dict
        +message_history_manager : PlatformMessageHistoryManager
    }
    class GroupChatContext {
        +max_records : int
        +raw_records : dict
        +handle_message(event)
        +on_req_llm(event, req)
        +remove_session(event) int
    }
    class ConversationManager {
        +histories : dict
        +get_history(session_id)
        +save_history(session_id, messages)
        +clear(session_id)
    }
    class PlatformMessageHistoryManager {
        +path : Path
        +insert_message_chain(...)
        +get(platform_id, user_id, page, page_size)
    }
    class PlatformMessageHistory {
        +id : int
        +platform_id : str
        +user_id : str
        +sender_id : str
        +sender_name : str
        +content : dict
        +created_at : datetime
    }

    Star <|-- BotMain
    Star <|-- CommandMain
    Star --> Context : context
    Context --> ConversationManager : conversation_manager
    Context --> PlatformMessageHistoryManager : message_history_manager
    BotMain *-- GroupChatContext : group_chat_context
    BotMain ..> PlatformMessageHistoryManager : 保存入站消息与最终答复
    CommandMain ..> ConversationManager : reset 清理模型对话
    GroupChatContext ..> ProviderRequest : 追加群聊文本块
    GetGroupMessageHistoryTool ..> PlatformMessageHistoryManager : 只读取当前群
    PlatformMessageHistoryManager ..> PlatformMessageHistory : 写入或查询记录
```

在执行树里看到 `Main` 时，可用方法名定位源码。`handle_empty_mention`、两个群聊监听器和三个钩子属于 [astrbot.Main](astrbot_mini/builtin_stars/astrbot/main.py)。`reset`、`ask` 等命令属于 [builtin_commands.Main](astrbot_mini/builtin_stars/builtin_commands/main.py)。

| 数据由谁管理 | 保存什么 | 什么时候清理 |
| --- | --- | --- |
| [GroupChatContext](astrbot_mini/builtin_stars/astrbot/group_chat_context.py) | 按 UMO 暂存待注入的发言。`raw_records` 的每个队列保存记录 ID 和带昵称、时间的文本 | 注入时消费到本次提问为止。`/reset` 确认发送成功后清理当前群，进程重启也会清空 |
| [ConversationManager](astrbot_mini/core/conversation_mgr.py) | 按 UMO 保存模型对话，包括已经注入的群聊内容、工具调用和结果 | `/reset` 的命令处理器立即清空当前对话，进程重启也会清空 |
| [PlatformMessageHistoryManager](astrbot_mini/core/platform_message_history_mgr.py) | 按平台和 UMO 保存入站群消息与模型最终答复。`user_id` 字段存 UMO，`sender_id` 存实际发送者 ID | 每次写入按群裁剪旧记录。SQLite 存档在重启及 `/reset` 后保留 |

**对照一次群聊提问**

在 [配置文件](data/cmd_config.json) 的 `provider_ltm_settings` 中开启 `group_icl_enable` 和 `group_message_history_enable`，重启 WebUI。两个开关默认关闭，可独立使用。

1. 小林发「明天五点在东门集合」。T1 依次调用 `Main.handle_empty_mention`、`Main.persist_group_message`、`Main.on_message`。后两者分别保存平台消息和缓存待注入的发言。没有唤醒机器人，默认 Agent 保持空闲。
2. 小周勾选「@机器人」并问「几点集合？」。T2 在 `MainAgentSession._prepare_turn()` 中分发 `OnLLMRequestEvent`。`Main.decorate_llm_req` 调用 `GroupChatContext.on_req_llm()`，用 `_group_context_record_id` 找到当前提问。小林的发言进入 `req.extra_user_content_parts`，小周的问题保留在 `req.prompt`，不会重复追加。
3. 开启存档的本群回合可以使用 `get_group_message_history`。工具通过当前事件锁定群和平台，用 `_current_platform_message_history_id` 排除本次提问及更新的记录。两个记录 ID 分别属于内存队列和 SQLite。
4. 正常得到最终答复后，T3 的 `ToolLoopAgentRunner._native_step()` 分发 `OnLLMResponseEvent`。`Main.persist_llm_response()` 保存装饰前的模型答复。T2 的 `_finish_turn()` 随后提交协议历史。
5. T1 成功发送后触发 `Main.after_message_sent()`。普通回答不会清空群上下文。`/reset` 在命令处理器中设置 `_clean_group_context_session`，发送确认后由这个钩子调用 `remove_session()`。

`group_message_max_cnt` 默认 1000，包含当前问题。`group_message_history_max_cnt` 默认 700，按群限制存档条数。存档文件为 `data/platform_message_history.sqlite3`，图片只保存占位符。更多例子见 [群聊数据流](EVENT_FLOW.md#群聊数据流) 和 [群聊测试](tests/test_group_chat.py)。

### 6.2 同一个插件基类的不同用法

```mermaid
classDiagram
    direction LR

    class Star {
        +context : Context
        +config : Optional~PluginConfig~
        +logger : Logger
        +plugin_metadata : dict
        +initialize()
        +terminate()
    }
    class MyPlugin {
        +initialize()
        +helloworld(event)
        +terminate()
    }

    class AdditionPlugin {
        +add(event, left, right)
        +on_llm_response(event, response)
    }

    class CommandsLab {
        +lab : CommandGroupFilter
        +settings : CommandGroupFilter
        +greet(event, name, count)
        +echo(event, text)
        +set_greeting(event, text)
    }

    class EventsLab {
        +initialize()
        +annotate(event)
        +reply(event)
        +terminate()
    }

    class LLMLab {
        +ready()
        +study(event, question)
        +tool_demo(event, name)
        +before_model(event, request)
        +after_model(event, response)
        +decorate(event)
        +delivered(event)
        +greet_user(event, name)
    }

    class ImageReplyPlugin {
        +image_url : str
        +initialize()
        +send_image(event)
    }
    class EventInspector {
        +register_web(app, queue, handlers)
        +terminate()
    }

    Star <|-- MyPlugin
    Star <|-- AdditionPlugin
    Star <|-- CommandsLab
    Star <|-- EventsLab
    Star <|-- LLMLab
    Star <|-- ImageReplyPlugin
    Star <|-- EventInspector
    CommandsLab --> "2" CommandGroupFilter : lab 和 settings
    EventsLab ..> HasBody : 自定义过滤条件
    LLMLab ..> ProviderRequest : 请求前修改
    AdditionPlugin ..> LLMResponse : 检查最终答复
    ImageReplyPlugin ..> Image : 生成图片段
```

| 插件类 | 源码 | 观察入口 |
| --- | --- | --- |
| `MyPlugin` | [helloworld/main.py](data/plugins/helloworld/main.py) | `/helloworld` |
| `AdditionPlugin` | [add/main.py](data/plugins/add/main.py) | `/add 12 30` |
| `CommandsLab` | [commands_lab/main.py](data/plugins/commands_lab/main.py) | `/lab greet 小明 2`、`/lab echo 多个 单词` |
| `EventsLab`、`HasBody` | [events_lab/main.py](data/plugins/events_lab/main.py) | `observe: 测试消息` |
| `LLMLab` | [llm_lab/main.py](data/plugins/llm_lab/main.py) | `/study 插件如何运行`、`/tool_demo 小明` |
| `ImageReplyPlugin` | [image_reply/main.py](data/plugins/image_reply/main.py) | `/image` 返回 `Plain` 和 `Image` 组成的消息链 |
| `EventInspector` | [astrbot_plugin_event_inspector/main.py](data/plugins/astrbot_plugin_event_inspector/main.py) | WebUI 顶部的「事件追踪」 |

`CommandsLab.lab` 和 `CommandsLab.settings` 在源码中使用函数语法声明，装饰后成为类上的组对象。`EventsLab.annotate()` 把发送者信息放在当前 `event.extras` 中，`reply()` 再读取它。

`LLMLab.before_model()` 和内置的 `Main.decorate_llm_req()` 都注册到 `OnLLMRequestEvent`。同一个钩子时机可以出现多个插件方法。`LLMLab.greet_user()` 注册为模型工具，用户通过 `/tool_demo` 调用的命令处理器则是 `tool_demo()`。

## 7. WebUI 与事件追踪

### 7.1 HTTP 提交与通知

```mermaid
classDiagram
    direction TB

    class Platform {
        +event_queue : Queue
        +commit_event(event)
    }

    class PlatformManager {
        +event_queue : Queue
        +config : RuntimeConfig
        +plugin_manager : Optional~PluginManager~
        +adapter : Platform
        +initialize()
        +run()
    }

    class WebAdapter {
        +event_queue : Queue
        +port : int
        +ready : Event
        +app : Flask
        +sender_id : str
        +catalog : dict
        +plugin_pages : list
        -_loop : Optional~AbstractEventLoop~
        -_closing : bool
        -_request_ids : set~str~
        -_updates : dict
        -_update_lock : Lock
        -_completion_tasks : set~Task~
        +index()
        +receive()
        +updates()
        +submit(client_id, request_id, session_id, text, image, group_member, mention_bot)
        +notify_completion(event)
        +run()
    }

    class Flask {
        <<library>>
    }

    class UpdateStream["list（浏览器通知流）"] {
        <<library>>
    }

    class UpdateLock["threading.Lock"] {
        <<library>>
    }

    class WebMessageEvent {
        +platform_id : str
        +request_id : str
        +updates : list~dict~
        +update_lock : Lock
        +submitted_at : float
        +publish(kind, text, parts)
        +send(result)
    }

    Platform <|-- WebAdapter
    PlatformManager *-- "0..1" WebAdapter : web 模式
    PlatformManager --> "0..1" PluginManager : plugin_manager
    PlatformManager --> RuntimeConfig : config
    WebAdapter *-- "1" Flask : app
    WebAdapter ..> PluginManager : 读取注册表并挂载插件页面
    WebAdapter ..> RuntimeConfig : 读取模型与群聊选项
    WebAdapter ..> WebMessageEvent : submit 创建
    AstrMessageEvent <|-- WebMessageEvent
    WebAdapter --> "0..*" UpdateStream : _updates
    WebMessageEvent --> "1" UpdateStream : updates
    WebAdapter --> "1" UpdateLock : _update_lock
    WebMessageEvent --> "1" UpdateLock : update_lock
```

| 数据 | 产生位置 | 用途 |
| --- | --- | --- |
| `WebAdapter.catalog` | 初始化时读取模型、身份、插件注册表和群聊开关 | 模板嵌入主页，前端据此显示实验、插件目录、模拟群成员和开关状态 |
| `WebAdapter.plugin_pages` | 初始化时调用提供 `register_web()` 的插件 | 将页面标题和路径用于顶部导航 |
| `WebAdapter._updates` | `WebMessageEvent.publish()` 发布入队、逐条回复和完成通知 | 浏览器通过 `/api/updates` 传入游标读取，完成通知包含 `stage_trace` |

`receive()` 在 Flask 请求线程处理 `/api/messages`。纯文本走 JSON，带图片时走表单。它用 `asyncio.run_coroutine_threadsafe()` 将 `submit()` 交回主事件循环，再由平台按正常路径入队。`notify_completion()` 负责等待 `event.completed` 并发布完成通知。

网页私聊使用 `browser-learner`。选择群成员后，`submit()` 用 `group_member` 设置发送者，把 `session_id` 同时作为群 ID，勾选 `mention_bot` 时在消息链首部插入 `At`。图片以 `Image` 段进入事件，网页回复通过 `parts` 区分文字和图片。浏览器的 `client_id` 标识通知接收方，`request_id` 标识一次提交，UMO 决定共享历史和会话锁的范围。

`UpdateStream` 和 `UpdateLock` 是图内别名。适配器和网页事件共享通知列表与 `threading.Lock`，防止 HTTP 线程和事件循环同时修改通知。`EventBus` 中每个 UMO 的 `asyncio.Lock` 负责串行处理同一会话的消息。

源码入口见 [WebAdapter](astrbot_mini/core/platform/sources/web/web_adapter.py)、[WebMessageEvent](astrbot_mini/core/platform/sources/web/web_event.py)、[网页交互](astrbot_mini/core/platform/sources/web/static/app.js) 和 [学习实验](astrbot_mini/core/platform/sources/web/static/learning.js)。

### 7.2 追踪插件怎样得到执行树

```mermaid
classDiagram
    direction TB

    class EventInspector {
        +history : History
        +inspector : Optional~Inspector~
        +lock : Lock
        +generation : str
        +closed : bool
        +register_web(app, queue, handlers)
        -_dispatch(action, key, version, body)
        +terminate()
    }
    class Inspector {
        +queue : Queue
        +store : History
        +handlers : list~StarHandlerMetadata~
        +running : dict
        +patches : list
        +configure(enabled, mode)
        -_install()
        -_start(event)
        -_finish(trace, exc, state)
        +close(discard)
    }
    class Trace {
        +event : AstrMessageEvent
        +mode : str
        +spans : list
        +pool : list
        +execution : Execution
        +begin(parent, kind, name, start, args, attrs)
        +end(span, exc, state)
        +finish(exc, state)
        +export()
    }
    class Execution {
        +trace : Trace
        +tasks : WeakKeyDictionary
        +links : list
        +attach(span, caller)
        +publish(source, turn, payload)
        +consume(span, event)
        +switch(task, span)
    }
    class TextDelta {
        +text : str
        +event_id : str
    }
    class History {
        +path : Path
        +index : dict
        +pending : dict
        +queue : Queue
        +worker : Optional~Task~
        +start()
        +enqueue(trace)
        +read(key)
        +clear()
        +close()
    }

    Star <|-- EventInspector
    WebAdapter ..> EventInspector : register_web
    EventInspector *-- "0..1" Inspector : inspector
    EventInspector *-- "1" History : history
    Inspector --> History : store
    Inspector --> "0..*" Trace : running
    Trace --> AstrMessageEvent : event
    Trace *-- Execution : execution
    Execution ..> TextDelta : 可识别增量文本
    History ..> Trace : 排队写入追踪记录
```

[EventInspector](data/plugins/astrbot_plugin_event_inspector/main.py) 通过 `register_web()` 挂载 `/inspector/`。开启追踪后，[Inspector](data/plugins/astrbot_plugin_event_inspector/hooks.py) 在队列取出事件时开始记录，在流水线结束时收尾。若事件在流水线开始前就被取消，总线回调也能结束这份记录。

[Trace](data/plugins/astrbot_plugin_event_inspector/trace.py) 保存调用区间和快照，[Execution](data/plugins/astrbot_plugin_event_inspector/execution.py) 关联各任务、暂停恢复和产出交接。因此执行树能把第 5 节的 T1、T2、T3 分开显示。`event.stage_trace` 只是一条有序的名称列表，无法单独还原这些关系。

[History](data/plugins/astrbot_plugin_event_inspector/store.py) 把追踪记录写入 `data/plugin_data/astrbot_plugin_event_inspector/events.sqlite3`。这里的 `queue` 用于写追踪数据，与 `Inspector.queue` 观察的平台事件队列分开。清空追踪记录不会清空模型对话或群消息存档。相关行为见 [执行树测试](tests/test_event_inspector.py)。

## 建议的读图顺序

| 实验 | 重点对照 |
| --- | --- |
| 私聊发送「你好」 | 第 2、3、5 节。区分三次进入发送阶段和一次真正的平台发送 |
| 输入 `/lab greet 小明 2` | 第 3、4、6 节。查看过滤器怎样解析参数，以及插件怎样连续交出回复 |
| 输入 `/tool_demo 小明` | 第 5、6 节。区分命令处理器、模型返回的工具请求和实际工具方法 |
| 新建群聊，先普通发言，再切换成员并勾选「@机器人」 | 第 6、7 节。观察两个群聊监听器、三个钩子以及模型请求里附加的群聊文本 |
| 输入 `/image` | 第 2、7 节。沿着 `Image`、`MessageEventResult`、`WebMessageEvent.send()` 追踪图片回复 |

在支持 Mermaid 的 Markdown 预览中打开本文件。配套说明见 [运行与群聊实验](README.md#模拟群聊)、[事件流学习指南](EVENT_FLOW.md)、[插件学习指南](PLUGIN_GUIDE.md) 和 [架构学习路径](README_ARCHITECTURE.md)。
