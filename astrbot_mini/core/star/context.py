"""定义插件可使用的共享服务，避免插件依赖全局变量或自行组装核心组件。"""

from dataclasses import dataclass, field

from ..conversation_mgr import ConversationManager


@dataclass
class Context:
    """通过依赖注入向插件暴露会话管理器和已注册命令。

    同一次运行中的插件收到同一个 Context。例如 /reset 通过
    conversation_manager 清空历史，/help 通过 commands 展示命令。
    这里不同于 pipeline/context.py：后者供流水线使用，持有的服务更多。

    Attributes:
        conversation_manager: 框架共享的会话历史管理器。
        commands: 插件管理器完成加载后写入的命令名列表，不含前导斜杠。
    """

    conversation_manager: ConversationManager
    # 每个 Context 创建自己的列表，避免可变默认值被不同上下文意外共享。
    commands: list[str] = field(default_factory=list)
