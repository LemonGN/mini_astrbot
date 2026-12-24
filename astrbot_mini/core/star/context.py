"""面向插件的共享服务入口；这个 Context 在第一阶段就已经存在。

Context 与 PipelineContext 没有继承关系，它只暴露插件需要的服务。
/reset 使用 conversation_manager，/help 使用 commands；它们引用的都是框架已有对象。
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..config import DEFAULT_LTM_SETTINGS
from ..conversation_mgr import ConversationManager
from ..platform_message_history_mgr import PlatformMessageHistoryManager
from ..utils.active_event_registry import ActiveEventRegistry

if TYPE_CHECKING:
    from ..astr_agent_runtime.subagents import SubAgentService


@dataclass
class Context:
    """只向插件暴露需要的服务，与 PipelineContext 分别服务于不同层。

    Attributes:
        conversation_manager: 与 Agent 共用的历史管理器引用。
        commands: 管理器加载成功后填入的命令名列表，不含斜杠。
        provider_ltm_settings: Group context and history settings shared with the agent.
        message_history_manager: Platform message storage, independent of agent history.
    """

    conversation_manager: ConversationManager
    commands: list[str] = field(default_factory=list)
    provider_ltm_settings: dict[str, bool | int] = field(
        default_factory=DEFAULT_LTM_SETTINGS.copy
    )
    message_history_manager: PlatformMessageHistoryManager = field(
        default_factory=PlatformMessageHistoryManager
    )
    active_event_registry: ActiveEventRegistry = field(
        default_factory=ActiveEventRegistry
    )
    subagents: "SubAgentService | None" = field(default=None, init=False, repr=False)
