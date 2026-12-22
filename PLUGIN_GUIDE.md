# Mini AstrBot 插件开发学习指南

本指南对应当前实现。Mini 保留插件机制的关键执行步骤，公共包名为 `astrbot_mini`，独立运行，不会启动父目录的 AstrBot。

### 本轮改动标记怎么读

代码中的 `【第三次调整】` 指本次会话完成的插件机制增强、学习示例和 WebUI 同步，不只是最后添加标记的操作。原来的 `【第一阶段已有】`、`【第二阶段新增】` 和 `【第二阶段调整】` 保留历史含义。

| 标记内容 | 阅读方式 |
| --- | --- |
| `# 【第三次调整】新增文件：…` | 整个文件是本轮新增，例如插件配置、消息类别和三个学习示例 |
| `# 【第三次调整】新增…` | 下方的类、方法或逻辑块是本轮新增的能力 |
| `# 【第三次调整】扩展原有…` 或具体调整说明 | 原有机制在此处增加参数、分支、注册信息或调用时机 |
| `# 【第三次调整】本轮仅…说明…` | 只是中文说明或格式整理，不表示运行机制新增 |

Python、YAML 和依赖文件使用 `#`，JavaScript 使用 `//`，CSS 使用 `/* ... */`，HTML 使用 `<!-- ... -->`；搜索词统一为“第三次调整”。标记按文件或连续逻辑块设置，不表示块内每一行都是新代码。模块说明后面的标记只用于阅读，不会改变文档字符串或工具说明。

JSON 不支持注释，因此 `_conf_schema.json` 保持标准 JSON；新增配置结构在对应示例和插件加载代码的注释中标明。

在 `mini_astrbot` 目录中可一次定位全部标记：

```powershell
rg -n "第三次调整" astrbot_mini data/plugins tests main.py requirements.txt
```

## 1. 先运行三个例子

在父仓库根目录执行（Windows PowerShell）。先按 [README](README.md#1-安装-sdk-并配置-deepseek) 设置 DeepSeek 密钥。

```powershell
& .\mini_astrbot\.venv\Scripts\python.exe -m pip install -r mini_astrbot/requirements.txt
& .\mini_astrbot\.venv\Scripts\python.exe -X utf8 mini_astrbot/main.py --platform terminal
```

没有虚拟环境时，先执行 `python -m venv mini_astrbot/.venv`。macOS / Linux 使用 `mini_astrbot/.venv/bin/python`。

输入以下消息：

| 输入 | 可以观察的机制 |
| --- | --- |
| `/lab` | 指令组列出子命令，不执行组声明的函数体 |
| `/lab greet 小明 2` | `name: str`、`count: int` 参数注入，两次 yield 对应两次发送 |
| `/实验 问候 小明` | 组与子命令都支持别名，缺省 count 使用 1 |
| `/lab greet 小明 wrong` | 框架在调用插件前返回参数类型错误 |
| `/lab echo 多个 单词 都能接收` | 最后的 `GreedyStr` 参数收集剩余文本 |
| `/lab settings` | 嵌套指令组 |
| `/lab settings greeting Hi` | 默认拒绝非管理员修改配置 |
| `observe: 测试消息` | 私聊、正则、自定义过滤器共同通过；先执行高优先级标注，再回复 |
| `observe:` | 自定义过滤器不通过，正常进入模型聊天 |
| `/study 插件为什么需要事件对象` | 进度回复 → 请求钩子 → 模型 → 响应钩子 → 回复装饰 → 发送后钩子 → 命令恢复 |
| `/tool_demo 小明` | 请求模型使用插件工具 `greet_user`。DeepSeek 返回工具调用后，框架执行并回传结果 |
| `/add 12 30` | 保留原有模型计算、工具往返及本地校验示例 |
| `/quit` | 退出并逆序销毁插件 |

用 `/tool_demo` 观察工具往返，Agent 根据 DeepSeek 返回的 `tool_calls` 执行工具。

管理员配置由运行环境提供，不由收到的消息决定。终端发送者固定为 `learner`，在启动前设置：

```powershell
$env:MINI_ADMINS = "learner"
```

此后 `/lab settings greeting 欢迎` 会写入 `mini_astrbot/data/config/commands_lab_config.json`。重启后，`/lab greet 小明` 读取保存的问候语。多个管理员 ID 用英文逗号分隔；取消该环境变量即可恢复默认的无管理员状态。网页适配器同样使用模拟身份，这是学习用权限机制。

### 在网页中体验同一组机制

将启动参数改为 `--platform web`，打开 `http://127.0.0.1:6190`。网页包含插件学习工作台和多会话并发实验。

- `/image` 用 `yield event.chain_result(...)` 返回图文消息链，网页适配器会显示其中的 `Image` 段。 [发图插件](data/plugins/image_reply/main.py)

- “插件实验”提供参数与指令组、过滤与顺序、模型钩子、插件工具四张卡片；先选择目标会话，再填入或直接运行命令。
- “已加载插件”根据本次启动的实际注册信息列出命令用法、参数、别名、过滤器、优先级、监听器、钩子和工具。你新增的插件也会出现在目录中。
- “填入会话”和“填入用法”只编辑输入框，不会立即提交。用法中的 `<...>` 和 `[...]` 是参数提示，发送前应替换为实际值。
- 页面显示当前模型及浏览器身份 `browser-learner`。要体验网页管理员命令，启动前设置 `$env:MINI_ADMINS = "browser-learner"`；终端的 `learner` 是另一个身份。
- 时间线中的“已停止传播”也可能来自已经回复的监听器、参数错误或权限拒绝，不能将它理解成“空消息”。

流程图用于解释机制，实时消息顺序以会话和时间线为准。页面不提供插件安装、配置编辑或源码热重载；修改插件源码后重启服务并刷新页面。

## 2. 新建一个插件

目录结构与 AstrBot 的常见插件相同：

```text
data/plugins/my_plugin/
├── main.py
├── metadata.yaml
└── _conf_schema.json    # 可选的插件配置结构。
```

目录名需要是 Python 标识符。`metadata.yaml` 示例：

```yaml
name: my_plugin
author: YourName
desc: My first learning plugin
version: 1.0.0
```

`main.py`：

```python
from astrbot_mini.api.event import AstrMessageEvent, filter
from astrbot_mini.api.star import Star


class MyPlugin(Star):
    """最小的命令插件示例。"""

    @filter.command("hello", alias={"你好"})
    async def hello(self, event: AstrMessageEvent, name: str = "world"):
        """使用框架注入的参数生成回复。

        Args:
            event: 当前消息事件。
            name: 要问候的名字。

        Yields:
            包含问候内容的纯文本结果。
        """
        yield event.plain_result(f"Hello, {name}!")
```

重启 Mini 后输入 `/hello 小明`。每个模块只定义一个入口 `Star` 子类；可以从其他模块导入公共基类。仍支持原有的 `@register(name, author, desc, version, repo="")`，文件中的元数据优先于类装饰器。

## 3. 沿一条消息阅读源码

```text
PluginManager.reload()
  import main.py → 装饰器附加声明 → 创建插件实例
  → 绑定处理器与工具 → await initialize()
  → 所有组件初始化完成后 on_astrbot_loaded()

收到消息
  → EventBus 为这条消息创建独立的流水线任务
  → WakingCheckStage 匹配过滤器、解析参数
  → event.extras["activated_handlers"]
  → event.extras["handlers_parsed_params"][handler_full_name]
  → StarRequestSubStage 调用 handler(event, **params)
  → 每次 yield 进入后续阶段，再恢复插件生成器

yield MessageEventResult
  → on_decorating_result(event)
  → Mini 添加机器人名前缀
  → 平台 send(result)
  → after_message_sent(event)

yield ProviderRequest
  → 填充本会话历史 → on_llm_request(event, request)
  → Agent → Provider → 工具调用 → Provider → 最终响应
  → on_llm_response(event, response)
  → 保存模型历史 → 结果装饰与发送
  → 原来的命令生成器恢复执行
```

建议在 `core/star/star_manager.py`、`core/pipeline/waking_check/stage.py`、`core/pipeline/process_stage/method/star_request.py` 和 `agent_request.py` 设置断点。再对照父项目同路径文件，便能把 Mini 的执行步骤映射到 AstrBot。

### 装饰器只声明，框架稍后调用

`@filter.command(...)` 不执行命令函数，也不包装业务函数。管理器把声明绑定到插件实例；流水线选出处理器后才调用。实例、绑定方法、过滤器元数据是三种不同的对象。

指令组是注册声明，`@lab.command(...)` 和 `@lab.group(...)` 把子节点连接到父组。组函数体只用于表达结构，不作为处理器执行。附加在组上的 `@filter.permission_type(...)`、`@filter.custom_filter(...)` 等条件会沿父组传播给子命令。

### 参数不再由每个插件重复 split

支持 `str`、`int`、`float`、`bool`、默认参数和最后一个 `GreedyStr`。布尔值接受 `true/false`、`yes/no`、`1/0`，忽略大小写。默认值也提供转换类型，与当前 AstrBot 的常见命令行为一致。

参数按空白分词，不把引号当作 shell 语法。`GreedyStr` 会用单个空格连接剩余词。缺失和转换失败由框架返回提示；多余参数沿用 AstrBot 的宽松行为，不参与注入。原有不声明参数的 `/helloworld` 仍可自行读取完整正文。

`/add` 声明 `left: str` 和 `right: str`，由框架拆分并注入两个数值文本，再交给 `Decimal` 计算，避免先转成浮点数丢失精度。缺少参数由框架提示；插件自身仍检查数字格式和参数总数量，拒绝多余参数。

不同处理器的参数分别存储，避免一个命令的参数被错误传给后面的监听器。

### 过滤器、优先级与停止传播

同一个处理器的过滤器是 AND；`EventMessageType` 的多个类别可用 `|` 组合。`priority` 越大越先执行，相同优先级保留登记顺序。

权限条件在其他条件匹配后判断，不会因为某个管理员命令存在就拒绝所有普通消息。`PermissionType.MEMBER` 也允许管理员，`ADMIN` 检查框架分配的角色。`raise_error=False` 表示权限不足时静默跳过该处理器。

监听器只标注 `event.set_extra(...)`，未准备回复时，普通聊天仍能进入模型。监听器产出回复或模型请求后，本轮不会再额外触发默认模型聊天。

`event.stop_event()` 停止后续处理；`event.completed` 表示整条消息任务结束，两者不同。要先回复再停止，写成：

```python
yield event.plain_result("已处理。")
event.stop_event()
```

先停止再 yield 会使后续发送阶段也被跳过。生成器提前关闭、异常或任务取消时，`finally` 仍负责释放本条消息的资源。普通处理器异常会记录日志、回复错误并允许后续处理器继续；发送失败仍交由事件总线处理，取消不会被当作普通插件异常吞掉。

## 4. 配置、上下文与生命周期

参考 `data/plugins/commands_lab/`。`from astrbot_mini.api import AstrBotConfig` 是插件用的字典配置接口；核心启动使用的内部数据类另有职责。

`_conf_schema.json` 中的 `default` 提供初始值，`object.items` 提供嵌套结构。已有配置覆盖默认值，新增加的默认字段仍可补齐。`config.save_config()` 保存到 Mini 自己的数据目录；这里只提供默认值、读取与保存，没有 AstrBot 的配置编辑 WebUI 和完整 schema 校验。

`Context` 提供共享的 `conversation_manager` 和 `commands`。插件通过 `self.context` 使用服务，不自行创建另一个会话管理器。`initialize()` 每次创建实例后执行一次，`terminate()` 在重新加载实例或退出时逆序执行。管理器保留继承而来的处理器声明；子类覆盖未装饰的方法时，父类的同名声明不再生效。

插件实例可能被多个会话同时使用。单条消息的临时状态应放在 `event.extras`，例如 `llm_lab.active`，不要写成 `self.current_event` 或 `self.current_response`。

## 5. 模型钩子和工具

参考 `data/plugins/llm_lab/main.py`。

| 接口 | 参数 / 调用时机 |
| --- | --- |
| `@filter.on_astrbot_loaded()` | 无额外参数；组件初始化完成后 |
| `@filter.on_llm_request()` | `(event, request)`；模型请求前，可改 `prompt`、`system_prompt`、`contexts` |
| `@filter.on_llm_response()` | `(event, response)`；Agent 最终回复后、保存历史前 |
| `@filter.on_decorating_result()` | `(event)`；读取 `event.get_result()` 并修改展示结果 |
| `@filter.after_message_sent()` | `(event)`；当前这条回复成功发送后 |
| `@llm_tool(name="...")` / `@filter.llm_tool(name="...")` | `(event, typed_args...)`；模型返回对应工具调用时 |

钩子必须是协程，不通过 yield 产出回复。它们支持 `priority`，普通异常只记录并继续，取消继续向外传播。消息钩子调用 `stop_event()` 后不再继续后续钩子和阶段。

`event.request_llm(prompt=..., system_prompt=..., contexts=...)` 创建请求数据；必须 yield 才会进入框架。默认使用当前会话历史；显式 `contexts=[]` 使用空上下文。请求专属的 `system_prompt` 不写入会话历史。Mini 的 DeepSeek 仍会提供全局系统指令，请求专属指令作为额外 system 消息发送。

响应钩子修改 `completion_text` 会影响保存的模型历史和后续显示。结果装饰钩子只修改本次待发送结果。一次命令可连续产出多条回复或多个模型请求；每个请求完成发送后才恢复命令生成器。

工具与命令是两种调用入口。工具的名称、Google 风格 docstring 和参数注解会生成模型可见的 JSON Schema；仅支持简单的 `str/int/float/bool` 参数。`event` 由框架注入，不暴露给模型，工具返回字符串作为 tool 消息。工具执行时使用任务独立的事件上下文，避免并发会话串用事件。修改参数 schema 或工具名后重启即可。

## 6. 与原版的接口对应及边界

| Mini | AstrBot |
| --- | --- |
| `astrbot_mini.api.event` | `astrbot.api.event` |
| `astrbot_mini.api.star` | `astrbot.api.star` |
| `astrbot_mini.api.provider` | `astrbot.api.provider` |
| `astrbot_mini.api.AstrBotConfig` | `astrbot.api.AstrBotConfig` |
| `astrbot_mini.api.llm_tool` | `astrbot.api.llm_tool` |
| `astrbot_mini.core.star.filter.GreedyStr` | `astrbot.core.star.filter.command.GreedyStr` |
| `metadata.yaml` / `_conf_schema.json` | 同名插件文件 |
| `initialize()` / `terminate()` | 同名生命周期方法 |

迁移这里的基础示例时，先调整导入路径，再对照原版 API 检查消息和模型接口。Mini 保留完整的 `/命令 正文` 作为 `message_str`，没有实现原版的可配置唤醒前缀剥离。公开 API 是教学子集，不能保证任意原版插件直接运行。

当前仍简化的内容：

- 输入消息链仍是文本列表；结果支持 `plain_result()`、`make_result().message()`、`get_plain_text()`，没有多媒体组件、转发或引用消息。
- 终端模拟私聊。网页支持私聊和[模拟群聊](README.md#模拟群聊)，可切换两个成员，勾选「@机器人」生成 `At` 消息段。群成员使用同一个 UMO，权限仍由服务端按发送者 ID 判断。内置插件的群消息监听器和三个 Hook 见[群聊数据流](EVENT_FLOW.md#群聊数据流)。
- 过滤器保存在单个模块中，没有复制原版所有子模块；自定义过滤器暂不提供类级 AND/OR 表达式、指令组的 `.custom_filter()` 级联简写。
- 只实现上表中的常用钩子，没有流式响应、等待器、多 Provider、MCP、ToolSet、完整 Context 服务或通用数据库接口。工具参数从注解生成简单 schema，没有完整 docstring 类型推导。
- `PluginManager.reload()` 重建实例并配对销毁资源，不是源码热重载，也不是运行期间的插件管理接口。改源码后重启；加载失败会清理部分资源并中止启动。
- 已唤醒的消息即使以 `/` 开头，也可能进入默认聊天。插件可以发送回复、停止事件或调用 `event.should_call_llm(True)` 跳过默认请求。会话锁仅覆盖 Agent 回合。

完整离线验证：

```powershell
& .\mini_astrbot\.venv\Scripts\python.exe -X utf8 -m unittest discover -s mini_astrbot/tests -v
```

先读三个新例子的 `main.py`，再在流水线中跟踪 `/lab greet`、`observe:`、`/study`、`/tool_demo`，最后对照父项目实现，学习路径会比较清楚。
