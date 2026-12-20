# Mini AstrBot：第二阶段架构学习路径

> 2.0 已补齐九个顶层阶段和四个子阶段。当前阶段设置和运行实验见 [事件流学习指南](EVENT_FLOW.md#5-九个顶层阶段与真正的递归)。
>
> 已新增 Flask 网页适配器，可在浏览器中模拟多个会话并验证并发。启动方式见 [第 11 节](#flask-web)。当前插件功能和新示例见 [插件学习指南](PLUGIN_GUIDE.md)，本文保留分层架构的学习路径。

第一阶段的 [README.md](README.md) 原样保留，作为旧实现的学习记录。本文件面向已经读懂旧版 Mini 的你：继续沿着消息主线，学习 AstrBot 怎样把注册、匹配、执行、模型请求和资源清理分开。

这一轮仍然是可以独立运行的教学项目，包名保持 `astrbot_mini`，不导入父目录的 `astrbot`，也不需要启动 AstrBot 服务。下面链接到原版源码的路径以当前目录仍位于 AstrBot 仓库内为前提；单独克隆 Mini 后，可以在原版仓库中按相同路径查找。

## 1. 先跑三个对照实验

下面命令都在 **`mini_astrbot` 目录**执行。已有 `.venv` 就直接复用；需要 Python 3.10 或更高版本，并先安装 `requirements.txt`。当前 CLI 默认网页平台，终端示例显式添加 `--platform terminal`；离线示例显式添加 `--provider mock`。

```powershell
# Windows PowerShell
& .\.venv\Scripts\python.exe -X utf8 main.py --demo
& .\.venv\Scripts\python.exe -X utf8 main.py --provider mock
```

如果尚未创建环境：

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

macOS / Linux 对应命令：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -X utf8 main.py --demo
.venv/bin/python -X utf8 main.py --provider mock
```

`--demo` 默认选用 Mock；显式指定 `--provider deepseek` 会使用真实服务。真实模式的安装与密钥配置可继续参考旧 README，或在当前 PowerShell 窗口设置 `DEEPSEEK_API_KEY` 后运行 `main.py --provider deepseek`。按账号可用情况通过 `DEEPSEEK_MODEL` 设置模型名称。

在 Mock 交互模式中依次输入：

```text
/sid
/helloworld
/ask 请使用 calculate 工具计算 12 + 30
我刚才说了什么？
/reset
/ask
/missing
/quit
```

| 实验 | 观察重点 |
| --- | --- |
| `/sid` | 装饰器声明处理器，过滤器选中处理器，插件准备结果，下游发送；没有模型调用 |
| `/helloworld` | 保留你已有的三次 `yield` 与两次 `0.5` 秒等待；每次产出都经过一次装饰与发送 |
| `/ask 请使用 calculate 工具计算 12 + 30` | 插件产出 `ProviderRequest` 交给 Agent。使用 DeepSeek 时，模型返回工具调用后会进入工具循环 |
| 普通消息 | 直接创建模型请求，与 `/ask` 共用会话历史和 Agent 子阶段 |
| `/reset` | 插件通过共享会话管理器清空当前会话，与该会话的其他消息保持互斥 |
| `/ask` | 缺少正文时提示用法，不发起模型请求 |
| `/missing` | 未知命令给出提示，不进入模型 |

旧 README 描述的是第一阶段实现。其中“总线串行分发”“只保存一个 `activated_handler`”“计算代码位于 Runner 内”等内容，应按本文件和当前源码继续学习。

## 2. 本轮改了什么

| 原来的组织方式 | 现在的组织方式 | 对应的学习目标 |
| --- | --- | --- |
| `InitialLoader` 直接分别清理插件和 Provider | `AstrBotCoreLifecycle.stop()` 统一负责组件收尾，入口层调用它 | 资源由持有它的生命周期对象负责释放 |
| `STAGES_ORDER` 直接保存阶段类，构造时传上下文 | `@register_stage` 注册阶段类，名称表决定顺序，调度器异步初始化阶段 | 区分“发现实现”“确定顺序”“创建实例”“初始化实例” |
| 命令名直接映射到绑定方法 | `StarHandlerMetadata` 保存绑定方法与 `event_filters`，唤醒阶段逐一检查过滤器 | 插件声明、消息匹配和实际执行各有职责 |
| `event.activated_handler` 保存单个处理器 | `event` 的 extras 保存 `activated_handlers` 列表等跨阶段信息 | 理解事件怎样在阶段之间传递执行计划 |
| 一个 `ProcessStage` 包含插件调用、历史读写和 Agent 调用 | `ProcessStage` 协调 `StarRequestSubStage` 与 `AgentRequestSubStage` | 复杂流程拆分到与原版相似的职责边界 |
| 插件只准备文本回复 | 插件还可以产出 `ProviderRequest(prompt=...)`；新增 `/ask` 示范 | 插件通过数据对象向框架提出模型请求 |
| Runner 执行计算，DeepSeek Provider 固定声明计算工具 | `FunctionTool` 保存定义与异步处理函数，计算实现单独存放，Provider 接收工具定义 | 工具能力、Agent 控制流和模型协议相互分离 |
| EventBus 等待一条消息完全结束，再取下一条 | 总线为事件创建任务并持有任务引用；同一会话通过锁串行，不同会话可以并发 | 理解队列、任务、锁和完成通知的不同用途 |
| 插件管理器自己拼接数据目录 | Mini 的 `core/utils/path_utils.py` 统一定位独立数据目录 | 保持路径不依赖当前工作目录，也不依赖原版运行环境 |

保留的行为包括：Mock 离线聊天、DeepSeek 选择、会话历史深拷贝、完整工具协议消息、未知命令提示、空消息停止、Hello World 的三条回复，以及生成器在停止或异常时的关闭。历史仍只保存在内存中，重启后清空。

## 3. 新主线与阅读顺序

```mermaid
flowchart TD
    A[TerminalAdapter] --> B[共享事件队列]
    B --> C[EventBus 创建任务]
    C --> D[按 UMO 获取会话锁]
    D --> E[WakingCheckStage 匹配处理器]
    E --> N[白名单 → 会话状态 → 限流 → 内容安全 → 预处理]
    N --> F[ProcessStage]
    F --> G[StarRequestSubStage]
    F --> H[AgentRequestSubStage]
    G -->|ProviderRequest| H
    G -->|MessageEventResult| I[ResultDecorateStage]
    H --> O[InternalAgentSubStage]
    H --> P[ThirdPartyAgentSubStage 离线演示]
    O --> J[ToolLoopAgentRunner]
    J --> K[Provider]
    J --> L[FunctionTool]
    J --> O
    O --> I
    P --> I
    I --> M[RespondStage]
```

建议分六遍阅读，每遍只回答一个问题。先读 Mini，再打开表中的原版文件，对照扩展出去的职责。

| 遍数 | 要回答的问题 | Mini 入口 | 原版对应源码 |
| --- | --- | --- | --- |
| 1 | 谁创建对象，谁启动任务，谁清理资源？ | [core_lifecycle.py](astrbot_mini/core/core_lifecycle.py)、[initial_loader.py](astrbot_mini/core/initial_loader.py) | [core_lifecycle.py](../astrbot/core/core_lifecycle.py)、[initial_loader.py](../astrbot/core/initial_loader.py) |
| 2 | 导入阶段模块后，为什么还需要初始化？ | [stage.py](astrbot_mini/core/pipeline/stage.py)、[bootstrap.py](astrbot_mini/core/pipeline/bootstrap.py)、[scheduler.py](astrbot_mini/core/pipeline/scheduler.py) | [stage.py](../astrbot/core/pipeline/stage.py)、[bootstrap.py](../astrbot/core/pipeline/bootstrap.py)、[scheduler.py](../astrbot/core/pipeline/scheduler.py) |
| 3 | 装饰器没有执行命令，框架怎样找到它？ | [filter.py](astrbot_mini/core/star/filter.py)、[star_handler.py](astrbot_mini/core/star/star_handler.py)、[star_manager.py](astrbot_mini/core/star/star_manager.py) | [star_handler.py](../astrbot/core/star/star_handler.py)、[filter/command.py](../astrbot/core/star/filter/command.py)、[waking_check/stage.py](../astrbot/core/pipeline/waking_check/stage.py) |
| 4 | 插件怎样请求模型，怎样连续回复？ | [process_stage/stage.py](astrbot_mini/core/pipeline/process_stage/stage.py)、[method/star_request.py](astrbot_mini/core/pipeline/process_stage/method/star_request.py)、[method/agent_request.py](astrbot_mini/core/pipeline/process_stage/method/agent_request.py) | [process_stage/stage.py](../astrbot/core/pipeline/process_stage/stage.py)、[method/star_request.py](../astrbot/core/pipeline/process_stage/method/star_request.py)、[method/agent_request.py](../astrbot/core/pipeline/process_stage/method/agent_request.py) |
| 5 | 谁决定调用工具，谁真正执行工具？ | [agent/tool.py](astrbot_mini/core/agent/tool.py)、[tools/calculate.py](astrbot_mini/core/tools/calculate.py)、[tool_loop_agent_runner.py](astrbot_mini/core/agent/runners/tool_loop_agent_runner.py) | [agent/tool.py](../astrbot/core/agent/tool.py)、[tool_loop_agent_runner.py](../astrbot/core/agent/runners/tool_loop_agent_runner.py) |
| 6 | 总线并发以后，怎样防止同会话历史丢失？ | [event_bus.py](astrbot_mini/core/event_bus.py)、[conversation_mgr.py](astrbot_mini/core/conversation_mgr.py) | [event_bus.py](../astrbot/core/event_bus.py)、[agent_sub_stages/internal.py](../astrbot/core/pipeline/process_stage/method/agent_sub_stages/internal.py) |

## 4. 第一、二遍：对象装配与阶段注册

先沿 `main.py → InitialLoader → AstrBotCoreLifecycle` 阅读。生命周期创建共享队列、会话管理器、Provider、插件管理器、Agent、流水线上下文、调度器和平台管理器，再启动总线与平台输入。

注意这里有两个不同的生命周期：应用只初始化一次；`scheduler.execute(event)` 则在每条消息到来时执行。阶段实例可以共享配置与管理器，但单条消息的状态放在 `event`，不能保存在阶段实例的临时成员里，否则不同消息并发时会互相覆盖。

接着查看阶段注册的四步：

1. [bootstrap.py](astrbot_mini/core/pipeline/bootstrap.py) 导入内置阶段模块。
2. 模块中的 `@register_stage` 把**类**放进 `registered_stages`，此时还没处理消息。
3. [stage_order.py](astrbot_mini/core/pipeline/stage_order.py) 用阶段名称表达执行顺序；导入顺序不承担这个职责。
4. 调度器创建阶段**实例**并等待 `initialize(ctx)`，最后才接受事件。

在调试器中依次观察 `registered_stages`、`scheduler.stages` 和阶段的 `ctx`。第一个是实现类，第二个是本次流水线的对象，第三个指向共享服务。对照原版时会看到更多检查阶段，但“注册—排序—实例化—初始化”的区别相同。

退出时沿 `InitialLoader` 的 `finally` 进入生命周期的 `stop()`：先结束事件执行，再清理插件，最后关闭 Provider。初始化只完成一部分时也应回收已经创建的资源。不要把“退出输入循环”和“所有消息处理已经结束”视为同一件事。

## 5. 第三遍：从 `/sid` 看处理器元数据

按这个顺序打断点：

```text
@filter.command("sid")
  → 函数携带 CommandFilter 声明
  → PluginManager 创建插件实例、收集绑定方法
  → StarHandlerMetadata(handler, event_filters, handler_name)
  → WakingCheckStage 调用每个过滤器的 filter(event, config)
  → event extras 中的 activated_handlers
  → StarRequestSubStage 调用 metadata.handler(event)
  → event.set_result(...)
  → 装饰与发送
```

这里最值得区分的是三件事：

- 装饰器附加声明；它不执行命令体。
- 过滤器读取当前事件，决定这个处理器是否匹配；它不发送回复。
- 处理器是从插件**实例**取出的绑定方法，所以调用时只传 `event`，`self` 已经绑定。

`PluginManager.star_handlers` 是执行时的元数据列表。`handlers` 命令索引仍用于直接查询和帮助信息；消息匹配的主线请跟踪元数据与过滤器。Mini 当前只提供命令过滤器，匹配斜杠命令的第一个单词。`/helloworld extra text` 会选中 `helloworld`，完整输入仍可通过 `event.message_str` 读取。

原版还有事件类型、优先级、权限、正则、命令组和参数解析等机制。Mini 不复刻它们；先理解“一个处理器携带一组过滤条件”的数据结构，再去读原版的 `HandlerFilter` 和 `CommandFilter`。

## 6. 第四遍：把 `yield` 分成两种用途

先跟踪 [Hello World 插件](data/plugins/helloworld/main.py)。插件生成器的 `yield` 交回的是**数据**：`MessageEventResult`。`StarRequestSubStage` 把它放进 `event.result`，外层阶段再通过不携带数据的 `yield` 把**执行权**暂时交给调度器。

```text
插件 yield 第一条结果
  → 保存 event.result
  → ProcessStage 暂停
  → 调度器进入装饰、发送
  → 返回 ProcessStage、StarRequestSubStage
  → 清理已消费的结果
  → 插件恢复，等待 0.5 秒，再 yield 第二条结果
```

这就是本例保留的洋葱式执行：下游先完成，生成器才恢复。一次产出只应触发一次下游；否则会重复发送，或者重复添加 `[MiniAstrBot]`。停止事件时应关闭暂停中的生成器，使 `finally` 执行，不能再恢复 `yield` 后面的普通业务代码。

再跟踪 [内置 `/ask` 命令](astrbot_mini/builtin_stars/builtin_commands/main.py)：

```text
/ask 请使用 calculate 工具计算 12 + 30
  → 插件取出命令正文
  → yield ProviderRequest(prompt="请使用 calculate 工具计算 12 + 30")
  → StarRequestSubStage 把请求交给 ProcessStage
  → ProcessStage 转入 AgentRequestSubStage
  → InternalAgentSubStage 创建 MainAgentSession
  → AgentSession.run_turn() 提供启动 NativeAgentSession.execute_turn() 任务的响应流
  → _prepare_turn() 准备请求，step_until_done() 逐轮调用 step()
  → 每轮启动 ToolLoopAgentRunner._native_step() 任务，请求模型并处理响应
  → 有中间正文时先发送，单步任务收到确认后执行工具；有最终回复时保存历史
  → _finish_turn() 将最终响应交还流水线
  → 装饰与发送
```

`ProviderRequest` 是“请框架发起一次模型请求”的数据，不是模型回复，也不直接调用 SDK。普通聊天走相同的 Agent 子阶段，所以 `/ask` 和普通消息共享当前会话的上下文；存进历史的是命令正文，不是 `/ask` 前缀。

与原版相同，`ProviderRequest` 只描述请求，模型答案使用独立的 `LLMResponse` 表示。插件通过 `event.request_llm(prompt=...)` 创建请求，通过 `@filter.on_llm_response()` 接收最终模型响应，文本字段为 `response.completion_text`。公共导入路径是 `astrbot_mini.api.provider`。对照原版 [ProviderRequest](../astrbot/core/provider/entities.py) 时，再关注它怎样携带上下文、工具、系统提示和多媒体等信息。

### `/add n1 n2`：模型使用工具求和，插件校验答案

[加法插件](data/plugins/add/main.py) 接收两个带可选正负号的整数或小数，例如 `/add 12 30`、`/add -3.5 2`、`/add 0.1 0.2`。命令过滤器原本就只匹配首词，参数保留在 `event.message_str` 中，由插件使用 `split()` 解析，无须更改命令分发。

配置好 DeepSeek 后，在 `mini_astrbot` 目录运行加法示例。

```powershell
& .\.venv\Scripts\python.exe -X utf8 main.py --platform terminal --provider deepseek
```

输入 `/add 12 30`，依次观察插件的进度回复、模型答案和本地校验结论。Mock 模式会复述提示词，可用来观察命令如何把请求交给 Agent。

插件使用与原版相同的请求和响应钩子模式。以下为关键交接逻辑，完整的标记清理和参数校验见插件源码：

```python
yield event.plain_result(f"现在让大模型使用工具计算 {expression}")
event.set_extra("add.pending", True)
yield event.request_llm(prompt=prompt)
response = event.get_extra("add.response")
answer = response.completion_text

@filter.on_llm_response()
async def on_llm_response(self, event, response):
    if event.get_extra("add.pending", False):
        event.set_extra("add.response", response)
```

`yield event.request_llm(...)` 暂停插件；外层进入 Agent，提供已注册的 `calculate` 工具并完成模型与工具往返。Agent 返回 `LLMResponse`，框架先调用响应钩子，再保存历史并发送模型答案，最后恢复命令生成器。加法插件的钩子只捕获带有本插件标记的响应，保存在当前事件中，命令恢复后用本地 `Decimal` 加法进行独立校验。请求对象不直接执行工具，真实模型是否调用工具仍由其返回的工具请求决定。临时标记在 `finally` 中清理，实例上不存储单条消息的答案。

插件要求模型只输出结果数值，也接受以 `= 数值` 结尾的算式。无法解析的回复会提示无法校验；数值不符会提示计算错误和正确结果；请求失败会提示无法校验，不读取旧历史冒充本次答案。提示和校验结论不写入模型历史，模型请求及其工具往返仍按原有规则保存。修改插件后需要重启程序。

### 与原版的对应关系和迁移

| Mini 当前接口 | 原版对应接口 | 当前范围 |
| --- | --- | --- |
| `astrbot_mini.api.provider` | `astrbot.api.provider` | 导出 `ProviderRequest`、`LLMResponse` |
| `event.request_llm(prompt=...)` | `event.request_llm(prompt=...)` | Mini 只实现文本 `prompt` 参数 |
| `@filter.on_llm_response()` | `@filter.on_llm_response()` | 异步协程接收 `event, response`，不能在钩子中 `yield` |
| `response.completion_text` | `response.completion_text` | 最终文本；Mini 的工具调用字段仍简化为 `tool_calls` |
| `EventType.AdapterMessageEvent` / `OnLLMResponseEvent` | 原版同名事件类型 | 命令与响应钩子分开分发 |

早期 Mini 自定义的 `request.response` 已移除，改用响应钩子和事件数据交接；旧的 `LLMResponse.text` 改为 `completion_text`。`ProviderRequest` 从旧的 `api.event` 导入改为 `api.provider`。这条链路保留主流水线管理的历史、工具循环和发送顺序。

Mini 仍是教学子集，不是原版插件运行时的完整替代品。本轮未实现原版的 `Context.llm_generate()` / `Context.tool_loop_agent()`、多模态请求、完整 Hook 注册表或全部事件类型。加法插件使用的是原版已有的主流水线请求方式，不依赖 Mini 特有的请求回填字段。响应钩子可修改最终文本，也可通过 `event.stop_event()` 终止发送；单个钩子的普通异常只记录日志，取消异常继续传播。

## 7. 第五遍：工具定义、Agent 与 Provider

现在计算能力分成三部分：

| 层 | 负责什么 | 不应承担什么 |
| --- | --- | --- |
| `FunctionTool` 与 `calculate.py` | 声明名称、说明、参数 schema 和异步处理函数；执行具体计算 | 不驱动模型循环 |
| `ToolLoopAgentRunner` | 把可用工具交给 Provider，按返回名称查找并执行工具，追加协议消息，再请求模型 | 不硬编码计算表达式的解析与运算 |
| `Provider` | 把传入的工具定义转换为 API 请求，把模型响应转换为 `LLMResponse` | 不执行本地工具，不决定计算规则 |

`ToolLoopAgentRunner(provider)` 默认带计算工具，也可以用 `tools=[...]` 显式注入其他 `FunctionTool`。工具注册时检查名称冲突；运行时仍检查模型请求的工具是否存在。工具调用失败要生成对应的工具结果，让模型得到每个 `tool_call_id` 的答复。

当模型为「请使用 calculate 工具计算 12 + 30」返回工具请求时，可以观察 `messages` 的顺序。

```text
user: 请使用 calculate 工具计算 12 + 30
assistant: tool_calls=[{id, function: {name: calculate, arguments: ...}}]
tool: tool_call_id=同一个 id，content=12 + 30 = 42
assistant: 最终文本
```

一次响应可能包含多个工具调用，每个调用都要得到结果。模型协议中的 `reasoning_content` 仍随历史保留；Runner 不再把整个请求消息列表打印出来。展示前缀只在结果装饰阶段添加，保存到历史的模型回答不包含前缀。

Mini 使用 `FunctionTool` 列表与名称索引，保持这条主线足够短。原版还有 `ToolSet`、工具执行上下文、钩子、流式输出与 MCP 等机制；本轮没有为了形式一致而引入这些未使用的层。

## 8. 第六遍：并发不等于历史可以随意覆盖

旧总线执行 `await scheduler.execute(event)`，等待期间不会取下一条事件。现在分发后创建独立任务，再继续消费队列。总线保留任务引用，并在输入结束时等待在途任务；取消时也要取消并回收它们，完成通知与队列计数都需要收尾。

但只改成 `create_task()` 会引入历史竞争：同会话的 A、B 同时读取旧历史，分别追加并保存，后保存的一方可能覆盖另一方。本轮在 EventBus 执行流水线前，按 `event.unified_msg_origin` 获取会话锁：

```text
同一 UMO：A 获锁 → 完整处理 A → 释放 → B 获锁 → 读取 A 更新后的历史
不同 UMO：A 与 C 各有自己的锁，可以在异步等待时交错执行
```

锁覆盖整条消息，因此 `/reset` 也与当前会话的聊天保持互斥。注意这是教学版的明确选择：原版在 EventBus 创建并发任务，并在内置 Agent 请求路径中使用会话锁；锁的位置与覆盖范围不完全相同。可以对照 [原版 internal.py](../astrbot/core/pipeline/process_stage/method/agent_sub_stages/internal.py) 中的 `session_lock_manager.acquire_lock(...)` 阅读。

终端适配器仍在每次提交后等待该事件的 `completed`，所以手动输入日志保持逐条可读；并发能力主要通过测试中同时提交不同会话的事件来观察。`completed` 表示这条消息处理结束，`event.stopped` 表示跳过它后面的处理，两者不能混用。同步 `input()` 仍适合这个单终端演示，不能直接作为真实多平台服务的输入方案。

## 9. 验证与三个练习

在 `mini_astrbot` 目录运行完整测试：

```powershell
& .\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

macOS / Linux 把 Python 路径换成 `.venv/bin/python`。测试使用 `unittest`；DeepSeek 协议测试需要先安装 `requirements.txt`，使用本地模拟响应，不访问真实模型，也不需要真实密钥。测试重点包括命令与模型请求分流、每次产出的回复只发送一次、停止与异常时关闭生成器、会话历史、工具往返以及并发收尾。

完成阅读后，按顺序尝试：

1. 给 Hello World 插件增加 `/ping`，产出两条结果。先预测装饰与发送发生几次，再用断点验证。确保停止事件后，后续产出不再执行。
2. 定义一个返回固定文本的异步工具，用新的 `FunctionTool` 注入 Runner；用测试 Provider 返回该工具调用。目标是完全不改 Runner 和 DeepSeek Provider，也能执行新工具。
3. 阅读并发测试，分别让两个事件使用相同和不同的 `session_id`。预测哪一种会等待，检查为什么锁必须覆盖“读历史—运行 Agent—保存历史”，而不能只保护 `save_history()`。

## 10. 这一阶段仍保留的边界

这里使用一个选定的输入适配器（终端或 Flask 网页）、一条流水线和一个选定的 Provider。当前已增加常用参数解析、指令组、组合过滤、插件配置、钩子和插件工具，详见 [插件开发学习指南](PLUGIN_GUIDE.md)。没有接入数据库、原版 WebUI、多媒体、知识库、任务调度、源码热重载或原版完整 API；不承诺任意原版插件直接兼容。

本轮让真正参与执行的职责更接近 AstrBot：注册与初始化分开，过滤与调用分开，插件通过请求对象进入 Agent，工具定义独立于模型协议，并明确任务和会话的边界。接下来读原版时，可以从这些相同的接缝继续展开，而不必从头面对全部功能。


```text
mini_astrbot/
├── astrbot_mini
│   ├── api
│   │   ├── event.py                 # Events, reply results, and filters.
│   │   ├── provider.py              # ProviderRequest and LLMResponse.
│   │   └── star.py                  # 无类；导出插件基类、上下文和注册装饰器。
│   ├── builtin_stars
│   │   └── builtin_commands
│   │       └── main.py              # Main；实现 /help、/sid、/reset、/ask 命令。
│   └── core
│       ├── agent
│       │   ├── main_session.py      # MainAgentSession；请求准备、钩子和历史提交。
│       │   ├── native_session.py    # NativeAgentSession；组织一次本地 Agent 回合。
│       │   ├── runners
│       │   │   └── tool_loop_agent_runner.py  # ToolLoopAgentRunner；驱动模型请求与工具执行循环。
│       │   └── tool.py              # FunctionTool；保存工具描述、参数结构和执行函数。
│       ├── message
│       │   └── message_event_result.py  # MessageEventResult；承载等待装饰和发送的文本回复。
│       ├── pipeline
│       │   ├── process_stage
│       │   │   ├── method
│       │   │   │   ├── agent_request.py  # AgentRequestSubStage；校验、分派并清理模型请求。
│       │   │   │   └── agent_sub_stages/ # 内置 Agent 和第三方 Agent 演示实现。
│       │   │   │   └── star_request.py   # StarRequestSubStage；调用插件，接收回复或模型请求。
│       │   │   └── stage.py         # ProcessStage；协调插件处理与 Agent 请求。
│       │   ├── respond
│       │   │   └── stage.py         # RespondStage；调用平台事件的 send() 发送回复。
│       │   ├── result_decorate
│       │   │   └── stage.py         # ResultDecorateStage；为回复添加机器人名称前缀。
│       │   ├── waking_check
│       │   │   └── stage.py         # WakingCheckStage；过滤空消息并匹配插件处理器。
│       │   ├── bootstrap.py         # 无类；导入内置阶段模块，触发阶段注册。
│       │   ├── context.py           # PipelineContext；向流水线提供共享配置和服务。
│       │   ├── scheduler.py         # PipelineScheduler；驱动阶段，每次 yield 后递归执行下游。
│       │   ├── stage.py             # Stage；定义阶段接口、注册表和注册装饰器。
│       │   └── stage_order.py       # 无类；声明九个顶层阶段的执行顺序。
│       ├── platform
│       │   ├── sources
│       │   │   ├── terminal
│       │   │   │   ├── terminal_adapter.py  # TerminalAdapter；将终端输入包装成事件并入队。
│       │   │   │   └── terminal_event.py    # TerminalMessageEvent；向终端打印回复。
│       │   │   └── web
│       │   │       ├── static
│       │   │       │   ├── app.js       # 无类；实现多会话交互、增量轮询和消息时间线。
│       │   │       │   ├── index.html   # 网页结构；提供多会话窗口和并发实验入口。
│       │   │       │   └── style.css    # 页面样式；定义布局、消息展示和响应式适配。
│       │   │       ├── web_adapter.py  # WebAdapter；通过 Flask 接收消息并提交到共享事件循环。
│       │   │       └── web_event.py    # WebMessageEvent；发布入队、逐条回复和处理完成通知。
│       │   ├── astr_message_event.py  # AstrMessageEvent；携带输入、处理状态、回复和完成通知。
│       │   ├── astrbot_message.py   # AstrBotMessage；保存消息文本、发送者和会话标识。
│       │   ├── manager.py           # PlatformManager；选择并运行终端或网页适配器。
│       │   └── platform.py          # Platform；提供将标准事件提交到共享队列的接口。
│       ├── provider
│       │   ├── sources
│       │   │   ├── deepseek_source.py  # DeepSeekProvider；调用真实 API 并转换请求、响应和错误。
│       │   │   └── mock_source.py      # MockProvider；离线复述文本和演示会话历史。
│       │   ├── entities.py         # ProviderRequest, ToolCall, LLMResponse；定义模型链路的数据对象。
│       │   ├── manager.py           # ProviderManager；创建、获取并关闭选定的模型服务。
│       │   └── provider.py          # Provider；定义单次模型请求和客户端关闭接口。
│       ├── star
│       │   ├── base.py              # Star；定义插件基类、生命周期钩子和注册装饰器。
│       │   ├── context.py           # Context；向插件提供共享会话管理器和命令列表。
│       │   ├── filter.py            # HandlerFilter, CommandFilter；定义过滤规则及命令装饰器。
│       │   ├── star_handler.py      # StarHandlerMetadata；保存插件绑定方法、过滤条件和名称。
│       │   └── star_manager.py      # PluginManager；发现、初始化、注册并卸载插件。
│       ├── tools
│       │   └── calculate.py         # 无类；实现两数四则运算并声明计算工具。
│       ├── utils
│       │   └── path_utils.py        # 无类；根据源码位置定位 Mini 数据目录。
│       ├── config.py                # AstrBotConfig；保存模型、平台和网页端口等运行配置。
│       ├── conversation_mgr.py      # ConversationManager；按会话保存、复制和清空内存历史。
│       ├── core_lifecycle.py        # AstrBotCoreLifecycle；装配组件、监管任务并统一清理资源。
│       ├── event_bus.py             # EventBus；消费队列、创建消息任务并按会话加锁。
│       └── initial_loader.py        # InitialLoader；组织配置创建、初始化、运行和退出清理。
├── data
│   └── plugins
│       └── helloworld
│           └── main.py              # MyPlugin；通过三次 yield 演示插件连续回复。
├── tests
│   ├── test_deepseek.py             # DeepSeekProtocolTests, DeepSeekConfigurationTests；验证模型协议与配置。
│   ├── test_event_bus.py            # EventBusTests；验证跨会话并发、同会话顺序和任务收尾。
│   ├── test_filters.py              # CommandMatchingTests, HandlerRegistryTests；验证命令匹配与注册。
│   │                                   # 局部类：DuplicatePlugin。
│   ├── test_flow.py                 # MessageFlowTests；通过命令行验证完整消息处理链路。
│   ├── test_lifecycle.py            # LifecycleTests；验证初始化失败和退出时的资源清理。
│   ├── test_plugins.py              # HelloWorldCommandTests, PluginLifecycleTests, PluginReplyPipelineTests；验证插件加载、生命周期及回复。
│   │                                   # 局部类：CapturingEvent, FailingEvent, StoppingEvent。
│   ├── test_requests.py             # RequestPipelineTests；验证插件请求模型、回复顺序和失败后的历史保护。
│   │                                   # 局部类：CapturingEvent（两个测试分别定义）。
│   ├── test_tools.py                # AgentToolTests；验证工具注入、调用反馈、取消和步数限制。
│   └── test_web_adapter.py          # WebAdapterTests；通过真实 Flask HTTP 请求验证并发、隔离和退出清理。
└── main.py                          # 无类；解析启动参数，选择平台与模型并启动事件循环。                 # 无类；解析命令行参数、选择 Provider 并启动事件循环。
```

<a id="flask-web"></a>

## 11. Flask 网页并发实验

当前页面已升级为“插件学习工作台”，在原有会话和时间线之外增加四个插件实验、目标会话选择及实际插件注册目录。下面的并发实验入口仍然保留；新增插件入口详见 [插件学习指南](PLUGIN_GUIDE.md#在网页中体验同一组机制)。

在仓库根目录执行：

```powershell
& .\mini_astrbot\.venv\Scripts\python.exe -m pip install -r mini_astrbot/requirements.txt
& .\mini_astrbot\.venv\Scripts\python.exe -X utf8 mini_astrbot/main.py --platform web --provider mock
```

macOS / Linux 把解释器路径换成 `mini_astrbot/.venv/bin/python`。浏览器打开 `http://127.0.0.1:6190`；如果端口被占用，增加 `--port 6191`。网页模式通过启动程序的终端按 Ctrl+C 退出，`--demo` 只适用于终端模式。

原有入口仍为 `main.py --provider mock`（默认 `--platform terminal`）；新的浏览器入口是 `main.py --platform web --provider mock`。这里只增加 Mini 的学习页面，父项目的 Dashboard 和 API 不参与运行。

页面默认有 A、B 两个会话，也可以新建更多会话。每个会话都能输入命令、普通聊天和计算请求，上一条消息未结束时仍可继续发送。Mock 模式不请求真实模型。若要使用 DeepSeek，按旧 README 配置密钥，改用 `--provider deepseek`；密钥仍由服务端环境变量读取。

点击“运行对照实验”会按顺序提交三条消息，但每个 HTTP 请求只等待入队，不等待插件执行结束：

| 消息 | 预期观察 |
| --- | --- |
| A：`/helloworld` | 分三次回复，中间分别等待 0.5 秒 |
| A：`/sid` | 等同会话的三条问候全部结束后再回复 |
| B：`/sid` | 可以在 A 等待期间先回复 |

时间线按服务端产生通知的顺序显示“已入队、收到回复、已完成”，保留每次 `yield` 的独立回复。耗时相对于各条消息的提交时刻计算；同会话排队也计入耗时，因此不同消息之间的耗时数值不需要递增。页面每 150ms 拉取一次更新，一次拉取可能展示多条已经产生的通知。

新调用链：

```text
浏览器 POST /api/messages
  → Flask 请求线程
  → asyncio.run_coroutine_threadsafe(WebAdapter.submit(...), 主事件循环)
  → WebMessageEvent → Platform.commit_event() → 共享队列
  → EventBus 会话锁 → 九个顶层阶段组成的流水线
  → WebMessageEvent.send() 发布每次回复
  → 总线设置 completed，适配器发布完成通知
  → 浏览器 GET /api/updates 增量读取并显示
```

Flask 只负责 HTTP，消息处理仍使用原来那一个长期运行的 `asyncio` 事件循环。不得在 Flask 请求中直接操作共享 `asyncio.Queue`，也不能为每条消息调用 `asyncio.run()`。HTTP 服务线程在适配器退出时关闭和回收，模型与插件仍由核心生命周期统一清理。

`session_id` 决定会话历史与锁，`request_id` 区分单条消息，`client_id` 只决定更新回到哪个网页。不同浏览器标签页使用相同 `session_id` 时会共享会话；不同客户端的回复通知分别存储。所有这些数据均在内存中，刷新页面会清空页面显示，重启服务才会清空服务端历史。

Mini 网页接口：

| 接口 | 请求 | 响应 |
| --- | --- | --- |
| `GET /` | 无 | 实验页面 |
| `POST /api/messages` | JSON：`client_id`、`request_id`、`session_id`、`text` | HTTP 202：消息已提交；输入错误为 400，重复消息 ID 为 409 |
| `GET /api/updates` | 查询参数：`client_id`、`after`（初始为 0） | `updates` 通知列表及下一次使用的 `cursor` |

重复提交相同 `request_id` 不会重复处理。更新中的 `reply` 带 `text`，`completed` 带 `error` 和 `stopped`，三种通知都带消息 ID、会话 ID 和 `elapsed_ms`。关闭网页不取消已经入队的消息；模型和插件仍按会话顺序执行。

网页集成测试通过真正的 Flask HTTP 服务验证不同会话并发、同会话排队、会话历史隔离、清空历史、工具示例的提示词、增量游标和退出清理。

```powershell
& .\mini_astrbot\.venv\Scripts\python.exe -X utf8 -m unittest discover -s mini_astrbot/tests -p test_web_adapter.py -v
```
