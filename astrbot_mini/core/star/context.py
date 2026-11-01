"""面向插件的共享服务入口；这个 Context 在第一阶段就已经存在。

Context 与 PipelineContext 没有继承关系，它只暴露插件需要的服务。
/reset 使用 conversation_manager，/help 使用 commands；它们引用的都是框架已有对象。
"""

from dataclasses import dataclass, field

from ..conversation_mgr import ConversationManager


@dataclass
class Context:
    """只向插件暴露需要的服务，与 PipelineContext 分别服务于不同层。

    Attributes:
        conversation_manager: 与 Agent 共用的历史管理器引用。
        commands: 管理器加载成功后填入的命令名列表，不含斜杠。
    """

    conversation_manager: ConversationManager
    commands: list[str] = field(default_factory=list)
