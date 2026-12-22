# Mini AstrBot 插件机制改动总结

本文记录第三次调整时的插件机制。第四次调整已将锁移入 Agent 会话，移除了未知斜杠命令的固定提示。当前流程见 [插件开发学习指南](PLUGIN_GUIDE.md)。

## 1. 改动目标与范围

让开发者在 Mini 中编写插件时，能够学习 AstrBot 的插件声明、加载、过滤、参数注入、流水线执行、生命周期、模型钩子和工具调用机制。

运行代码改动位于 `mini_astrbot`，保留独立的 `astrbot_mini` 包名，不依赖父项目启动。公共接口尽量使用 AstrBot 已有名称，但只实现适合学习的子集，不保证任意 AstrBot 插件可以直接运行。后续 WebUI 同步还在父仓库的 `docs/zh` 和 `docs/en` 添加使用说明与截图引用。

原有的事件总线、会话锁、流水线、异步生成器回复、`initialize()` / `terminate()`、`event.extras` 和加法插件继续保留；这些机制并非本次才新增。

## 2. 插件机制的主要变化

| 方面 | 改动前 | 改动后 |
| --- | --- | --- |
| 命令参数 | 主要由插件自行拆分正文 | 框架按方法签名注入 `str/int/float/bool`、默认参数和末尾的 `GreedyStr` |
| 命令结构 | 独立的简单命令 | 支持别名、指令组和嵌套指令组，父组条件可传递给子命令 |
| 消息过滤 | 以命令首词匹配为主 | 增加消息类别、权限、正则和自定义过滤器；同一处理器的条件按 AND 判断 |
| 执行顺序 | 主要依赖登记顺序 | 支持 `priority`，数值越大越先执行，相同优先级保留登记顺序 |
| 插件发现 | 扫描模块并收集本类方法 | 支持继承的处理器声明，并检查命令、别名及工具名称冲突 |
| 插件信息 | 主要依赖 `@register` | 增加 `metadata.yaml` / `metadata.yml`，同时保留旧式类装饰器 |
| 插件配置 | 缺少独立的插件配置机制 | 根据 `_conf_schema.json` 加载默认值，合并已保存配置，提供 `save_config()` |
| 框架钩子 | 已有最终模型响应钩子 | 统一钩子分发，并增加请求前、结果装饰、成功发送后和框架加载完成钩子 |
| 模型工具 | 已有 Runner 工具循环与计算工具 | 插件可使用 `@llm_tool` 声明工具，框架生成简单参数结构并注入当前事件 |
| 监听器分流 | 匹配插件后直接结束插件分支 | 只做标注、未回复的监听器允许普通聊天继续进入模型 |

### 命令与过滤

- 命令参数按完整处理器名称分别保存在事件中，避免不同处理器之间串用参数。
- 命令路径按完整词语匹配，避免 `/lab` 与 `/laboratory` 这样的前缀误匹配。
- 缺少参数或类型转换失败时，由框架生成提示，不执行对应命令或默认模型请求。
- `GreedyStr` 接收剩余词语，并用空格连接；参数解析不提供 shell 引号语法。
- 与原版常见行为一致，未使用的末尾参数不参与注入，旧插件仍可读取完整消息正文。
- `PermissionType.MEMBER` 允许普通成员和管理员，`ADMIN` 要求框架分配管理员角色。
- 权限检查在其他条件匹配后进行，避免无关的管理员命令拒绝普通消息。
- `EventMessageType` 支持通过 `|` 组合类别，`CustomFilter` 供插件实现同步条件。

相关实现：

- [过滤器与装饰器](astrbot_mini/core/star/filter.py)
- [插件管理器](astrbot_mini/core/star/star_manager.py)
- [唤醒与匹配阶段](astrbot_mini/core/pipeline/waking_check/stage.py)
- [插件调用子阶段](astrbot_mini/core/pipeline/process_stage/method/star_request.py)

### 生命周期与配置

插件加载时先创建实例、绑定声明，再等待 `initialize()` 完成；所有组件初始化完成后触发 `on_astrbot_loaded()`。重新加载实例或退出时，逆序执行 `terminate()`，加载中途失败也会清理部分资源。

构造函数声明 `config` 时，管理器按名称传入配置；只接收 `context` 的旧插件继续使用原有方式。配置默认值采用深拷贝，已有嵌套配置覆盖对应字段，新增的默认字段仍可保留。

`from astrbot_mini.api import AstrBotConfig` 提供插件使用的字典配置接口。`save_config()` 将配置保存到 Mini 的 `data/config` 目录，并通过临时文件替换目标文件。该接口与核心启动使用的内部配置数据类职责不同。

相关实现：[插件基类](astrbot_mini/core/star/base.py)、[插件配置](astrbot_mini/core/star/config.py)、[核心生命周期](astrbot_mini/core/core_lifecycle.py)。

### 模型钩子与插件工具

| 接口 | 调用时机与用途 |
| --- | --- |
| `@filter.on_astrbot_loaded()` | 框架组件初始化完成后执行 |
| `@filter.on_llm_request()` | 模型请求前修改 `prompt`、`system_prompt` 和 `contexts` |
| `@filter.on_llm_response()` | Agent 最终响应后、保存历史前执行；原有能力改为统一分发 |
| `@filter.on_decorating_result()` | 修改当前待发送结果的展示内容 |
| `@filter.after_message_sent()` | 当前回复通过适配器成功发送后执行 |
| `@llm_tool()` / `@filter.llm_tool()` | 模型提出对应工具调用时执行插件方法 |

`event.request_llm()` 增加请求专属的系统指令和显式上下文参数。临时系统指令不写入会话历史；结果装饰也不改变已保存的模型正文。

工具参数结构由简单类型注解生成，工具说明取自方法文档字符串。`event` 由框架注入，不作为模型可填写的参数。工具返回字符串后，Runner 继续完成模型与工具的协议往返。

工具执行使用任务独立的事件上下文，避免不同会话并发时串用事件。普通插件异常会记录并按对应路径处理，任务取消继续向外传播；成功发送后钩子不会在发送失败时执行。

相关实现：[模型请求子阶段](astrbot_mini/core/pipeline/process_stage/method/agent_request.py)、[工具定义](astrbot_mini/core/agent/tool.py)、[Agent 工具循环](astrbot_mini/core/agent/runners/tool_loop_agent_runner.py)。

### 事件与结果接口

补充 `get_message_str()`、`get_sender_id()`、`get_group_id()`、`get_message_type()`、`get_platform_name()`、`is_private_chat()`、`is_admin()` 和 `get_result()` 等访问方法。

结果支持 `make_result().message()` 链式追加文本与 `get_plain_text()` 读取文本，`set_result()` 可接收字符串。`get_extra()` 不传键时可读取整个事件扩展字典。

相关实现：[消息事件](astrbot_mini/core/platform/astr_message_event.py)、[消息结果](astrbot_mini/core/message/message_event_result.py)、[消息类别](astrbot_mini/core/platform/message_type.py)。

## 3. 新增的学习示例

| 示例 | 学习内容 | 建议输入 |
| --- | --- | --- |
| [commands_lab](data/plugins/commands_lab/main.py) | 类型化参数、默认值、别名、嵌套指令组、权限和配置保存 | `/lab greet 小明 2`、`/实验 问候 小明`、`/lab echo 多个 单词` |
| [events_lab](data/plugins/events_lab/main.py) | 正则、消息类别、自定义过滤器、优先级、事件标注和停止传播 | `observe: 测试消息` |
| [llm_lab](data/plugins/llm_lab/main.py) | 请求与响应钩子、结果装饰、发送后钩子、命令生成器恢复和插件工具 | `/study 插件如何运行`、`/tool_demo 小明` |

原有 [Hello World](data/plugins/helloworld/main.py) 和 [加法校验插件](data/plugins/add/main.py) 继续保留。

`/tool_demo` 向 DeepSeek 提交对 `greet_user` 的调用请求，可观察模型返回的工具调用。

## 4. 中文注释调整

根据后续要求，将相关核心实现、插件示例、测试及学习指南代码片段中的英文注释和文档字符串改为中文。函数参数、返回值、异常和关键执行步骤也使用中文说明，保留 `Args:`、`Returns:`、`Raises:`、`Yields:` 等 Google 风格结构字段。

这一步没有调整接口名称、执行语句和运行日志。工具说明从文档字符串读取，因此对应的插件工具说明也随之变为中文。

## 5. 运行方式与依赖

新增依赖 `PyYAML>=6.0,<7`，用于读取插件元数据文件，已写入 [requirements.txt](requirements.txt)。

在父仓库根目录执行：

```powershell
& .\mini_astrbot\.venv\Scripts\python.exe -m pip install -r mini_astrbot/requirements.txt
& .\mini_astrbot\.venv\Scripts\python.exe -X utf8 mini_astrbot/main.py --platform terminal
```

启动前按 [README](README.md#1-安装-sdk-并配置-deepseek) 设置 DeepSeek 密钥。网页模式使用 `--platform web`，默认访问 `http://127.0.0.1:6190`。macOS / Linux 将解释器路径替换为 `mini_astrbot/.venv/bin/python`。

若要学习管理员配置命令，在启动前设置 `$env:MINI_ADMINS = "learner"`，再输入 `/lab settings greeting 欢迎`。保存位置为 `data/config/commands_lab_config.json`，重启后仍会读取。

## 6. 验证结果

最初的代码与中文注释调整完成后，完整离线测试 **83 项通过**，包括原有 60 项测试和新增 23 项插件机制测试；Ruff 格式化和静态检查通过。三个新示例也已通过实际终端离线运行验证。后续 WebUI 验证见第 8 节。

新增测试主要位于 [test_plugin_runtime.py](tests/test_plugin_runtime.py)，覆盖参数注入、别名与指令组、继承声明、组合过滤、权限、钩子中断、配置保存、发送失败以及并发工具事件隔离。

在 `mini_astrbot` 目录可复现：

```powershell
& .\.venv\Scripts\ruff.exe format .
& .\.venv\Scripts\ruff.exe check .
& .\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
```

上述结果来自最初的代码与注释改动验证；最初补写总结时仅新增文档和 README 入口。

## 7. 仍保留的教学简化

- 公开包名为 `astrbot_mini`，迁移示例到原版时需要调整导入，并核对原版 API。
- 输入消息链和输出结果仍以文本为主，没有完整多媒体组件、引用、转发能力。
- 终端和网页模拟私聊；群消息类别可通过测试构造，没有接入真实群身份体系。
- 只提供 MEMBER 和 ADMIN 权限、简单类型参数、部分 Context 服务和常用钩子。
- 没有完整 schema 校验、配置编辑 WebUI、流式模型响应、等待器、MCP 或 ToolSet。
- `reload()` 重建插件实例，但模块仍有导入缓存；修改源码后需要重启，不提供源码热重载。
- 保留 Mini 原有的未知斜杠命令提示和会话锁策略，没有完整复制原版唤醒规则。

更详细的接口对应、执行链路、学习顺序和边界说明见 [插件开发学习指南](PLUGIN_GUIDE.md)。

## 8. 后续同步：插件学习 WebUI

网页入口从“多会话并发实验室”扩展为“插件学习工作台”，保留原来的多会话窗口、并发对照实验和消息时间线。新增入口与后端插件机制对应：

- 四个学习实验：类型化参数与指令组、组合过滤与执行顺序、模型请求与钩子、模型调用插件工具。可选择目标会话，先填入命令修改参数，或直接运行示例。
- 实际插件目录：展示本次启动注册的命令及参数、完整别名、过滤器、优先级、消息监听器、钩子、插件工具和配置支持状态。新增插件后重启并刷新页面即可看到声明。
- 当前运行信息显示模型名称、浏览器发送者 `browser-learner` 和服务端配置决定的管理员状态。
- 正确的停止状态：将原来仅适合空消息的“已忽略空消息”改为“已停止传播”，避免误读先回复后停止、参数错误和权限拒绝。
- 桌面、平板和手机布局，以及中英文说明和实际浏览器截图。

主页由 Flask 模板嵌入只读注册信息快照，配置值和模型密钥不进入目录。`/api/messages` 与 `/api/updates` 路由和数据协议保持不变，没有新增或修改 OpenAPI 定义，因此未改动父项目 Dashboard 的生成客户端。

新增前端示例数据文件 [learning.js](astrbot_mini/core/platform/sources/web/static/learning.js)，供实验卡片和会话快捷入口共同使用。网页结构、交互与样式分别位于同目录的 `index.html`、`app.js` 和 `style.css`。

新增 HTTP 验证覆盖目录与实际注册信息一致、元数据安全嵌入、四个示例经过真实流水线执行，以及服务端决定浏览器管理员身份。浏览器验证覆盖四个实验、会话切换、填入命令、参数错误、停止状态、并发顺序、清空时间线、缺失示例插件和三种屏幕宽度。

同步后的完整 Python 测试 **87 项通过**，包括新增的 4 项 HTTP 测试；Ruff 检查与 JavaScript 语法检查通过。实际 Chrome 浏览器运行四个实验时无页面脚本异常，桌面、平板和手机布局均无横向溢出。

## 9. 后续补充：第三次调整标记

按学习对照需求，在本轮插件机制、事件与流水线、模型工具、WebUI、示例及相关测试中添加统一的 `【第三次调整】` 中文注释。新增文件在顶部说明用途，已有文件在关键逻辑块前指出新增或扩展内容；仅调整中文说明的文件单独注明。旧阶段标记继续保留。

JavaScript、CSS、HTML、YAML 使用各自合法的注释语法，标准 JSON 文件不插入注释。标记表示本次会话的代码改动范围，不将旧有队列、会话锁、生成器流水线或加法校验误记为新增能力。

本次只添加说明性注释，并修正少量与现有实现不符的历史注释；执行语句、接口、文档字符串和现有测试逻辑不变。Python 语法树对照确认一致；阅读约定和搜索方式见 [插件学习指南](PLUGIN_GUIDE.md#本轮改动标记怎么读)。
