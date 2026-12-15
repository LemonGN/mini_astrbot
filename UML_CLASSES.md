# Mini AstrBot 核心类图

本文件对应当前插件机制和插件学习 WebUI。按本次要求，图中省略启动组装层，只展示装配完成后的共享服务、消息、插件、过滤器、Agent、平台及其关系。

成员列出当前实现持有的对象、容器、配置和状态；方法保留关键接口，省略构造函数、调试方法及通用标准库接口。为便于对照，同一个类在不同图中的成员清单保持一致。子类显式重复列出继承的成员，这不表示创建了另一份对象；继承的方法只在需要强调的接口处重复。

`message_str`、`unified_msg_origin` 和 `handler_full_name` 是计算属性。`Optional~T~` 表示可为 `None`，`list~T~` 表示对象列表。方法参数省略默认值与类型注解，`args` / `kwargs` 分别简写可变位置参数与关键字参数；异步性质和生成器行为在图下注明。泛型 `Stage[T]` 统一画为 `Stage`，没有把 ABC 和 Generic 的标准库继承层展开。

## 图例与同名类

| 图中符号 | 含义 | 阅读方式 |
| --- | --- | --- |
| `A *-- B` | 组合 | A 创建并管理 B 的实例或生命周期；实心菱形在 A 一侧 |
| `A --> B` | 单向关联 | A 持有 B 的引用，B 也可以被其他对象共享 |
| `A ..> B` | 依赖 | A 创建、调用或临时使用 B，不一定将它存成成员 |
| `A <|-- B` | 继承 | B 继承 A，空心三角指向父类 A |
| `0..1` / `0..*` | 多重性 | 零或一个 / 零到多个 |
| `+` / `-` | 可见性 | 对外接口 / 约定上的内部成员，并非 Python 强制私有 |

组合表示应用中的管理职责，不表示 Python 删除对象时立即销毁被引用对象。类图只表达结构关系，不表达严格的调用顺序；图中没有把每条调用链都画成关联。

两个配置类在源码中都叫 `AstrBotConfig`，因此使用不同的图内标识，显示名称仍保留源码类名：

| 图内标识 | 实际源码 | 用途 |
| --- | --- | --- |
| `RuntimeConfig` | [core/config.py](astrbot_mini/core/config.py) 中的 `AstrBotConfig` | 数据类，保存模型、平台、管理员等运行配置 |
| `PluginConfig` | [core/star/config.py](astrbot_mini/core/star/config.py) 中的 `AstrBotConfig` | 继承 `dict`，供插件读取配置并调用 `save_config()` |
| `EventQueue` | 标准库 `asyncio.Queue` | 平台和事件总线共用的队列，并非新增的项目类 |

## 1. 总图：共享服务由谁持有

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
        +config : RuntimeConfig
        +plugin_manager : PluginManager
        +conversation_manager : ConversationManager
        +agent_runner : ToolLoopAgentRunner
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

    class ToolLoopAgentRunner {
        +provider : Provider
        +tools : dict
        +plugin_tools : list~FunctionTool~
        +run(messages, max_steps) LLMResponse
    }

    class Provider {
        <<abstract>>
        +text_chat(messages, tools) LLMResponse
        +close()
    }

    PlatformManager --> EventQueue : event_queue 引用共享队列并传给适配器
    PlatformManager --> RuntimeConfig : config 保存平台与端口等运行配置
    PlatformManager --> "0..1" PluginManager : plugin_manager 供网页适配器生成学习目录
    EventBus --> EventQueue : event_queue 消费同一个队列
    EventBus --> PipelineScheduler : scheduler 驱动共享流水线
    PipelineScheduler --> PipelineContext : ctx 保存流水线服务引用
    PipelineContext --> RuntimeConfig : config 引用同一份运行配置
    PipelineContext --> PluginManager : plugin_manager 引用插件管理器
    PipelineContext --> ConversationManager : conversation_manager 引用会话服务
    PipelineContext --> ToolLoopAgentRunner : agent_runner 引用共享执行器
    PluginManager --> Context : context 保存插件使用的服务入口
    Context --> ConversationManager : conversation_manager 与 Agent 使用同一个实例
    ProviderManager --> RuntimeConfig : config 决定创建哪种模型服务
    ProviderManager *-- "0..1" Provider : provider 创建并统一关闭模型服务
    ToolLoopAgentRunner --> Provider : provider 使用管理器提供的同一实例
```
读图重点：

- 平台、事件总线和插件之间通过队列、上下文和注册表协作，没有通过继承取得彼此的能力。
- `Context` 面向插件，`PipelineContext` 面向流水线；它们没有继承关系，传入服务引用也不会复制服务。
- `PlatformManager.plugin_manager` 可以为空；实际应用会传入已加载的管理器，供 WebUI 展示注册信息。
- `ToolLoopAgentRunner.tools` 是默认或显式注入工具的名称索引，`plugin_tools` 引用插件管理器维护的工具列表。
- `EventBus._pending_tasks` 保存任务到事件的映射，`_session_locks` 按统一会话标识保存锁；不同会话可交错执行，同一会话按序处理。

源码入口：[event_bus.py](astrbot_mini/core/event_bus.py)、[pipeline/context.py](astrbot_mini/core/pipeline/context.py)、[platform/manager.py](astrbot_mini/core/platform/manager.py)。

## 2. 消息、事件与流水线：接收和发送如何分开

```mermaid
classDiagram
    direction TB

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
        +type : MessageType
        +group_id : str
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
        +message_str : str
        +unified_msg_origin : str
        +get_message_str() str
        +get_sender_id() str
        +get_sender_name() str
        +get_group_id() str
        +get_message_type() MessageType
        +get_platform_name() str
        +get_messages() list~str~
        +is_private_chat() bool
        +is_admin() bool
        +get_result() Optional~MessageEventResult~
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

    class TerminalMessageEvent {
        +message_obj : AstrBotMessage
        +platform_id : str
        +result : Optional~MessageEventResult~
        +stopped : bool
        +error : Optional~str~
        +completed : Event
        +extras : dict
        +role : str
        +message_str : str
        +unified_msg_origin : str
        +send(result)
    }

    class MessageEventResult {
        +text : str
        +message(text) MessageEventResult
        +get_plain_text() str
    }

    class PipelineScheduler {
        +ctx : PipelineContext
        +stages : list~Stage~
        +initialize()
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

    Platform <|-- TerminalAdapter : 继承共享队列和事件提交接口
    TerminalAdapter ..> AstrBotMessage : 将终端输入转换为消息数据
    TerminalAdapter ..> TerminalMessageEvent : 创建事件并等待 completed
    AstrBotMessage --> MessageType : type 标识群聊、私聊或其他消息
    AstrMessageEvent <|-- TerminalMessageEvent : 继承消息状态并重写 send
    AstrMessageEvent --> "1" AstrBotMessage : message_obj 引用收到的消息
    AstrMessageEvent --> "0..1" MessageEventResult : result 引用当前待发送回复
    PipelineScheduler *-- "9" Stage : stages 保存九个顶层阶段并负责初始化
    Stage <|-- WakingCheckStage : 实现唤醒与处理器匹配
    Stage <|-- WhitelistCheckStage : 检查会话白名单
    Stage <|-- SessionStatusCheckStage : 检查会话状态
    Stage <|-- RateLimitStage : 按会话限流
    Stage <|-- ContentSafetyCheckStage : 检查输入关键词
    Stage <|-- PreProcessStage : 规范文本换行
    Stage <|-- ProcessStage : 实现插件与 Agent 请求分流
    Stage <|-- ResultDecorateStage : 实现结果装饰
    Stage <|-- RespondStage : 实现平台发送
    Stage ..> AstrMessageEvent : process 接收并处理同一个事件
    WakingCheckStage ..> AstrMessageEvent : 在 extras 保存处理器及各自的解析参数
    ResultDecorateStage ..> MessageEventResult : 调用装饰钩子后添加机器人前缀
    RespondStage ..> AstrMessageEvent : 调用具体平台的 send 并触发发送后钩子
```
顶层执行顺序见 [九个顶层阶段](EVENT_FLOW.md#5-九个顶层阶段与真正的递归)。`PipelineScheduler` 统一驱动这些实例，每次生成器 `yield` 后执行一次下游，再恢复上游。

`AstrBotMessage` 描述收到什么，`AstrMessageEvent` 记录怎样处理，`MessageEventResult` 保存等待发送的结果。三者没有相互继承。`completed` 表示处理结束，`stopped` 表示停止继续传播；先回复后停止时，已经发送的内容仍然有效。

`role` 是框架分配的权限角色，`is_admin()` 读取它；`MessageType` 描述平台消息类型。消息类别过滤器使用的 `EventMessageType` 是另一套过滤枚举，见第 4 节。

`plain_result()` 和 `make_result()` 只创建结果。`set_result()` 接收结果对象或字符串；`message()` 追加文本并返回当前结果，`get_plain_text()` 读取正文。真正发送仍由 `RespondStage` 调用平台事件的 `send()`。

源码入口：[astr_message_event.py](astrbot_mini/core/platform/astr_message_event.py)、[message_event_result.py](astrbot_mini/core/message/message_event_result.py)、[scheduler.py](astrbot_mini/core/pipeline/scheduler.py)、[stage_order.py](astrbot_mini/core/pipeline/stage_order.py)。

## 3. 插件注册、配置与子阶段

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
        +initialize(ctx)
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
        +system_prompt : str
        +contexts : Optional~list~
    }

    PluginManager --> Context : context 注入所有插件实例
    PluginManager *-- "0..*" Star : plugins 保存实例并初始化、逆序清理
    PluginManager *-- "0..*" StarHandlerMetadata : star_handlers 保存绑定方法与声明
    PluginManager ..> PluginConfig : 根据配置结构与已保存值创建插件配置
    Star --> Context : context 使用框架服务
    Context --> ConversationManager : conversation_manager 引用共享历史服务
    Dictionary <|-- PluginConfig : 插件配置以字典方式访问
    Star --> "0..1" PluginConfig : config 保存注入的插件配置
    StarHandlerMetadata --> Star : handler 的绑定方法引用插件实例
    StarHandlerMetadata --> EventType : event_type 指定消息或钩子的调用时机
    Stage <|-- ProcessStage : 实现顶层处理阶段
    Stage <|-- StarRequestSubStage : 继承阶段接口与 ctx
    Stage <|-- AgentRequestSubStage : 继承阶段接口与 ctx
    ProcessStage *-- "1" StarRequestSubStage : star_request_sub_stage 创建并驱动插件子阶段
    ProcessStage *-- "1" AgentRequestSubStage : agent_sub_stage 创建并驱动模型子阶段
    StarRequestSubStage ..> StarHandlerMetadata : 读取 handler 并传入 event 与解析参数
    StarRequestSubStage ..> ProviderRequest : 将插件产出的请求交回外层
    ProcessStage ..> ProviderRequest : 识别插件请求或为普通聊天创建请求
    AgentRequestSubStage ..> ProviderRequest : 验证待分派的请求
    AgentRequestSubStage o-- InternalAgentSubStage : 本地工具循环和会话历史
    AgentRequestSubStage o-- ThirdPartyAgentSubStage : 请求委托演示
```
插件注册与调用分为几个明确职责：

1. `@register(...)`、`@filter.command(...)`、各类钩子和 `@llm_tool(...)` 是装饰器函数，不是类，不单独画成类框。装饰器为类或函数附加声明，声明时不执行消息业务。
2. `PluginManager.reload()` 扫描插件模块，合并 `metadata.yaml` / `metadata.yml` 元数据，并从 `_conf_schema.json` 和保存文件创建 `PluginConfig`。绑定声明后等待 `initialize()`；失败时清理已创建的实例。
3. 管理器扫描继承链，取得绑定方法，复制过滤器并保存到 `StarHandlerMetadata`。父组条件会加入子命令的条件列表；同名方法被子类覆盖时，以子类声明为准。
4. `WakingCheckStage` 匹配消息并把参数按处理器完整名称分开保存。`StarRequestSubStage` 调用的是 `handler(event, **params)`，绑定方法已经包含 `self`，无需再次传入。
5. `ProcessStage` 根据插件产出的 `MessageEventResult` 或 `ProviderRequest` 决定后续路径。只做标注、不准备回复的监听器不会阻止普通聊天继续进入模型。

四个子阶段都继承 `Stage`，由其上层阶段持有并驱动。它们的 `process()` 都是异步生成器。初始化时 `AgentRequestSubStage` 按配置持有两个实现中的一个。

`PluginManager.call_event()` 按注册顺序分发对应类型的协程钩子；注册表已按 `extras_configs["priority"]` 从高到低排列。消息处理器带过滤器，普通钩子的 `event_filters` 可以为空，不能将所有处理器的过滤器数量都标成至少一个。

`PluginConfig.config_path` 是持久化文件位置，配置值由字典本身保存，并不存在额外的 `values` 成员。它会深拷贝默认值、合并嵌套配置，通过 `save_config()` 保存。`reload()` 重建实例，但不是源码热重载。

源码入口：[star_manager.py](astrbot_mini/core/star/star_manager.py)、[star_handler.py](astrbot_mini/core/star/star_handler.py)、[star/config.py](astrbot_mini/core/star/config.py)、[process_stage/stage.py](astrbot_mini/core/pipeline/process_stage/stage.py)、[star_request.py](astrbot_mini/core/pipeline/process_stage/method/star_request.py)。

## 4. 过滤器、指令组与权限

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
读图时注意三个不同层次：

- `HandlerFilter` 是抽象条件接口；同一个消息处理器的多个过滤器按 AND 判断。`EventMessageType` 自身通过 `|` 组合类别，与多个过滤器的 AND 不是同一件事。
- `CommandFilter.handler` 是管理器绑定的插件方法，用于读取参数签名；`parent` 指向声明阶段的父组。`CommandGroupFilter.children` 可以包含子指令组，因为子指令组也继承 `CommandFilter`。
- `@filter.command_group(...)` 将组函数替换为 `CommandGroupFilter` 声明对象，组函数体不是普通消息处理器。装饰阶段还会附加 `extras_configs`，给组添加过滤装饰器时也可能附加 `event_type`；这些属于声明元数据。

指令组不是独立的 `HandlerFilter` 子类，它通过 `CommandFilter` 间接继承接口。管理器将其保存到 `command_groups`，为直接输入组名的消息生成子命令帮助，而不是执行组函数体。指令组通过 `.command()` 和 `.group()` 继续声明子节点。

命令参数支持简单标量类型、默认值和最后一个 `GreedyStr`。`GreedyStr` 是字符串子类，属于类型标记，不是消息过滤器。运行时先匹配命令及其他条件，再检查权限，避免装饰器顺序导致无关管理员命令拒绝所有消息。

`PermissionType.MEMBER` 也允许管理员；`raise_error=False` 表示权限不足时静默跳过。`HasBody` 是示例插件定义的自定义过滤器，不是框架预置的通用规则。

源码入口：[star/filter.py](astrbot_mini/core/star/filter.py)、[waking_check/stage.py](astrbot_mini/core/pipeline/waking_check/stage.py)、[events_lab/main.py](data/plugins/events_lab/main.py)。

## 5. Agent、Provider、模型钩子与插件工具

```mermaid
classDiagram
    direction TB

    class InternalAgentSubStage {
        +ctx : PipelineContext
        +process(event)
    }

    class PipelineContext {
        +config : RuntimeConfig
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

    class ProviderRequest {
        +prompt : str
        +system_prompt : str
        +contexts : Optional~list~
    }

    class ToolLoopAgentRunner {
        +provider : Provider
        +tools : dict
        +plugin_tools : list~FunctionTool~
        +run(messages, max_steps) LLMResponse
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
        +takes_event : bool
        +from_handler(name, handler) FunctionTool
        +to_openai_tool() dict
    }

    class Star {
        +context : Context
        +config : Optional~PluginConfig~
        +logger : Logger
        +plugin_metadata : dict
        +initialize()
        +terminate()
    }

    InternalAgentSubStage --> PipelineContext : 通过继承的 ctx 访问共享服务
    PipelineContext --> ConversationManager : conversation_manager 保存历史服务引用
    PipelineContext --> ToolLoopAgentRunner : agent_runner 保存执行器引用
    PipelineContext --> PluginManager : plugin_manager 提供钩子分发入口
    InternalAgentSubStage ..> ProviderRequest : 补齐上下文并读取请求参数
    InternalAgentSubStage ..> PluginManager : 在请求前与最终响应后调用 call_event
    InternalAgentSubStage ..> ConversationManager : 读取历史副本并在成功后保存
    InternalAgentSubStage ..> ToolLoopAgentRunner : 调用 run 得到最终响应
    ToolLoopAgentRunner --> Provider : provider 使用统一模型接口
    Provider <|-- DeepSeekProvider : 通过 SDK 实现真实请求
    Provider <|-- MockProvider : 通过固定规则生成离线响应
    Provider ..> LLMResponse : 返回归一化响应数据
    LLMResponse --> "0..*" ToolCall : tool_calls 保存模型要求的工具调用
    ToolLoopAgentRunner ..> ToolCall : 按 name 查工具并传入 arguments
    PluginManager *-- "0..*" FunctionTool : llm_tools 创建并保存插件工具定义
    ToolLoopAgentRunner --> "0..*" FunctionTool : tools 与 plugin_tools 引用可用工具
    FunctionTool --> "0..1" Star : 插件工具的 handler 绑定对应插件实例
    Provider ..> FunctionTool : 只使用工具说明和参数结构
    ToolLoopAgentRunner ..> LLMResponse : 判断最终文本或继续工具循环
```
这里有三种容易混淆的对象：

| 对象 | 谁产生 | 谁消费 | 含义 |
| --- | --- | --- | --- |
| `ProviderRequest` | 插件或 `ProcessStage` | `AgentRequestSubStage` | 框架准备提交给 Agent 的提示词、系统指令与上下文 |
| `ToolCall` | Provider 转换模型响应后产生 | `ToolLoopAgentRunner` | 模型要求执行的工具名称、参数和调用 ID |
| `FunctionTool` | 内置工具模块或插件管理器 | Provider 与 Runner | 事先定义的工具说明、参数结构和异步实现 |

`FunctionTool.from_handler()` 是类方法，根据插件绑定方法的注解和文档生成工具定义。`takes_event=True` 时，Runner 向工具注入当前事件；内置计算工具直接接收模型给出的参数。

`current_event` 是 [agent/tool.py](astrbot_mini/core/agent/tool.py) 中的模块级 `ContextVar`。`InternalAgentSubStage` 在调用 Runner 前设置它，并在 `finally` 中恢复，使并发会话不会串用事件。

`plugin_tools` 引用管理器原地维护的列表；每轮运行时生成的合并工具索引是局部变量，不是额外的 Runner 成员。`messages` 也属于单轮调用参数，会话历史仍由 `ConversationManager` 保存。

请求前钩子接收 `(event, request)`，可修改 `prompt`、`system_prompt` 和 `contexts`；最终响应钩子接收 `(event, response)`。响应钩子修改的正文进入历史，之后的结果装饰仅影响展示。请求专属系统指令不写入历史。

`CALCULATE_TOOL` 是 `FunctionTool` 实例，`calculate()` 是函数，都不是新类。模型工具循环和命令插件执行属于不同的调用入口，即使它们最终都能生成回复。

源码入口：[agent_request.py](astrbot_mini/core/pipeline/process_stage/method/agent_request.py)、[tool_loop_agent_runner.py](astrbot_mini/core/agent/runners/tool_loop_agent_runner.py)、[provider/entities.py](astrbot_mini/core/provider/entities.py)、[agent/tool.py](astrbot_mini/core/agent/tool.py)。

## 6. 学习示例：所有插件复用同一个基类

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

    class Main {
        +context : Context
        +config : Optional~PluginConfig~
        +logger : Logger
        +plugin_metadata : dict
        +help(event)
        +sid(event)
        +reset(event)
        +ask(event)
    }

    class MyPlugin {
        +context : Context
        +config : Optional~PluginConfig~
        +logger : Logger
        +plugin_metadata : dict
        +initialize()
        +helloworld(event)
        +terminate()
    }

    class AdditionPlugin {
        +context : Context
        +config : Optional~PluginConfig~
        +logger : Logger
        +plugin_metadata : dict
        +add(event, left, right)
        +on_llm_response(event, response)
    }

    class CommandsLab {
        +context : Context
        +config : Optional~PluginConfig~
        +logger : Logger
        +plugin_metadata : dict
        +lab : CommandGroupFilter
        +settings : CommandGroupFilter
        +greet(event, name, count)
        +echo(event, text)
        +set_greeting(event, text)
    }

    class EventsLab {
        +context : Context
        +config : Optional~PluginConfig~
        +logger : Logger
        +plugin_metadata : dict
        +initialize()
        +annotate(event)
        +reply(event)
        +terminate()
    }

    class LLMLab {
        +context : Context
        +config : Optional~PluginConfig~
        +logger : Logger
        +plugin_metadata : dict
        +ready()
        +study(event, question)
        +tool_demo(event, name)
        +before_model(event, request)
        +after_model(event, response)
        +decorate(event)
        +delivered(event)
        +greet_user(event, name)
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

    class CustomFilter {
        <<abstract>>
        +raise_error : bool
        +filter(event, cfg) bool
    }

    class HasBody {
        +raise_error : bool
        +filter(event, cfg) bool
    }

    Star <|-- Main : 内置帮助、会话、重置与请求命令
    Star <|-- MyPlugin : 演示连续 yield 的 Hello World 插件
    Star <|-- AdditionPlugin : 演示模型工具计算与答案校验
    Star <|-- CommandsLab : 演示参数、别名、指令组和配置
    Star <|-- EventsLab : 演示过滤、优先级和事件标注
    Star <|-- LLMLab : 演示模型钩子、发送钩子和插件工具
    CommandsLab --> "2" CommandGroupFilter : lab 与 settings 是类上保存的组声明
    CommandGroupFilter --> "0..1" CommandGroupFilter : parent 形成嵌套指令组
    CustomFilter <|-- HasBody : 示例插件实现自定义条件
    EventsLab ..> HasBody : 通过装饰器为监听器声明正文检查条件
```
| 类 | 源码 | 建议验证的输入 |
| --- | --- | --- |
| `Main` | [builtin_commands/main.py](astrbot_mini/builtin_stars/builtin_commands/main.py) | `/help`、`/sid`、`/reset`、`/ask 正文` |
| `MyPlugin` | [helloworld/main.py](data/plugins/helloworld/main.py) | `/helloworld` |
| `AdditionPlugin` | [add/main.py](data/plugins/add/main.py) | `/add 12 30` |
| `CommandsLab` | [commands_lab/main.py](data/plugins/commands_lab/main.py) | `/lab greet 小明 2`、`/lab echo 多个 单词` |
| `EventsLab`、`HasBody` | [events_lab/main.py](data/plugins/events_lab/main.py) | `observe: 测试消息` |
| `LLMLab` | [llm_lab/main.py](data/plugins/llm_lab/main.py) | `/study 插件如何运行`、`/tool_demo 小明` |

`CommandsLab.lab` 和 `CommandsLab.settings` 在源码中使用函数语法声明，但装饰后是组对象，因此在图中列为属性。它们是类级声明，由插件实例访问，并非每条消息创建一个新组。

`LLMLab.before_model()` 等方法名是插件作者选择的名称。它们通过装饰器对应到 `EventType` 中的框架时机，不要求方法名必须写成 `on_llm_request`。`greet_user()` 被注册为模型工具，与命令 `tool_demo()` 是不同入口。

`EventsLab.annotate()` 先在 `event.extras` 保存发送者，`reply()` 再读取并回复。单条消息的临时状态不放入插件实例，所以图中没有 `current_event` 或 `current_response` 这样的插件字段。

## 7. Flask 与插件学习 WebUI：快照和实时通知分开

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
        +run(demo)
    }

    class WebAdapter {
        +event_queue : Queue
        +port : int
        +ready : Event
        +app : Flask
        +sender_id : str
        +catalog : dict
        -_loop : Optional~AbstractEventLoop~
        -_closing : bool
        -_request_ids : set~str~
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

    class Flask {
        <<library>>
    }

    class UpdateStream["list（浏览器通知流）"] {
        <<library>>
    }

    class UpdateLock["threading.Lock"] {
        <<library>>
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
        +message_str : str
        +unified_msg_origin : str
        +get_message_str() str
        +get_sender_id() str
        +get_sender_name() str
        +get_group_id() str
        +get_message_type() MessageType
        +get_platform_name() str
        +get_messages() list~str~
        +is_private_chat() bool
        +is_admin() bool
        +get_result() Optional~MessageEventResult~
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

    class WebMessageEvent {
        +message_obj : AstrBotMessage
        +platform_id : str
        +result : Optional~MessageEventResult~
        +stopped : bool
        +error : Optional~str~
        +completed : Event
        +extras : dict
        +role : str
        +message_str : str
        +unified_msg_origin : str
        +request_id : str
        +updates : list~dict~
        +update_lock : Lock
        +submitted_at : float
        +publish(kind, text)
        +send(result)
    }

    Platform <|-- WebAdapter : 继承共享队列与事件提交接口
    PlatformManager *-- "0..1" WebAdapter : web 模式创建并运行网页适配器
    PlatformManager --> "0..1" PluginManager : plugin_manager 保存管理器引用
    PlatformManager --> RuntimeConfig : config 保存运行配置
    WebAdapter *-- "1" Flask : app 保存路由、模板和静态资源设置
    WebAdapter ..> PluginManager : 仅在构造时读取实际注册信息生成 catalog
    WebAdapter ..> RuntimeConfig : 仅在构造时读取模型、发送者权限信息
    WebAdapter ..> WebMessageEvent : submit 在主事件循环中创建事件
    AstrMessageEvent <|-- WebMessageEvent : 继承消息状态并重写 send
    WebAdapter --> "0..*" UpdateStream : _updates 按浏览器标识保存通知列表
    WebMessageEvent --> "1" UpdateStream : updates 引用当前浏览器的同一个列表
    WebAdapter --> "1" UpdateLock : _update_lock 保护共享通知列表
    WebMessageEvent --> "1" UpdateLock : update_lock 引用同一把线程锁
```
`UpdateStream` 和 `UpdateLock` 分别是标准库列表和线程锁的图内别名，不是新增项目类。`WebAdapter` 与 `WebMessageEvent` 共享这些对象；事件只保存 `updates` 和 `update_lock`，不保存适配器对象。HTTP server 和 thread 是 `WebAdapter.run()` 的局部变量，由该方法启动并在 `finally` 中回收；它们不属于额外的实例成员。

WebUI 的两类数据来源不同：

| 数据 | 从哪里来 | 更新方式 |
| --- | --- | --- |
| `WebAdapter.catalog` | 启动时读取真实插件、命令参数、别名、过滤器、优先级、监听器、钩子和工具声明 | 由 `index()` 通过 Flask 模板嵌入主页；改源码后重启服务并刷新 |
| `WebAdapter._updates` | `WebMessageEvent.publish()` 在入队、逐条回复、处理完成时产生通知 | 浏览器通过 `/api/updates` 游标增量读取 |

`WebAdapter` 没有 `plugin_manager` 或 `config` 持久成员，构造参数仅用于生成快照。快照不包含插件配置值或模型密钥，也不是完整插件对象或插件配置的副本。

`receive()` 在 Flask 请求线程运行，用 `asyncio.run_coroutine_threadsafe()` 把 `submit()` 交回已有的主事件循环。网页消息经共享队列和 EventBus 进入九阶段流水线，完成通知携带这条消息的阶段轨迹。

`threading.Lock` 保护 HTTP 线程与事件循环共享的更新列表；EventBus 中的 `asyncio.Lock` 按会话串行化整条消息。这两种锁的职责不同，不能混用。

浏览器代码中的 `sessions`、`requests` 是 Map，`catalog` 是普通对象，[learning.js](astrbot_mini/core/platform/sources/web/static/learning.js) 导出的 `lessons` 是数组，不存在对应的前端类，因此没有虚构 WebUI 类框。四个学习实验、命令填入、插件目录和流程示意都使用这些数据；实时消息顺序来自服务端通知。

源码入口：[web_adapter.py](astrbot_mini/core/platform/sources/web/web_adapter.py)、[web_event.py](astrbot_mini/core/platform/sources/web/web_event.py)、[app.js](astrbot_mini/core/platform/sources/web/static/app.js)、[learning.js](astrbot_mini/core/platform/sources/web/static/learning.js)。

## 建议的读图顺序

先用第 1 节找到共享服务，再用第 2 节区分输入数据、事件状态和回复结果。跟踪 `/lab greet 小明 2` 阅读第 3、4、6 节，观察注册、参数解析和处理器调用；跟踪 `/study` 与 `/tool_demo` 阅读第 5 节，观察钩子和模型工具循环；最后用第 7 节理解网页目录快照与实时消息通知的区别。

配套说明：[插件学习指南](PLUGIN_GUIDE.md)、[架构学习路径](README_ARCHITECTURE.md)、[改动总结](PLUGIN_CHANGES.md)。在支持 Mermaid 的 Markdown 预览中打开本文件即可查看图形。
