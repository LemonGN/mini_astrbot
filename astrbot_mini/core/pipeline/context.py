"""流水线可使用的共享服务集合，通过构造参数注入已有对象。

本数据类一直存在；【第二阶段调整】plugin_manager 现在提供处理器元数据，
Agent 请求与历史读写迁入 AgentRequestSubStage，但仍使用这里保存的同一组服务。
Context 保存“可以使用谁”，AstrMessageEvent 保存“这条消息处理到哪里”。
"""

from dataclasses import dataclass

from ..agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from ..config import AstrBotConfig
from ..conversation_mgr import ConversationManager
from ..star.star_manager import PluginManager


@dataclass
class PipelineContext:
    """保存流水线各阶段共享的服务引用，不保存当前消息的临时状态。

    Attributes:
        config: 回复前缀、模型步数上限等运行配置。
        plugin_manager: 提供已初始化插件与处理器元数据的管理器。
        conversation_manager: 以 UMO 为键的历史服务。
        agent_runner: 持有所选 Provider 与可用工具的 Agent 执行器。
    """

    # dataclass 自动生成构造函数，字段保存传入对象的引用；不会深拷贝这些管理器或 Runner。
    config: AstrBotConfig
    plugin_manager: PluginManager
    conversation_manager: ConversationManager
    agent_runner: ToolLoopAgentRunner
