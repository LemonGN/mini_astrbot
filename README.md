# Mini AstrBot 2.0：可运行的原理学习版

Mini AstrBot 是独立运行的教学版。用一条消息就能跟踪 EventBus 分发、流水线调度、插件执行、Agent 回合和平台发送。项目包含 9 个顶层阶段和 3 个子阶段。

## 快速开始

需要 Python 3.10 或更高版本。在本仓库根目录的 CMD 中安装依赖、设置密钥并启动网页。

```cmd
python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install -r requirements.txt
set "DEEPSEEK_API_KEY=你的 DeepSeek API 密钥"
python -X utf8 main.py --platform web
```

已有 `.venv` 时可直接激活。已经设置密钥时可直接启动。在浏览器打开 <http://127.0.0.1:6190>，发送「你好」，再从「消息时间线」的完成记录展开「阶段轨迹」。要看一次调用的耗时、任务关系和事件字段，请在发送前打开顶部的 [事件追踪](#用事件追踪插件观察执行树) 并点击「开始追踪」。点击「选图」可上传图片并向 DeepSeek 提问，输入 `/image` 可让插件发回示例图。

PowerShell 和 macOS / Linux 的密钥设置见下方。macOS 或 Linux 上用 `python3 -m venv .venv` 创建环境，并用 `.venv/bin/python` 执行安装和启动命令。需要从终端聊天时传入 `--platform terminal`。

白名单、禁用会话、禁用词、限流和群聊设置使用 JSON 配置，修改后重启 Mini。当前只实现内置 Agent，旧配置中的 `third-party-demo` 需要改为 `local`。[配置文件](data/cmd_config.json) · [字段与实验](EVENT_FLOW.md#阶段设置与实验) · [模拟群聊](#模拟群聊)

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
- **Agent 分层任务**。消息任务 T1 运行流水线并发送回复。`AgentSession.run_turn()` 启动 T2 负责本次 Agent 回合，Runner 每轮创建一个 T3 执行单步模型请求与工具处理。T2 把事件写进 `AgentTurn`，T1 读取并发送可见正文。工具可以在平台发送期间继续运行。[三个任务的执行顺序](#8-第四遍跟踪普通聊天和计算)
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

本教学版使用独立的 `astrbot_mini` 包，并提供终端与 Flask 网页适配器、DeepSeek、插件学习示例、工具调用及事件流学习文档。具体提交历史见 [本项目仓库](https://github.com/LemonGN/mini_astrbot)。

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

聊天使用 DeepSeek。缺少密钥或 SDK 时会提示配置错误。模型请求会发送当前会话消息并使用账号的 API 额度。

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
| `/missing` | 私聊中没有插件处理时会交给模型，可能产生 API 费用 |
| 空格后回车 | 唤醒检查停止事件，后续阶段不再执行 |
| `/quit` | 平台停止输入，队列收到结束标记，事件总线退出 |

模型对话保存在内存中，重启程序后清空。开启群消息存档后，平台消息另存到本机 SQLite 数据库。

### 使用技能（Skill）

把技能保存成 `data/skills/briefing/SKILL.md`。插件也可以随附 `data/plugins/<插件>/skills/<技能>/SKILL.md`。技能目录名是注册名，同名时本地技能优先。文件头写用途，正文写具体步骤，例如：

```markdown
---
name: briefing
description: 把一段文本整理成三条要点和一个待确认问题。
---

先提取文本中的事实，再按重要性排列三条要点。最后提出一个原文未说明的问题。
```

在 Mini 根目录运行下面的命令。启停状态保存在 `data/skills.json`，下一轮聊天会重新读取：

```text
python -m astrbot_mini.core.skills list
python -m astrbot_mini.core.skills disable briefing
python -m astrbot_mini.core.skills enable briefing
```

发「请用 briefing 技能整理这段文字……」可观察模型是否调用 `read_skill`。模型先看到技能名称和说明，匹配后再读取正文。`read_skill` 只允许按已启用的技能名读取 `SKILL.md`。 [技能管理器](astrbot_mini/core/skills/skill_manager.py)

### 使用子代理

在 `data/cmd_config.json` 里将 `subagents.enabled` 改为 `true` 后重启。`max_concurrent_agents` 控制同时执行的子代理数，`task_timeout` 是包含排队时间的超时秒数。可发送「请让一个子代理把下面这段文字归纳成三条，等它完成后告诉我结果」。

主 Agent 可以调用 `spawn_agent` 启动后台任务，调用 `wait_agent` 等待结果，或用 `list_agents`、`get_agent_result` 查询。任务结束后，`send_message` 可以在同一个子会话追问，`cancel_agent` 可取消未完成的任务。子代理使用同一个配置的模型、有独立历史，接收主 Agent 明确传入的文本。子代理可以用计算器、已启用的技能，以及不依赖平台事件的工具。Mini 通过工具回收结果，由主 Agent 回复用户。`/reset` 会清理当前主会话的子代理，应用退出会回收全部后台任务。 [子代理会话](astrbot_mini/core/astr_agent_runtime/delegated_session.py) · [子代理服务](astrbot_mini/core/astr_agent_runtime/subagents.py)

## 3. 在网页收发图片

1. 使用默认的内置 Agent（`agent_runner_type` 为 `local`）与 `deepseek-flash` 模型。若设置过其他模型，可在 CMD 中执行 `set "DEEPSEEK_MODEL=deepseek-flash"` 后重启。 [DeepSeek 图像理解文档](https://api-docs.deepseek.com/zh-cn/guides/vision/)
2. 点击会话输入框旁的「选图」。每条消息支持一张 PNG、JPEG、GIF 或 WebP，最大 5 MiB。可同时输入问题，也可直接发送图片，Mini 会请模型描述它。
3. 在同一个会话里可继续追问图片。图片会随会话历史发给 DeepSeek，使用 `/reset` 清理当前会话历史。

发送 `/image` 即可在会话收到插件附带的图片。插件读取同目录的 `sample.png`，用 `event.chain_result([Plain(...), Image(...)])` 产出图文回复，经装饰和发送阶段交给网页。可以把示例文件替换为自己的 PNG。 [发图插件](data/plugins/image_reply/main.py)

### 模拟群聊

在 [data/cmd_config.json](data/cmd_config.json) 的 `provider_ltm_settings` 中，将 `group_icl_enable` 改为 `true`，重启 WebUI。原版和 Mini 都默认关闭群聊上下文和群消息存档。这两项可以单独开启。

1. 点击「新建群聊」，用小林发送「明天五点在东门集合」。不用勾选「@机器人」。这条消息会经过插件监听器，默认模型保持安静。
2. 切换到小周，勾选「@机器人」，发送「几点集合？」。在事件追踪中查看 `Main.decorate_llm_req`，本次提问仍是 `req.prompt`，小林的发言在 `req.extra_user_content_parts` 中。勾选框会生成真正的 `At` 消息段。
3. 新建第二个群聊或切回私聊，观察 `/sid` 和模型请求。两个成员共享 `web:GroupMessage:G1`，不同群和私聊各自隔离。网页模拟群聊使用固定的本地身份，没有连接 QQ。
4. 如需实验长期存档，再开启 `group_message_history_enable` 并重启。用群聊发几条消息后，@机器人 请它「调用 get_group_message_history 查一下谁提到了东门」。是否调用由模型决定。可在追踪中查看工具请求和结果。

**数据保留**　群聊上下文会随提问发给当前模型。开启存档后，入站群消息（含命令）和模型最终答复会写入 `data/platform_message_history.sqlite3`，图片只存占位符。每个群默认保留最近 700 条。重启或 `/reset` 后仍能查到存档。关闭存档会停止记录和查询，已有文件会保留。事件追踪插件的数据另行管理。

对照 [群聊数据流](EVENT_FLOW.md#群聊数据流) 和 [离线测试](tests/test_group_chat.py) 可以分别观察这几种历史的生命周期。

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
    │   ├── astrbot/main.py              # Message listeners and agent hooks
    │   ├── astrbot/group_chat_context.py # Pending group messages
    │   └── builtin_commands/main.py     # Built-in commands
    └── core/
        ├── initial_loader.py           # Initialize before starting tasks / 启动任务前进行初始化
        ├── core_lifecycle.py           # Create and connect components / 创建并连接各组件
        ├── config.py                   # Core settings, defaults, and validation / 核心配置、默认值和校验
        ├── event_bus.py                # Consume the event queue / 消费事件队列
        ├── conversation_mgr.py         # Preserve conversation protocol messages / 保存会话协议消息
        ├── platform_message_history_mgr.py # Store group messages in SQLite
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
        │       └── mock_source.py      # 测试用的确定性响应
        ├── agent_output.py             # 把回合中的可见输出转换成消息链
        ├── astr_agent_runtime/
        │   ├── runtime.py              # 按 UMO 打开主会话
        │   ├── main_session.py         # 准备请求并运行请求钩子
        │   ├── session.py              # 驱动回合并保存历史
        │   └── execution.py            # 将执行器产出写入回合日志
        └── agent/
            ├── runtime.py              # AgentSession、AgentTurn 和可回放的事件日志
            ├── events.py               # 请求、工具、消息和回合事件
            ├── event_stream.py         # 单步任务逐条交付事件，退出时回收任务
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

在配置好 DeepSeek 密钥的终端启动：

```powershell
& .\.venv\Scripts\python.exe -X utf8 main.py --platform terminal
```

输入 `/helloworld`，可以看到类似回复：

```text
bot> [MiniAstrBot] Hello, learner, 你发了 /helloworld!
```

再输入 `/helloworld 你好`，观察 `event.message_str` 怎样包含整条命令。`/helloworld` 由插件处理，无须发起模型请求。最后输入 `/quit`，观察插件销毁过程。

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

### 用事件追踪插件观察执行树

启动 WebUI，点击顶部的「事件追踪」，在新标签页选择「完整追踪 · 含上下文」并点「开始追踪」。回到会话发送「你好」，再选中追踪页里的这条消息。点击函数名展开子节点，打开「显示框架辅助函数」可查看 `_process_stages`、`call_handler`、`present_turn` 和 `execute_native_loop`。发送 `/study 你好` 可观察 Handler 在交出请求后暂停，等下游完成再恢复。

[事件追踪插件](data/plugins/astrbot_plugin_event_inspector/main.py) 移植自 [v1.1.0](https://github.com/LemonGN/astrbot_plugin_event_inspector/tree/e3787b35a0ff0233c1b3d18d4af50e521cfcad99)。Mini 以 AstrBot 4.30.3 的内置 Agent 流程为参照，图里显示实际运行的平台、插件名称和耗时。页面与聊天共用本机端口，本机用户可访问。每次启动时追踪默认关闭，停止追踪会保留记录。摘要、消息和选定的字段或上下文保存在 `data/plugin_data/astrbot_plugin_event_inspector/events.sqlite3`，最多保留 500 条、压缩内容合计 64 MiB。「清空」会停止采集并删除插件保存的全部追踪记录。

### 对照三个任务

源码对照以插件指定的 [AstrBot v4.30.3](https://github.com/AstrBotDevs/AstrBot/tree/v4.30.3/astrbot/core) 为准。Mini 使用独立的包名和 Flask 页面，插件接入层负责定位对应的模块和处理器。执行树记录实际调用，不要求安装插件才能运行消息流水线。

用默认的本地 Agent 配置在私聊发送「你好」。事件经由 EventBus 和六个前置阶段进入 `ProcessStage`，此后会在三个任务之间传递。

| 任务 | 执行顺序 |
| --- | --- |
| T1 消息任务 | `PipelineScheduler.execute()` → `StarRequestSubStage` → `Main.handle_empty_mention` → 第一次尝试装饰和发送 → `AgentRequestSubStage` → `InternalAgentSubStage` → `AgentSession.run_turn()` |
| T2 回合任务 | `NativeAgentSession.execute_turn()` → `MainAgentSession._prepare_turn()` 运行 `Main.decorate_llm_req` 等请求钩子 → `step_until_done()` → 第一轮 `step()`，启动 T3 |
| T3 单步任务 | `_native_step()` → `_recorded_responses()` 请求 Provider → 最终响应触发 `Main.persist_llm_response` 等响应钩子 |
| T2 回合任务继续 | `execute_native_loop()` 写入 `MessageCompleted` 等事件，`_finish_turn()` 提交历史，发布 `TurnFinished` |
| T1 消息任务继续 | `present_turn()` 读取可见回复 → 装饰 → 发送 → 运行 `Main.after_message_sent` 等钩子 → 检查回合结果 → 处理阶段耗尽后再访问一次下游 |

`ResultDecorateStage` 和 `RespondStage` 各进入三次。第一次是内置监听器处理普通文本时交出的空信号，第二次有模型回复并实际发送，第三次是 `ProcessStage` 耗尽后顺序访问下游，此时结果已经清理。网页的「阶段轨迹」按进入顺序保留重复项。可以对照 [事件流学习指南](EVENT_FLOW.md#10-agent-与工具模型请求如何返回插件) 和 [「你好」的回归测试](tests/test_stages.py)。

计算请求：

```text
输入“请调用 calculate 工具计算 12 + 30”
  → 第一次调用 Provider：模型返回 calculate 工具请求，若同时有正文写入回合日志，供 T1 发送
  → Agent 执行计算工具：得到 42
  → 将工具请求和工具结果加入本次请求的消息列表
  → 第二次调用 Provider：读取工具结果，得到最终文本
  → T2 提交完整历史，T1 根据回合日志发送最终回复
```

如果 DeepSeek 选择调用计算工具，终端会出现类似日志。

```text
[agent] 第 1/4 轮，正在请求模型响应。
[tool] 模型请求调用工具 calculate。
[tool] 工具处理结果：12 + 30 = 42
[agent] 第 2/4 轮，正在请求模型响应。
[agent] 收到最终回复，工具循环结束。
```

Provider 负责请求模型并转换响应，Agent 负责执行工具和继续循环。DeepSeek Provider 使用 `AsyncOpenAI` 调用 `chat.completions.create()`。

重点观察三种消息：`user` 是用户输入，带 `tool_calls` 的 `assistant` 是模型的工具请求，带 `tool_call_id` 的 `tool` 是对应工具结果。模型响应可能一次包含多个工具请求，Agent 会逐个执行并回传结果。

启用思考模式并携带工具参数时，DeepSeek 要求后续请求完整保留先前响应的 `reasoning_content`。因此历史不再只保存用户输入和最终文本，还保留思考字段、工具请求及工具结果。它们用于继续 API 对话；终端展示中间和最终回复的正文，以及执行位置。详见 [DeepSeek 思考模式的工具调用说明](https://api-docs.deepseek.com/guides/thinking_mode/)。

## 9. 哪些地方做了教学简化

| 原项目 | 本示例 |
| --- | --- |
| 多种聊天平台 | 终端适配器和 Flask 网页适配器 |
| 按消息来源选择配置和流水线 | 一个配置、一条流水线 |
| 消息处理可并发，内置 Agent 使用会话锁 | EventBus 并发分发。相同 UMO 的 Agent 回合串行，插件命令和平台发送在锁外执行 |
| 完整消息链和多媒体 | 支持提及、引用、图片和录音等消息段，WebUI 可上传和显示图片 |
| 多阶段、支持异步生成器的流水线 | 9 个顶层阶段、3 个子阶段，按插件和 Agent 的产出递归执行下游 |
| 插件目录扫描、多种过滤器、事件钩子 | 扫描插件目录，支持命令、正则、消息类型、权限、常见事件钩子和插件工具 |
| 多家真实模型服务、MCP 等 | DeepSeek Provider 和计算工具 |
| 数据库、压缩策略 | 内存保存完整对话协议消息，不压缩或持久化 |
| WebUI 和运行策略 | 本地学习工作台，白名单、会话禁用、关键词拦截和限流通过 JSON 配置 |

终端在上一条消息处理完后读取下一条输入。可以用网页的多会话面板观察并发。计算工具接受两个数的四则运算，例如 `-3.5 * 2`。

## 10. 三个小练习

1. 在 `data/plugins/helloworld/main.py` 的插件类增加 `@filter.command("ping")` 方法，使用 `yield event.plain_result("pong")`。重启后输入 `/ping`，观察它为什么不调用模型；再连续 `yield` 两条不同结果，观察发送顺序。
2. 修改 `core/config.py` 的 `bot_name`，观察命令和聊天回复为什么一起变化；确认历史里保存的是装饰前的回复。
3. 临时把 `max_agent_steps` 改为 `1`，用 `--provider deepseek` 启动并请求模型使用 `calculate`。如果模型返回工具调用，观察工具结果写入后，Agent 怎样禁用工具并再请求一次总结。实验后改回 `4`。

读完后，再打开原项目中的同名文件，对比被省略的部分。这里支持插件异步生成器的基本转发过程，原项目还有更多阶段、事件钩子和调度细节。

## 11. 运行行为验证

```powershell
& .\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

测试覆盖三层任务的执行顺序、三次进入发送阶段时的结果状态、插件回复、会话历史、工具调用和取消清理。安装 `requirements.txt` 后即可运行，API 协议用例使用本地模拟响应。
