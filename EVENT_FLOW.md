# Mini AstrBot 事件流学习指南

本文按当前 `mini_astrbot` 源码梳理消息的进入、分支、产出、恢复和结束过程。它是一份 Mini 的学习文档；原版 AstrBot 的具体实现应另行对照。

如果主要想理解 `yield / return`，建议先读 [语法边界](#2-先分清调用awaityieldreturn)、[调度器递归](#5-九个顶层阶段与真正的递归)、[各层产出](#9-yield-在哪一层携带数据) 和 [完整例子](#12-用当前插件逐步走几条完整路径)，再按需要查阅其他部分。

阅读时先记住三件事：

1. 一条消息对应一个 `event` 对象，当前消息的各阶段共享这个对象。
2. 回复通常保存在 `event.result` 中；外层的 `yield None` 主要传递“可以运行下游了”的控制信号。
3. `PipelineScheduler.execute()` 调用 `_process_stages()`，后者负责递归；插件与各子阶段之间主要是嵌套的异步生成器迭代。

## 1. 源码阅读地图

下列路径均相对于本文件所在的 `mini_astrbot` 目录。

| 关注点 | 源码 |
| --- | --- |
| 先初始化、再启动、最终清理 | [initial_loader.py](astrbot_mini/core/initial_loader.py)、[core_lifecycle.py](astrbot_mini/core/core_lifecycle.py) |
| 输入转换成事件并入队 | [platform.py](astrbot_mini/core/platform/platform.py)、[terminal_adapter.py](astrbot_mini/core/platform/sources/terminal/terminal_adapter.py)、[web_adapter.py](astrbot_mini/core/platform/sources/web/web_adapter.py) |
| 队列、事件任务、完成通知 | [event_bus.py](astrbot_mini/core/event_bus.py) |
| 回合调度、会话锁与事件日志 | [agent/runtime.py](astrbot_mini/core/agent/runtime.py)、[agent_output.py](astrbot_mini/core/agent_output.py) |
| 共享消息状态与结果接口 | [astr_message_event.py](astrbot_mini/core/platform/astr_message_event.py)、[message_event_result.py](astrbot_mini/core/message/message_event_result.py) |
| 装饰器声明、命令参数、指令组 | [filter.py](astrbot_mini/core/star/filter.py) |
| 插件加载、处理器注册与优先级、协程钩子 | [star_manager.py](astrbot_mini/core/star/star_manager.py)、[star_handler.py](astrbot_mini/core/star/star_handler.py) |
| 九个顶层阶段与递归调度 | [stage_order.py](astrbot_mini/core/pipeline/stage_order.py)、[scheduler.py](astrbot_mini/core/pipeline/scheduler.py) |
| 匹配处理器、解析参数、组帮助 | [waking_check/stage.py](astrbot_mini/core/pipeline/waking_check/stage.py) |
| 插件、默认聊天的分流 | [process_stage/stage.py](astrbot_mini/core/pipeline/process_stage/stage.py) |
| 调用插件并接收它的产出 | [star_request.py](astrbot_mini/core/pipeline/process_stage/method/star_request.py) |
| Agent 分派、历史和模型钩子 | [agent_request.py](astrbot_mini/core/pipeline/process_stage/method/agent_request.py)、[internal.py](astrbot_mini/core/pipeline/process_stage/method/agent_sub_stages/internal.py) |
| 模型与工具循环、事件注入 | [tool_loop_agent_runner.py](astrbot_mini/core/agent/runners/tool_loop_agent_runner.py)、[agent/tool.py](astrbot_mini/core/agent/tool.py) |
| 装饰与实际发送 | [result_decorate/stage.py](astrbot_mini/core/pipeline/result_decorate/stage.py)、[respond/stage.py](astrbot_mini/core/pipeline/respond/stage.py) |

## 2. 先分清调用、await、yield、return

### 2.1 调用 async def 不等于已经执行完函数体

```python
outputs = call_handler(event, metadata.handler, **parameters)
```

这一步绑定参数、取得返回对象。后面怎样驱动，取决于函数类型：

| 方法写法 | 调用后得到什么 | 怎样驱动 |
| --- | --- | --- |
| `async def`，没有 `yield` | 协程对象 | `await output` |
| `async def`，包含 `yield` | 异步生成器对象 | `async for result in output` |

例如 `EventsLab.annotate()` 是普通协程；`AdditionPlugin.add()` 是异步生成器。异步生成器不能直接交给 `await` 等待完成。

### 2.2 各种控制语句的边界

| 写法 | 当前这一层发生什么 | 不要误解为 |
| --- | --- | --- |
| `await coroutine` | 驱动并等待协程完成，再继续下一行；等待期间其他任务可能获得运行机会 | 必然开启新线程 |
| `yield value` | 把一个值交给直接消费当前生成器的外层，然后暂停 | 一次穿透所有外层，或自动发送消息 |
| `yield` / `yield None` | 产出 `None` 后暂停，之后仍可能恢复 | 结束生成器 |
| 普通协程的 `return value` | 结束协程，结果交给等待它的调用方 | 自动终止整条消息 |
| 异步生成器的 `return` | 结束这个生成器，外层 `async for` 不再取得新项 | 暂停后还能继续普通业务代码 |
| `continue` | 跳到当前循环的下一项 | 跳过所有后续阶段 |
| `break` | 退出当前循环 | 自动完成所有嵌套生成器的清理 |
| `event.stop_event()` | 设置消息的停止传播标志，框架在检查点停止后续处理 | 立即发送回复，或设置消息完成通知 |

异步生成器可以使用不带值的 `return`，不能用 `return result` 返回一个最终值。要交出数据，应使用 `yield result`。

## 3. 启动：先登记处理器，再接收消息

白话启动顺序：

```text
InitialLoader 创建生命周期对象
    → 创建共享队列、会话管理器
    → 初始化 Provider
    → PluginManager.reload() 加载插件
        → 导入模块，执行装饰器，附加声明信息
        → 创建插件实例
        → 收集工具、指令组、处理器与过滤条件
        → 绑定命令方法
        → await 当前插件.initialize()
        → 所有插件加载完后，按 priority 从高到低排列处理器
    → 组装共享 Provider 和 Agent 运行时，每个回合单独创建 Runner
    → 初始化九个流水线阶段
    → 创建事件总线，初始化平台适配器
    → call_event(OnAstrBotLoadedEvent)
    → initialize() 完成
    → start() 为总线和平台创建运行任务
```

`@filter.command(...)`、`@filter.regex(...)` 等装饰器在加载时只登记声明，不处理用户消息。正常启动流程中，加载完成钩子在整体装配完成后分发一次，此时输入运行任务尚未启动。

## 4. 输入：从一段文本到一个消息任务

### 4.1 进入事件队列

```text
终端或网页收到输入
    → AstrBotMessage：保存文本、发送者、会话、消息类型
    → TerminalMessageEvent / WebMessageEvent
    → Platform.commit_event(event)
    → 共享 asyncio.Queue
```

`commit_event()` 只调用 `put_nowait()` 入队，不直接执行插件，也不保证处理已经完成。

终端输入层识别 `/quit` 后直接结束输入，不把它作为插件命令入队。WebUI 的普通消息提交不经过终端的这段 `/quit` 判断。

### 4.2 EventBus 创建并监管任务

```text
dispatch() 从队列取出 event
    → create_task(scheduler.execute(event))
    → 保存任务与事件的对应关系
    → 注册任务完成回调
    → 继续从队列取下一条消息
```

`PipelineScheduler.execute()` 在活动事件表中登记当前任务，绑定 `current_event` 后开始处理。相同 UMO 的事件可以同时匹配插件。需要模型回复时，回合任务才进入 `AgentSession` 的执行锁，依次读取历史、运行工具循环、提交历史。`/reset` 可以取消同会话正在处理的其他消息。

终端适配器每提交一条消息就等待 `event.completed`；WebUI 提交成功后可以先返回，回复和完成状态通过通知流持续提供。

## 5. 九个顶层阶段与真正的递归

| 下标 | 阶段 | 主要职责 | 方法类型 |
| --- | --- | --- | --- |
| 0 | `WakingCheckStage` | 规范输入、分配角色、选择处理器、解析参数 | 普通协程 |
| 1 | `WhitelistCheckStage` | 检查会话键或群 ID 是否在允许名单内 | 普通协程 |
| 2 | `SessionStatusCheckStage` | 根据会话键停止被禁用的会话 | 普通协程 |
| 3 | `RateLimitStage` | 用每会话的滑动窗口限流，可等待下一个名额或丢弃 | 普通协程 |
| 4 | `ContentSafetyCheckStage` | 检查输入文本是否包含禁用词 | 普通协程 |
| 5 | `PreProcessStage` | 将正文换行统一成 LF | 普通协程 |
| 6 | `ProcessStage` | 处理插件产出，再决定是否进入默认聊天 | 异步生成器 |
| 7 | `ResultDecorateStage` | 执行装饰钩子、添加机器人名称 | 普通协程 |
| 8 | `RespondStage` | 调用平台发送，执行发送后钩子 | 普通协程 |

```text
ProcessStage
├── StarRequestSubStage        执行插件，交出回复或 ProviderRequest
└── AgentRequestSubStage       校验、分派并在退出时清理请求
    └── InternalAgentSubStage  打开内置 Agent 会话，提交回合并消费回复
```

9 个顶层阶段和 3 个子阶段按实际执行顺序记录，重复进入会留下重复项。`/helloworld` 的三条回复都会进入装饰和发送阶段，空结果不会发送。命中禁用词时，轨迹在 `ContentSafetyCheckStage` 结束。

### 阶段设置与实验

编辑 [data/cmd_config.json](data/cmd_config.json)，然后重启 Mini。缺少文件或字段时使用下表的默认值。会话键可以用 `/sid` 查看，终端默认是 `terminal:FriendMessage:local`，网页首个私聊是 `web:FriendMessage:A`，首个群聊是 `web:GroupMessage:G1`。

| JSON 字段 | 默认值 | 行为 |
| --- | --- | --- |
| `session_allowlist` | `[]` | 完整会话键或群 ID 的字符串数组。填写后仅放行命中的会话或群。 |
| `disabled_sessions` | `[]` | 完整会话键的字符串数组，同时禁用这些会话的命令和聊天。 |
| `rate_limit_count` | `0` | 每个会话在滑动窗口内可通过的消息数，`0` 关闭。 |
| `rate_limit_seconds` | `10` | 滑动窗口长度，单位为秒。 |
| `rate_limit_strategy` | `"discard"` | `"discard"` 停止传播，`"stall"` 异步等待。等待时其他会话可继续处理。 |
| `blocked_keywords` | `[]` | 字面关键词的字符串数组，忽略大小写。命中后停止传播。 |
| `agent_runner_type` | `"local"` | Mini 仅实现内置 Agent。其他取值会在启动时报告配置错误。 |
| `provider_ltm_settings.group_icl_enable` | `false` | 收集群聊发言，向下次被唤醒的模型请求补充上下文。 |
| `provider_ltm_settings.group_message_max_cnt` | `1000` | 每个群在内存里暂存的消息上限，包括触发请求的当前消息。 |
| `provider_ltm_settings.group_message_history_enable` | `false` | 记录群消息，并为本群的内置 Agent 提供历史查询工具。 |
| `provider_ltm_settings.group_message_history_max_cnt` | `700` | 每群最多保存的平台消息条数，用户发言和模型回复各占一条。 |

调度器的核心白话伪代码：

```text
_process_stages(event, 阶段下标):

    从阶段下标开始遍历各阶段：
        如果消息已停止：return
        调用当前阶段的 process(event)，得到 operation

        如果 operation 是异步生成器：
            用 aclosing 管理它
            每取得一次产出：
                如果消息已停止：return
                await _process_stages(event, 下一个阶段)
                如果下游让消息停止了：return
        否则：
            await operation
        继续遍历下一个阶段
```

例如执行到下标 6，`ProcessStage` 产出一次后：

```text
执行到下标 6 时，async for 收到一次产出
    → await _process_stages(event, 7)：装饰
        → 同一个循环继续到下标 8：发送
    ← 返回
    → 再向当前 ProcessStage 生成器索取下一次产出
```

因此，一次 `yield` 对应一次下游执行机会。多次回复会多次经过阶段 7、8。一次下游调用返回后才取下一项，递归层数不会随回复条数无限增长。

普通协程阶段和生成器阶段的 `return`，对调度器的影响也不同：

- `WakingCheckStage` 是普通协程。正常返回后调度器继续下一阶段。参数解析报错时，它会直接发送提示并调用 `stop_event()`。
- ProcessStage 是异步生成器：它 `return` 后，调度器的 `async for` 结束，外层的 `for` 继续访问后续阶段。如果结果已清理，装饰和发送会立即返回。

私聊消息「你好」会匹配 `Main.handle_empty_mention`。它在看到普通文本时直接返回，插件适配层补一个空 `yield`。随后默认 Agent 产出实际回复。最后，`ProcessStage` 耗尽，调度器再次进入尾部阶段。因此装饰和发送会各进入三次，只有第二次有待发送结果。

## 6. 唤醒检查：找到谁可以处理

### 6.1 消息匹配分支

```text
去除消息首尾空白，准备空的处理器列表和参数映射

如果只有空白文本，也没有图片、提及等其他消息段：
    stop_event()
    return

根据管理员 ID 配置设置角色

按已经排好的处理器顺序逐个检查：
    如果不是 AdapterMessageEvent 类型：continue

    清理上一轮匹配使用的临时 parsed_params
    条件检查顺序：命令条件 → 其他条件 → 权限条件

    如果某个条件返回 False：
        当前处理器不匹配
        权限条件要求提示错误时，转为异常

    如果过滤器或参数解析抛出普通异常：
        清理临时参数，直接发送错误提示
        stop_event() 并返回

    如果存在过滤条件，而且全部通过：
        加入 activated_handlers
        仅当过滤器写入 parsed_params 时，按 handler_full_name 保存参数字典

最后将已匹配处理器和参数映射写入 event.extras
```

此处收集所有通过的处理器。过滤异常会提前结束唤醒检查，跳过后面的处理器及默认模型请求。

命令参数由 `CommandFilter.filter()` 在此时解析。参数分别存入：

```text
event.extras["handlers_parsed_params"]
    └── 方法完整名称
        └── {"left": "12", "right": "30"} 等参数字典
```

普通参数支持 `str`、`int`、`float`、`bool`；最后一个 `GreedyStr` 接收剩余词语。框架默认忽略未使用的尾部参数；当前 `/add` 在插件中另外检查总数量，仍拒绝多余参数。

### 6.2 只输入组名的分支

例如 `/lab` 或 `/lab settings`，还会经过指令组帮助逻辑：

```text
查找完整路径或别名与输入完全相等的组
    → 收集当前组、父组、祖先组的过滤条件
    → 逐个检查
        → 条件不通过：不生成本组帮助
        → 需要提示的权限错误：发送提示，停止事件
        → 全部通过：发送子命令及别名列表，停止事件
    → 结束组查找
```

这里的 `for ... else` 表示：过滤循环没有通过 `break` 提前结束，才进入 `else` 生成帮助；条件列表为空时也进入 `else`。

帮助通过 `event.send()` 直接发送，组函数体不作为命令业务函数执行。

## 7. ProcessStage：决定走哪一条路

先执行已激活的插件，再判断是否需要默认聊天。

```mermaid
flowchart TD
    A[ProcessStage] --> B{还有插件产出吗}
    B -->|有| C{是 ProviderRequest 吗}
    C -->|是| D[AgentRequestSubStage 处理显式请求]
    C -->|否| E[向调度器交出一次执行机会]
    D --> E
    E --> F{事件已停止吗}
    F -->|是| G[结束]
    F -->|否| B
    B -->|没有| H{已唤醒且未停止、未发送、未禁用默认回复}
    H -->|是| I[AgentRequestSubStage 处理普通消息]
    H -->|否| G
```

- 插件交出 `ProviderRequest` 后，`ProcessStage` 将它放入 `event.extras["provider_request"]`。即使插件先前已经发送过进度提示，显式请求仍可执行。每次 Agent 产出都可以触发下游，显式请求没有产出时也交出一次空信号。
- 插件交出普通回复或空信号时，`ProcessStage` 直接 `yield`。实际发送成功后，`event._has_send_oper` 为真。
- 默认聊天要求 `is_at_or_wake_command` 为真、事件未停止、尚未发送且 `call_llm` 为假。没有命中命令的私聊文本（包括 `/missing`）也可能请求模型。普通聊天的请求由 `MainAgentSession._prepare_turn()` 构造。

### 群聊数据流

在 WebUI [模拟群聊](README.md#模拟群聊)，对照 [内置 Main](astrbot_mini/builtin_stars/astrbot/main.py)。三个 Hook 在私聊中也会被调度，只有满足条件时才执行群聊操作。群消息还会匹配两个专门的入站监听器。

| 时机 | 观察位置 | 数据流 |
| --- | --- | --- |
| T1 唤醒检查 | `WakingCheckStage.process` | 普通监听器只进入 `activated_handlers`。命令还会写入 `handlers_parsed_params`，即使无参数的 `/sid` 也有一项空字典。 |
| T1 插件处理 | `Main.handle_empty_mention` → `Main.persist_group_message` → `Main.on_message` | 先检查空提及，再按配置存档入站消息。开启群聊上下文时，跳过匹配的命令，缓存普通群发言。 |
| T1 决定是否发起模型请求 | `ProcessStage.process` | 群成员可直接用命令。普通发言需要提及机器人、提及全体或引用机器人消息，才触发默认问答。 |
| T2 请求前 | `Main.decorate_llm_req` → [GroupChatContext.on_req_llm](astrbot_mini/builtin_stars/astrbot/group_chat_context.py) | 按当前消息 ID 找到分界点。此前的发言拼成文本块，追加到 `extra_user_content_parts`。当前问题只出现一次。移走已消费的记录，保留之后的发言。 |
| T3 模型响应后 | `Main.persist_llm_response` | 开启存档时保存最终答复原文。工具调用中间文本、展示前缀、普通命令的回复不会写成模型答复。 |
| T2 回合完成 | `NativeAgentSession._finish_turn` | [ConversationManager](astrbot_mini/core/conversation_mgr.py) 保存本轮协议消息，已附加的群聊文本块随 user 消息留在模型对话里，后续无需再次从缓存注入。 |
| T1 成功发送后 | `Main.after_message_sent` | `/reset` 先清空当前模型对话并设置 `_clean_group_context_session`。发出确认后，Hook 清理该群待注入的发言。 |

[平台历史管理器](astrbot_mini/core/platform_message_history_mgr.py) 按平台和 UMO 持久化记录，独立于上述两份内存数据。[get_group_message_history](astrbot_mini/core/tools/message_tools.py) 由内置 Agent 为开启存档的本群临时添加。工具从事件取群身份，以当前入站记录 ID 为查询上界，支持 `keyword`、`sender`、`limit` 和 `before_id`。模型收到的只有本次查询结果。存档的清理周期与 `/reset` 无关。

Mini 的 Web 适配器用 `web` 模拟群平台，原版 `webchat` 的存档排除条件仍然保留。这个实验覆盖群聊上下文和存档，暂不模拟概率主动回复或自动图片描述。

## 8. StarRequest：插件每产出一次，框架做什么

先从 `handlers_parsed_params` 取出当前方法专属的参数，再调用：

```python
output = metadata.handler(event, **parameters)
```

### 8.1 异步生成器式插件

`call_handler()` 调用绑定方法，转交每次产出。`StarRequestSubStage` 用 `async for result in outputs` 逐条处理。

| 插件产出 | StarRequest 做什么 | 向 ProcessStage 产出 |
| --- | --- | --- |
| `MessageEventResult` | 把结果保存到 `event.result` | `None` |
| `ProviderRequest` | 清理待发送的旧回复 | 原请求对象 |
| `None` | 保留插件此前设置的 `event.result` | `None` |
| 其他对象 | 抛出类型错误，再进入本子阶段的插件异常处理 | 错误回复对应的控制信号 |

每次恢复到本层 `yield` 后，会清理已消费的 `event.result`，再向插件索取下一项。因此旧结果不会因为下一次产出而重复发送。

插件 `yield None` 不保证已经准备了回复；如果 `event.result` 为空，后续装饰、发送阶段会跳过实际动作。

### 8.2 普通协程式插件

```text
await output
    → 若返回 MessageEventResult，存入 event.result
    → 若返回 None，允许插件已经通过 set_result() 准备结果
    → 若返回 ProviderRequest，由 call_handler 转交请求，此时插件协程已返回
    → 返回其他非 None 对象，按类型错误处理
    → 若没有模型请求，yield None 给下游一次执行机会
```

例如 `/sid` 使用 `event.set_result()`；`annotate()` 只写入扩展数据，不准备回复。

### 8.3 多个处理器与插件异常

当前处理器结束后，继续下一个匹配处理器，除非 `event.is_stopped()` 为真。

插件调用或读取产出发生普通异常时，记录日志。若消息已经唤醒且未停止，先给一次发送失败提示的机会，随后停止事件。取消会继续向外传播。

## 9. yield 在哪一层携带数据

| 产出者 | 产出类型 | 直接消费者 |
| --- | --- | --- |
| 插件方法 | `MessageEventResult / ProviderRequest / None` | call_handler → StarRequest |
| StarRequest | `ProviderRequest / None` | ProcessStage |
| AgentRequest | `None` | ProcessStage |
| ProcessStage | `None` | Scheduler |

三个不同的动作需要分清：

```text
插件 yield 回复对象：
    把回复数据交给 StarRequest

StarRequest 保存回复，再 yield None：
    数据留在共享 event.result，向 ProcessStage 交控制信号

ProcessStage 再 yield None：
    调度器获得一次执行装饰、发送阶段的机会
```

`yield` 只交给直接消费者，不会自动跨越所有层。外层处理完这一项，下一次索取产出时，内层才继续往后执行。

```mermaid
sequenceDiagram
    participant Q as Scheduler
    participant P as ProcessStage
    participant S as StarRequest
    participant H as 插件方法
    participant D as 装饰与发送
    Q->>P: 索取下一项
    P->>S: 索取下一项
    S->>H: 驱动到下一个 yield
    H-->>S: yield 回复对象
    Note over S: event.result = 回复
    S-->>P: yield None
    P-->>Q: yield None
    Q->>D: 递归执行阶段 7、8
    D-->>Q: 下游完成，逐层返回
    Q->>P: 索取下一项
    P->>S: 索取下一项
    S->>H: 从 yield 后恢复
```

空结果的控制信号也可能经过这条链，但没有 `event.result` 时不会实际发送。

## 10. Agent 与工具：模型请求如何返回插件

### 10.1 AgentRequest 与内置 Agent 的顺序

```text
插件请求已挂在事件上，普通消息此时允许没有 provider_request
    → InternalAgentSubStage 调用 AstrAgentRuntime.open_session，按 UMO 获取主会话
    → await AgentSession.run_turn() 调度回合任务并返回 AgentTurn
      └─ 回合任务 NativeAgentSession.execute_turn
         → MainAgentSession._prepare_turn 加载历史，运行 OnLLMRequestEvent，构造本轮消息
         → execute_native_loop 调用 step_until_done，逐轮推进 step
           └─ 单步任务 ToolLoopAgentRunner._native_step
              → _recorded_responses 请求 Provider
              → 有中间正文时发布 MessageCompleted，T2 将它写入回合日志后可继续执行工具
              → 最终响应触发 OnLLMResponseEvent，更新本轮 assistant 消息
         → NativeAgentSession._finish_turn 提交完整历史
    → T1 的 present_turn 独立读取日志，每收到一条可见正文就生成一条消息链
    → 写入 event.result 并 yield，调度器执行装饰和发送，再回来取下一条
    → 读到 TurnFinished 后结束展示，T1 调用 turn.result() 检查回合状态
    → 恢复或关闭后，finally 清理 result 和 provider_request
```

[AgentEventStream](astrbot_mini/core/agent/event_stream.py) 让 T3 等待 T2 消费当前事件。T2 调用 `turn.emit()` 写入日志即可继续，T1 按自己的速度消费。因此平台仍在发送中间正文时，工具可以已经执行。提前退出时，T1 回收回合任务，T2 回收正在运行的单步任务。

会话锁覆盖 T2 中的回合执行，历史提交与 T1 的平台发送分别进行。展示前缀只影响发送结果。

### 10.2 Runner 的工具循环

```text
合并当前可用工具的名称索引

在 max_steps 限制内，逐轮执行：
    请求一次 Provider
    将 assistant 消息追加到本轮历史，向上层交出请求、工具或完整消息事件

    如果没有 tool_calls：
        结束迭代

    对每个 tool_call：
        查找工具
        普通工具：await handler(**模型参数)
        插件工具：取当前 event，await handler(event, **模型参数)
        未知工具或工具普通异常：生成工具错误文本
        将结果作为匹配 tool_call_id 的 tool 消息加入历史

    继续请求 Provider，让模型读取工具结果

达到次数上限：
    禁用工具，再请求模型总结已有结果
```

`max_agent_steps` 限制允许使用工具的请求轮数。一轮可以包含多个工具调用。若最后一轮仍调用工具，最多再发起一次禁用工具的总结请求。

只需要最终 `LLMResponse` 的调用方仍可以使用 `await Runner.run()`。

工具函数返回的字符串先交回模型，不会直接作为插件的 `yield MessageEventResult` 发送给用户。

### 10.3 ContextVar 只恢复绑定，不回滚对象

```python
with registry.event_context(event):
    await self._process_stages(event, from_stage)
```

`PipelineScheduler.execute()` 进入上下文时绑定 `current_event`，退出时用 `reset(token)` 恢复原绑定。T2 和 T3 创建时继承当前上下文，插件工具能读到同一个事件。重置绑定不会撤销工具对 `event.extras` 的修改。

## 11. 装饰、发送，再恢复插件

结果存在时，阶段 7、8 依次进行：

```text
ResultDecorateStage
    → call_event(OnDecoratingResultEvent, event)
    → 若消息未停止且结果仍存在，添加机器人名称前缀

RespondStage
    → 当前仍有结果时，await event.send(event.result)
    → 只有 send 成功返回后，call_event(OnAfterMessageSentEvent, event)
```

如果装饰钩子停止事件，调度器不会继续发送。发送后钩子停止事件，则已经发送的回复不会撤回，只影响之后的处理。

发送成功并完成下游后，调用栈返回调度器。调度器再索取 `ProcessStage` 的下一项，才会逐层恢复子阶段和插件。

`plain_result(text)` 与 `make_result().message(text)` 在这里都只是构造 `MessageEventResult`，不会在构造时发送。

## 12. 用当前插件逐步走几条完整路径

### 12.1 /sid：普通协程准备回复

```text
匹配 sid，保存处理器
    → StarRequest await sid(event)
    → sid 调用 event.set_result(...)
    → StarRequest 保留 result，yield None
    → ProcessStage yield None
    → Scheduler 执行装饰、发送
    → 恢复 StarRequest，清理结果
    → 全部处理器结束
    → ProcessStage 因 _has_send_oper=True 而 return
```

### 12.2 /helloworld：一个插件连续产出三条回复

```text
插件 yield 第一次回复
    → 装饰并发送第一次
    → 返回插件，执行其后的 await 和代码

插件 yield 第二次回复
    → 装饰并发送第二次
    → 返回插件，继续执行

插件 yield 第三次回复
    → 装饰并发送第三次
    → 插件迭代结束，清理并结束这条消息的处理
```

三次发送属于同一个事件。不是先把三条结果全部收集完，再统一发送。

### 12.3 /add 12 30：回复、请求模型、恢复校验

源码：[AdditionPlugin](data/plugins/add/main.py)。

```text
1. CommandFilter 注入 left="12"、right="30"。
2. 插件校验数量和数字格式，用 Decimal 计算 expected。
3. 插件 yield 进度回复。
4. StarRequest 保存回复，yield None；ProcessStage 再 yield None。
5. 调度器执行装饰与发送；完成后逐层恢复插件。
6. 插件设置 add.pending 等状态，yield ProviderRequest，并暂停。
7. StarRequest 原样向 ProcessStage 产出请求，并暂停。
8. ProcessStage 驱动 Agent：
       请求前钩子 → Runner → 模型/工具循环 → 响应后钩子。
       AdditionPlugin 的响应钩子把最终响应放进 add.response。
9. T2 写入最终回复并提交历史。T1 读取回复并 yield None。
10. ProcessStage yield None，调度器装饰、发送模型回复。
11. 返回后先恢复 Agent，其 finally 清理请求和结果。
12. Agent 迭代结束后，ProcessStage 才向 StarRequest 索取下一项。
13. StarRequest 恢复，再向插件索取下一项。
14. 插件从 yield 模型请求的下一行继续，读取 add.response。
15. 插件 finally 清理 add.pending、add.response。
16. 插件校验答案，yield 最终校验回复。
17. 再执行一次装饰与发送，随后插件迭代结束。
18. 已经发送过回复，跳过默认聊天。
```

这是未被停止、取消或异常中断时的正常顺序。响应钩子停止事件时，不会继续保存本轮历史、发送模型答案或恢复插件后面的普通校验代码；已进入的 `finally` 清理仍会执行。

### 12.4 observe: 你好：多个监听器处理同一事件

源码：[EventsLab](data/plugins/events_lab/main.py)。

```text
正则、私聊类型、HasBody 条件都通过
    → annotate（priority=100）先执行，只写入发送者标注
    → 只写标注时，_has_send_oper 仍为 False
    → reply（默认 priority=0）读取同一事件中的标注
    → yield 回复，发送后 _has_send_oper 为 True
    → reply 从 yield 后恢复，调用 stop_event()
    → 后续处理器和默认兜底不再继续
```

如果只有一个做标注的监听器、没有其他插件产出回复或模型请求，普通文本仍会进入默认模型聊天。

### 12.5 其他分支速查

| 输入或情况 | 主要路径 |
| --- | --- |
| 普通文本，没有插件接管回复 | ProcessStage 默认 Agent 分支 |
| `/missing`，私聊且没有处理器准备结果 | 默认模型请求 |
| 全空白消息 | WakingCheck 停止；无回复，但任务仍会完成 |
| `/add` 或 `/add 1` | 唤醒阶段直接发送参数错误提示并停止 |
| `/add 1 2 3`、非数字参数 | /add 自身产出用法提示；不调用 Agent |
| 无权限执行管理员命令 | 需要提示时由唤醒阶段直接发送并停止 |
| `/lab`、`/lab settings` | 组条件通过后，生成直接子节点帮助 |
| 普通过滤条件返回 False | 跳过当前处理器，不等于整条消息停止 |
| 插件仅创建结果对象，没有 yield、set_result 或有效返回 | 框架尚未收到回复；可能继续默认兜底 |

框架不会把消息中后面出现的第二个斜杠命令自动拆成另一条消息。完整命令名不能重复注册，但普通命令 `/task` 与组下命令 `/task run` 的前缀可能重叠；满足各自条件时，一条输入可能激活多个处理器。

## 13. 四个容易混淆的状态

| 状态 | 含义 | 谁设置或清理 |
| --- | --- | --- |
| `event.result` | 当前这一次准备发送的回复 | 插件/Agent 设置；子阶段消费后清理 |
| `event._has_send_oper` | 本条事件已经执行过发送 | 平台发送后设置，ProcessStage 用它判断是否还要默认回复 |
| `event.stopped` | 请求停止本条消息继续传播 | `stop_event()` 设置；阶段、调度器和钩子分发检查 |
| `event.completed` | 整条消息任务已经结束 | EventBus 的任务完成回调设置 |

补充说明：

- 清理 `event.result` 后，`_has_send_oper` 仍记录已发送。其他匹配处理器和插件的显式请求仍可继续。
- `stop_event()` 只设置停止标志，不会自己发送结果，也不立即设置 `completed`。
- 完成通知覆盖成功、失败和取消；`completed` 不是“成功回复”的证明。

如果希望先回复再停止，应像 EventsLab.reply 一样先 `yield` 回复，恢复后再 `stop_event()`。先设置停止标志再产出回复，会使调度器跳过下游发送。

## 14. 钩子在哪里，为什么消息处理不直接 call_event

| 事件类型 | 调用位置或方式 | 参数 |
| --- | --- | --- |
| `AdapterMessageEvent` | WakingCheck 筛选，StarRequest 调用并驱动 | `event` 加各方法解析后的参数 |
| `OnAstrBotLoadedEvent` | Core 初始化末尾调用 `call_event` | 无额外参数 |
| `OnLLMRequestEvent` | AgentRequest 准备上下文后、运行 Runner 前 | `event, request` |
| `OnLLMResponseEvent` | 最终响应生成后、保存历史和展示前 | `event, response` |
| `OnDecoratingResultEvent` | ResultDecorate 的结果装饰前 | `event` |
| `OnAfterMessageSentEvent` | Respond 的 `send` 成功返回后 | `event` |

`@filter.regex(...)`、`@filter.command(...)` 等会登记 `AdapterMessageEvent` 类型，因此不必额外写一个消息接收钩子装饰器。

当前 `call_event()` 按类型遍历处理器，并执行 `await handler(*args)`。消息路径另外需要过滤、逐方法参数注入、异步生成器驱动和多种产出的路由，因此由专门的流水线负责。

不能把区别概括为“call_event 只修饰，不改变事件流”。协程钩子也可以修改请求、响应、事件结果，或调用 `stop_event()`。分发器会检查停止标志，调用方也会在相应位置决定是否继续。

普通钩子异常会被记录，后续钩子仍可能执行；取消继续向外传播。钩子返回值不会像消息生成器的产出那样被路由成回复或模型请求。

## 15. 提前退出、异常与生成器清理

### 15.1 output 不是异步上下文管理器

```python
async with aclosing(generator) as output:
    async for item in output:
        ...
```

这里：

- `generator` 和 `output` 指向同一个异步生成器。
- `aclosing(generator)` 才是异步上下文管理器。
- `async for` 负责驱动生成器。
- 离开 `async with` 时，`aclosing` 调用 `await generator.aclose()`。

正常迭代结束时，生成器完成自身收尾。提前离开上下文时，显式关闭能让已经进入的 `finally` 及时执行。它不会把暂停点后尚未执行的普通业务代码全部补跑。

### 15.2 下游停止时，清理如何向内传递

```text
装饰或发送钩子停止事件
    → 下游递归返回
    → Scheduler 检查 stopped，break
    → 关闭 ProcessStage 生成器
    → ProcessStage 的 aclosing 关闭正在消费的子阶段
    → StarRequest 的 aclosing 关闭插件生成器
    → 已进入的 finally 清理标记、请求、结果等状态
```

模型分支中也有管理 Agent 生成器的 `aclosing`。插件关闭时，`AdditionPlugin` 的 `finally` 可以清理它已经设置的 `add.pending` 等字段。

### 15.3 异常处理边界

| 异常来源 | 当前代码的主要处理 |
| --- | --- |
| 命令参数解析、过滤条件 | WakingCheck 直接发送提示并停止 |
| 插件调用或产出中的普通异常 | StarRequest 记录日志并准备插件失败回复 |
| `call_event` 中某个钩子的普通异常 | 记录日志，继续后续钩子，除非停止标志使其结束 |
| 单个工具未知、参数错误或普通异常 | Runner 生成 tool 错误结果交给模型，循环可继续 |
| 本地 Runner 抛出的 RuntimeError | 会话发布失败的 TurnFinished，present_turn 展示错误。先前的会话历史保留 |
| 未被上述层捕获的消息处理异常 | 到达 EventBus，记录到 event.error |
| 取消 | 向外传播，触发已进入的 finally 与生成器关闭 |

发送或其他下游阶段的异常，不一定属于 StarRequest 正在执行插件时的异常；不能认为它能捕获整条流水线的一切错误。

## 16. 消息何时真正结束，程序怎样退出

当事件任务结束，EventBus 的完成回调：

```text
取出任务对应的 event
    → 若任务被取消，记录取消错误
    → event.completed.set()
    → event_queue.task_done()
```

终端等待者因此继续读取下一条输入；WebUI 的完成通知任务因此发布 `completed`。一条消息可以发零条、一条或多条回复，但处理完成通知只在整条任务结束时设置。

`completed` 与 `queue.task_done()` 是两套机制：前者通知这条消息的等待者，后者归还队列的未完成计数。

正常结束输入时，平台管理器入队 `None`。总线遇到这个哨兵后停止接收，等待已经创建的消息任务结束；哨兵自身也要归还队列计数。

总线被异常或取消打断时，会取消并回收在途消息任务。生命周期最终先回收运行任务，再卸载插件、关闭 Provider。这里的总线 `break`、阶段的 `return`、消息的 `stop_event()` 分别控制不同范围。

## 17. 对照源码时的检查顺序

1. 这段 `async def` 有没有 `yield`？当前对象该 `await`，还是该 `async for`？
2. 当前 `yield` 的直接消费者是谁？产出的是数据，还是控制信号？
3. 如果是回复，谁把它放进 `event.result`？
4. Scheduler 此时处于哪个阶段下标？下一次递归从哪里开始？
5. 下游结束后，哪个 `async for` 先继续，哪个生成器才得到下一次执行机会？
6. 当前 `return` 或 `break` 退出哪一层？其他层是否会继续？
7. `_has_send_oper` 和 `stopped` 分别在哪些检查点起作用？
8. 如果这时停止或取消，哪些已进入的 `finally` 和 `aclosing` 负责收尾？

可从 `/add 12 30` 开始打断点，依次停在插件的三个 `yield`、StarRequest 的 `yield None / yield result`、ProcessStage 的 `yield`，以及 Scheduler 的递归调用处，观察同一个 `event` 的状态如何随暂停和恢复变化。
