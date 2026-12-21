# Mini AstrBot 2.0：可运行的原理学习版

Mini AstrBot 是独立运行的教学版。用一条消息就能跟踪 EventBus 分发、流水线调度、插件执行、Agent 回合和平台发送。项目包含 9 个顶层阶段和 4 个子阶段。

## 快速开始

需要 Python 3.10 或更高版本。在本仓库根目录运行以下 PowerShell 命令，即可用 Mock Provider 在网页上体验流程。

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -X utf8 main.py --platform web --provider mock
```

在浏览器打开 <http://127.0.0.1:6190>，发送「你好」，再从「消息时间线」的完成记录展开「阶段轨迹」。也可以输入 `/helloworld` 看插件逐条回复，或输入 `/ask 请解释加法` 看插件怎样把请求交给 Agent。

macOS 或 Linux 上用 `python3 -m venv .venv` 创建环境，并用 `.venv/bin/python` 执行安装和启动命令。终端模式传入 `--platform terminal --provider mock`，自动演示传入 `--platform terminal --demo`。

白名单、禁用会话、禁用词、限流和 Agent 分支使用 JSON 配置，修改后重启 Mini。[配置文件](data/cmd_config.json) · [字段与实验](EVENT_FLOW.md#阶段设置与实验)

> **插件开发从 [插件学习指南](PLUGIN_GUIDE.md) 开始。** 当前已支持类型化命令参数、别名与嵌套指令组、权限/消息类型/正则/自定义过滤器、优先级、配置文件、常用生命周期与模型钩子、插件 LLM 工具。三个新例子位于 `data/plugins/commands_lab`、`events_lab`、`llm_lab`。
>
> 消息怎样分支、各层 `yield` 怎样恢复、递归和停止发生在哪里，见 [事件流学习指南](EVENT_FLOW.md)。
>
> 本次插件机制改进及中文注释调整的记录见 [改动总结](PLUGIN_CHANGES.md)。
>
> 网页学习工作台可以选择目标会话、运行插件实验，并查看实际加载的命令、参数、过滤器、钩子和工具。[网页并发实验](README_ARCHITECTURE.md#flask-web)

## 第四次调整

- **流水线**。顶层阶段从 4 个增加到 9 个，在唤醒检查和业务处理之间加入白名单、会话状态、限流、内容安全和预处理。进入 `ProcessStage` 后，先处理匹配的插件，再按条件进入 Agent 分支。[阶段顺序](astrbot_mini/core/pipeline/stage_order.py) · [流水线配置](data/cmd_config.json)
- **两类消息对象**。平台收到的文本、提及、引用和图片等由 `BaseMessageComponent` 的子类表示，插件可以通过 `event.get_messages()` 读取，并用 `event.chain_result(...)` 构造回复。发给模型的历史、工具请求和工具结果由 Agent 的 `Message` 表示。[平台消息段](astrbot_mini/core/message/components.py) · [模型消息](astrbot_mini/core/agent/message.py)
- **Agent 分层任务**。消息任务 T1 运行流水线并发送回复。`AgentSession.run_turn()` 启动 T2 负责本次 Agent 回合，Runner 每轮创建一个 T3 执行单步模型请求与工具处理。如果模型在工具调用前给出可发送的正文，Agent 可以先交给 T1 发送，再继续处理该轮工具。[三个任务的执行顺序](#8-第四遍跟踪普通聊天和计算)
- **阶段轨迹**。终端日志和 WebUI 时间线按实际进入顺序保留阶段名称及重复项。以私聊「你好」产生一条普通回复为例，装饰和发送阶段各进入三次，只有携带模型回复的那一次实际发送。[事件流指南](EVENT_FLOW.md) · [回归测试](tests/test_stages.py)

## 开源协议与来源

本项目采用 **GNU Affero General Public License v3.0 或后续版本（AGPL-3.0-or-later）**，完整条款见 [LICENSE](LICENSE)。在遵守该协议的前提下，你可以使用、修改和再分发本项目。

Mini AstrBot 是由 LemonGN 维护的独立教学改编项目，参考 [AstrBot](https://github.com/AstrBotDevs/AstrBot) 的架构与接口，并移植、简化了 [Soulter/helloworld](https://github.com/Soulter/helloworld) 插件示例。它不是 AstrBot 官方发行版，也不保证兼容全部原版插件。

上游版权声明保留如下，相关代码的版权仍归原作者及贡献者所有：

```text
AstrBot: Copyright (C) 2022-2099 Soulter
Hello World plugin: Copyright (C) 2022-2099 AstrBot Plugin Authors
Mini AstrBot original additions and modifications: Copyright (C) 2026 LemonGN
SPDX-License-Identifier: AGPL-3.0-or-later
```

修改说明（2026-12-13）：本教学版使用独立的 `astrbot_mini` 包，精简原版组件，并提供终端与 Flask 网页适配器、DeepSeek 与 Mock Provider、插件学习示例、工具调用及事件流学习文档。具体提交历史见 [本项目仓库](https://github.com/LemonGN/mini_astrbot)。

本程序是自由软件，你可以按照自由软件基金会发布的 GNU AGPL 第 3 版，或自行选择的任何后续版本，重新分发和修改它。本程序不提供任何担保，包括适销性或特定用途适用性的默示担保；详情以 LICENSE 为准。单独安装的第三方依赖保留各自的许可证。

再分发时应保留许可证及相关版权、修改和无担保声明。通过网络提供修改版服务时，应按 AGPL 第 13 条向交互用户提供该运行版本的完整对应源码。网页页脚提供源码与许可证入口；部署自行修改的版本时，请将源码链接更新为实际运行版本的对应源码地址。

## 1. 安装 SDK 并配置 DeepSeek

按快速开始安装依赖后，在同一个 PowerShell 窗口设置密钥。

```powershell
$env:DEEPSEEK_API_KEY = "你的 DeepSeek API 密钥"
```

请替换密钥占位内容。密钥只通过环境变量读取，不写入示例源码，也不会打印在运行日志中。PowerShell 中的这项设置只对当前窗口和它启动的进程生效。

macOS 或 Linux 使用以下命令。

```bash
export DEEPSEEK_API_KEY="你的 DeepSeek API 密钥"
```

当前默认参数与提供的调用示例一致：

| 参数 | 默认值 |
| --- | --- |
| API 地址 | `https://api.deepseek.com` |
| 模型 | `deepseek-flash` |
| 思考模式 | `extra_body={"thinking": {"type": "enabled"}}` |
| 思考强度 | `reasoning_effort="high"` |
| 返回方式 | `stream=False` |

如果要换成自己账号支持的其他 DeepSeek 模型，可在启动前设置 `$env:DEEPSEEK_MODEL = "模型名称"`。参数说明见 [DeepSeek 官方文档](https://api-docs.deepseek.com/) 和 [思考模式文档](https://api-docs.deepseek.com/guides/thinking_mode/)。

## 2. 与真实模型聊天

在配置好环境变量的同一个 PowerShell 窗口中启动：

```powershell
& .\.venv\Scripts\python.exe -X utf8 main.py --platform terminal --provider deepseek
```

默认选择 DeepSeek，也可以显式添加 `--provider deepseek`。缺少密钥或 SDK 时会提示配置错误，不会悄悄切换到模拟模型。真实聊天会向 DeepSeek 发送当前会话消息并使用账号的 API 额度。

依次输入：

```text
/help
/sid
/helloworld
你好，我叫小明
我刚才说了什么？
请调用 calculate 工具计算 12 + 30
请调用 calculate 工具计算 -3.5 * 2
请调用 calculate 工具计算 10 / 0
/reset
这是新对话吗？
/quit
```

| 输入 | 观察重点 |
| --- | --- |
| `/sid` | 命令处理器准备结果，后续阶段统一发送；没有模型调用 |
| `/helloworld` | 调用独立插件的异步生成器，通过 `yield` 产出回复；没有模型调用 |
| 两句普通消息 | 第二条请求会加载前面的会话消息 |
| 请求调用 `calculate` | 模型决定是否调用工具；Agent 执行，模型读取工具结果后回复 |
| 请求计算 `10 / 0` | 工具错误作为结果交给模型，程序仍可继续运行 |
| `/reset` | 通过插件访问会话管理器；下一次聊天的历史条数回到 0 |
| `/missing` | 未知命令直接得到提示，不会交给模型 |
| 空格后回车 | 唤醒检查停止事件，后续阶段不再执行 |
| `/quit` | 平台停止输入，队列收到结束标记，事件总线退出 |

会话只保存在内存中，重启程序后会清空。

## 3. 离线演示与模拟聊天

自动演示使用本地 Mock Provider，无需密钥。以下命令在本仓库根目录执行。

```powershell
& .\.venv\Scripts\python.exe -X utf8 main.py --platform terminal --demo
```

`--demo` 默认使用模拟 Provider，自动演示命令、普通对话、历史上下文、插件发起模型请求、清空历史、未知命令、空消息和退出，无需访问真实 API。

也可以自己输入消息：

```powershell
& .\.venv\Scripts\python.exe -X utf8 main.py --platform terminal --provider mock
```

模拟 Provider 会复述用户输入，并在后续回复里提及上一条消息。想观察计算工具的往返，可以使用 DeepSeek 并输入「请使用 calculate 工具计算 12 + 30」。模型返回工具调用后，Agent 才会执行。

如果主动指定 `--demo --provider deepseek`，自动演示也会请求真实 API。日常学习建议先使用默认的离线演示。

`-X utf8` 让终端重定向输出时也使用 UTF-8。

## 4. 目录与原项目的对应关系

内层包使用 `astrbot_mini`，便于和原项目的 `astrbot` 区分。

```text
mini_astrbot/
├── main.py                             # Entry point and provider selection / 入口点与 provider 选择
├── README.md                           # Learning guide / 学习指南
├── requirements.txt                    # OpenAI SDK for the DeepSeek API / DeepSeek API 所需的 OpenAI SDK
├── tests/                              # Offline behavior and API protocol tests / 离线行为与 API 协议测试
├── data/plugins/helloworld/main.py      # Independent plugin ported from the root example / 从根目录示例移植过来的独立插件
└── astrbot_mini/
    ├── api/                            # Small public interfaces for plugin authors / 面向插件作者的小型公共接口
    │   ├── event.py                    # Event, result, and command filter exports / 导出 Event、result 和命令过滤器
    │   └── star.py                     # Star, Context, and register exports / 导出 Star、Context 和 register
    ├── builtin_stars/
    │   └── builtin_commands/main.py     # 内置命令和空提及监听器
    └── core/
        ├── initial_loader.py           # Initialize before starting tasks / 启动任务前进行初始化
        ├── core_lifecycle.py           # Create and connect components / 创建并连接各组件
        ├── config.py                   # Core settings, defaults, and validation / 核心配置、默认值和校验
        ├── event_bus.py                # Consume the event queue / 消费事件队列
        ├── conversation_mgr.py         # Preserve conversation protocol messages / 保存会话协议消息
        ├── message/
        │   ├── components.py           # 文本、提及、图片等消息段
        │   └── message_event_result.py # Platform-independent reply data / 与平台无关的回复数据
        ├── platform/
        │   ├── manager.py              # Platform manager / 平台管理器
        │   ├── platform.py             # Submit events to the queue / 将事件提交到队列
        │   ├── astrbot_message.py      # Normalized incoming messages / 规范化后的入站消息
        │   ├── astr_message_event.py   # Input and processing state / 输入与处理状态
        │   └── sources/terminal/
        │       ├── terminal_adapter.py # Convert terminal input to events / 将终端输入转换为事件
        │       └── terminal_event.py   # Deliver replies to the terminal / 将回复发送到终端
        ├── star/
        │   ├── base.py                 # Star plugin base class / Star 插件基类
        │   ├── context.py              # Services available to plugins / 插件可用的服务
        │   ├── filter.py               # Attach command metadata / 附加命令元数据
        │   └── star_manager.py         # Discover, instantiate, and initialize plugins / 发现、实例化并初始化插件
        ├── pipeline/
        │   ├── context.py              # Services available to stages / 各阶段可用的服务
        │   ├── stage.py                # Stage interface / Stage 接口
        │   ├── stage_order.py          # Explicit execution order / 显式的执行顺序
        │   ├── scheduler.py            # Forward yielded results to later stages / 将产出的结果转发给后续阶段
        │   ├── waking_check/stage.py   # Reject empty input and match commands / 拒绝空输入并匹配命令
        │   ├── process_stage/stage.py  # Route to a plugin or the agent / 路由到插件或 agent
        │   ├── result_decorate/stage.py# Add the bot name to a reply / 在回复中添加 bot 名称
        │   └── respond/stage.py        # Send the prepared result / 发送准备好的结果
        ├── provider/
        │   ├── provider.py             # Model service interface / 模型服务接口
        │   ├── entities.py             # Text responses and tool requests / 文本响应与工具请求
        │   ├── manager.py              # Create the selected provider / 创建所选的 provider
        │   └── sources/
        │       ├── deepseek_source.py  # Real API calls through AsyncOpenAI / 通过 AsyncOpenAI 进行真实 API 调用
        │       └── mock_source.py      # Deterministic offline responses / 确定性的离线响应
        └── agent/
            ├── event_stream.py         # 逐条交付响应，关闭时回收子任务
            ├── main_session.py         # 准备请求、运行模型钩子并保存历史
            ├── native_session.py       # 启动并驱动本地 Agent 回合
            └── runners/
                └── tool_loop_agent_runner.py # 逐轮请求模型并执行工具
```

## 5. 第一遍只看启动过程

按顺序打开：

1. `main.py`：`asyncio.run()` 创建事件循环并运行入口协程。
2. `core/initial_loader.py`：先调用 `initialize()`，再调用 `start()`。
3. `core/core_lifecycle.py`：观察组件怎样被创建，以及同一个队列怎样交给平台和事件总线。
4. `core/provider/manager.py`：观察配置怎样决定使用 DeepSeek 还是模拟 Provider。

重点理解：类的实例只是准备好的对象；调用并等待协程，或把它创建成任务后，才会执行相关异步流程。

生命周期启动事件总线任务后，终端适配器接收输入。适配器将事件放入队列，然后等待这个事件处理完毕。事件总线得到执行机会，从队列取出事件交给调度器。

## 6. 第二遍跟踪 `/sid`

```text
TerminalAdapter.run()
  → AstrBotMessage → TerminalMessageEvent
  → Platform.commit_event()
  → asyncio.Queue
  → EventBus.dispatch()
  → PipelineScheduler.execute()
  → WakingCheckStage：找到 sid 对应的处理函数
  → ProcessStage：调用插件 Main.sid()
  → event.set_result()：只保存结果
  → ResultDecorateStage：加上 [MiniAstrBot]
  → RespondStage：调用 event.send()
  → TerminalMessageEvent.send()：打印结果
```

在这些位置打断点，观察 `event.message_obj`、`event.get_extra("activated_handlers")`、`event.result` 和 `event.stopped`。

`@command("sid")` 在模块导入、类创建时给函数附加元数据。插件管理器随后收集这些函数；它不会在注册时执行命令。真正的调用发生在消息进入 `ProcessStage` 时。

## 7. 体验独立的 Hello World 插件

原来已有的 `/help`、`/sid` 和 `/reset` 是内置插件。现在还可以查看 `data/plugins/helloworld/main.py`：它是从原项目根目录的 `helloworld/main.py` 移植的小插件，原始文件保留不变。

先以离线模式启动，无须配置 DeepSeek 密钥：

```powershell
& .\.venv\Scripts\python.exe -X utf8 main.py --platform terminal --provider mock
```

输入 `/helloworld`，可以看到类似回复：

```text
bot> [MiniAstrBot] Hello, learner, 你发了 /helloworld!
```

再输入 `/helloworld 你好`，观察 `event.message_str` 怎样包含整条命令。最后输入 `/quit`，观察插件销毁过程。在已经配置密钥的窗口中，去掉 `--provider mock` 就能使用真实 DeepSeek；`/helloworld` 仍由插件处理，不调用模型。

对照原脚本阅读这几个对应点：

| 原示例概念 | Mini 中的实现与观察点 |
| --- | --- |
| `from astrbot.api...` | 改为 `from astrbot_mini.api...`，使用 Mini 的公共接口 |
| `@register(...)` | 给插件类附加名称、作者、说明和版本元数据 |
| `class MyPlugin(Star)` | 继承插件基类，获得 `self.context` |
| `initialize()` | 插件管理器实例化后自动等待它执行 |
| `@filter.command("helloworld")` | 给处理函数附加命令信息，消息到来后进行匹配 |
| `event.get_sender_name()` | 读取终端示例的发送者名称 `learner` |
| `event.message_str` | 读取当前消息文本 |
| `event.get_messages()` | 读取按顺序排列的消息段，例如 `Plain` 和 `At` |
| `yield event.plain_result(...)` | 产出回复结果，让框架继续执行装饰和发送 |
| `terminate()` | 退出时自动等待它执行，然后关闭模型客户端 |

完整链路是：

```text
PluginManager 扫描 data/plugins/*/main.py
  → 导入模块：@register 和 @filter.command 附加元数据
  → 创建插件实例，等待 initialize()
  → 注册 helloworld 命令
  → 用户发送 /helloworld
  → WakingCheckStage 匹配处理函数
  → ProcessStage 迭代处理函数的异步生成器
  → yield 得到 MessageEventResult
  → 调度器运行 ResultDecorateStage 和 RespondStage
  → 返回生成器，继续执行 yield 后面的代码
  → 退出时等待 terminate()
```

建议在 `star_manager.py`、插件的 `initialize()`、`helloworld()`、`terminate()` 和 `RespondStage.process()` 打断点。特别观察：导入和注册命令时不会执行 `helloworld()`，真正的执行发生在消息匹配以后；`yield` 产出结果时，也没有在插件函数里直接打印机器人回复。

这个移植使用 Mini 的插件接口。插件管理器读取可选的 `metadata.yaml`，并收集装饰器声明的命令、监听器、钩子和工具。修改插件源码后需要重新启动程序。

## 8. 第四遍跟踪普通聊天和计算

用默认的本地 Agent 配置和 Mock Provider 发送「你好」。事件经由 EventBus 和六个前置阶段进入 `ProcessStage`，此后会在三个任务之间传递。

| 任务 | 执行顺序 |
| --- | --- |
| T1 消息任务 | `PipelineScheduler.execute()` → `StarRequestSubStage` → `Main.handle_empty_mention` → 第一次尝试装饰和发送 → `AgentRequestSubStage` → `InternalAgentSubStage` → `AgentSession.run_turn()` |
| T2 回合任务 | `NativeAgentSession.execute_turn()` → `MainAgentSession._prepare_turn()` 运行请求钩子 → `step_until_done()` → 第一轮 `step()`，启动 T3 |
| T3 单步任务 | `_native_step()` → `_recorded_responses()` 请求 Provider → `persist_llm_response()` 运行响应钩子并保存历史 |
| T2 回合任务继续 | `_finish_turn()` 把最终响应交回 T1 |
| T1 消息任务继续 | 装饰回复 → 发送 → 运行发送后钩子 → 处理阶段耗尽后，再尝试一次装饰和发送 |

`ResultDecorateStage` 和 `RespondStage` 各进入三次。第一次是内置监听器处理普通文本时交出的空信号，第二次有模型回复并实际发送，第三次是 `ProcessStage` 耗尽后顺序访问下游，此时结果已经清理。网页的「阶段轨迹」按进入顺序保留重复项。可以对照 [事件流学习指南](EVENT_FLOW.md#10-agent-与工具模型请求如何返回插件) 和 [「你好」的回归测试](tests/test_stages.py)。

计算请求：

```text
输入“请调用 calculate 工具计算 12 + 30”
  → 第一次调用 Provider：模型返回 calculate 工具请求，若同时有正文先发送正文
  → Agent 执行计算工具：得到 42
  → 将工具请求和工具结果加入本次请求的消息列表
  → 第二次调用 Provider：读取工具结果，得到最终文本
  → 保存完整消息记录 → 发送最终回复
```

如果 DeepSeek 选择调用计算工具，终端会出现类似日志。

```text
[agent] Step 1/4: requesting model response.
[tool] Requested calculate
[tool] Result: 12 + 30 = 42
[agent] Step 2/4: requesting model response.
[agent] Final reply received; agent loop completed.
```

Provider 负责请求模型并转换响应，Agent 负责执行工具和继续循环。DeepSeek Provider 使用 `AsyncOpenAI` 调用 `chat.completions.create()`。Mock Provider 复述输入并演示历史读取。

重点观察三种消息：`user` 是用户输入，带 `tool_calls` 的 `assistant` 是模型的工具请求，带 `tool_call_id` 的 `tool` 是对应工具结果。模型响应可能一次包含多个工具请求，Agent 会逐个执行并回传结果。

启用思考模式并携带工具参数时，DeepSeek 要求后续请求完整保留先前响应的 `reasoning_content`。因此历史不再只保存用户输入和最终文本，还保留思考字段、工具请求及工具结果。它们用于继续 API 对话；终端展示中间和最终回复的正文，以及执行位置。详见 [DeepSeek 思考模式的工具调用说明](https://api-docs.deepseek.com/guides/thinking_mode/)。

## 9. 哪些地方做了教学简化

| 原项目 | 本示例 |
| --- | --- |
| 多种聊天平台 | 终端适配器和 Flask 网页适配器 |
| 按消息来源选择配置和流水线 | 一个配置、一条流水线 |
| 消息处理可并发，内置 Agent 使用会话锁 | EventBus 按统一会话标识加锁。同一会话顺序处理，不同会话可并发 |
| 完整消息链和多媒体 | 消息段和文本展示，支持传递提及、引用、图片和录音等结构 |
| 多阶段、支持异步生成器的流水线 | 9 个顶层阶段、4 个子阶段，按插件和 Agent 的产出递归执行下游 |
| 插件目录扫描、多种过滤器、事件钩子 | 扫描插件目录，支持命令、正则、消息类型、权限、常见事件钩子和插件工具 |
| 多家真实模型服务、MCP 等 | DeepSeek Provider、离线模拟 Provider 和计算工具 |
| 数据库、压缩策略 | 内存保存完整对话协议消息，不压缩或持久化 |
| WebUI 和运行策略 | 本地学习工作台，白名单、会话禁用、关键词拦截和限流通过 JSON 配置 |

终端在上一条消息处理完后读取下一条输入。可以用网页的多会话面板观察并发。计算工具接受两个数的四则运算，例如 `-3.5 * 2`。

## 10. 三个小练习

1. 在 `data/plugins/helloworld/main.py` 的插件类增加 `@filter.command("ping")` 方法，使用 `yield event.plain_result("pong")`。重启后输入 `/ping`，观察它为什么不调用模型；再连续 `yield` 两条不同结果，观察发送顺序。
2. 修改 `core/config.py` 的 `bot_name`，观察命令和聊天回复为什么一起变化；确认历史里保存的是装饰前的回复。
3. 临时把 `max_agent_steps` 改为 `1`，用 `--provider deepseek` 启动并请求模型使用 `calculate`。如果模型返回工具调用，观察工具结果写入后，Agent 怎样报告步数上限。实验后改回 `4`。

读完后，再打开原项目中的同名文件，对比被省略的部分。这里支持插件异步生成器的基本转发过程，原项目还有更多阶段、事件钩子和调度细节。

## 11. 运行行为验证

```powershell
& .\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

测试覆盖三层任务的执行顺序、三次进入发送阶段时的结果状态、插件回复、会话历史、工具调用和取消清理。安装 `requirements.txt` 后即可运行，API 协议用例使用本地模拟响应。
