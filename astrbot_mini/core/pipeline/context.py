"""保存流水线共用的配置、服务与 Agent 运行时。"""

from dataclasses import dataclass, field

from ..astr_agent_runtime.runtime import AstrAgentRuntime
from ..config import AstrBotConfig
from ..conversation_mgr import ConversationManager
from ..provider.provider import Provider
from ..skills.skill_manager import SkillManager
from ..star.star_manager import PluginManager


@dataclass
class PipelineContext:
    """同一流水线的所有阶段共享服务，当前回合的协议消息由执行器单独维护。"""

    config: AstrBotConfig
    plugin_manager: PluginManager
    conversation_manager: ConversationManager
    provider: Provider
    skill_manager: SkillManager = field(default_factory=SkillManager)
    agent_runtimes: dict[str, AstrAgentRuntime] = field(init=False)

    def __post_init__(self) -> None:
        """Mini 仅注册 AstrBot 的内置运行时。"""
        runtime = AstrAgentRuntime(self)
        self.agent_runtimes = {"astrbot": runtime}
        self.plugin_manager.context.subagents = runtime.subagents
