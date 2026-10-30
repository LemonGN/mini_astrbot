"""把生命周期创建的服务集中交给流水线，避免每个阶段重复创建组件。

这里的 Context 是依赖的集合，不保存单条消息的处理进度；消息、命令处理器、
待发送结果和停止标记都放在 AstrMessageEvent 中。两个对象的职责可以结合阅读。
"""

from dataclasses import dataclass

from ..agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from ..config import AstrBotConfig
from ..conversation_mgr import ConversationManager
from ..star.star_manager import PluginManager


@dataclass
class PipelineContext:
    """保存所有阶段共享的组件引用。

    Attributes:
        config: 应用配置，例如回复前缀中的机器人名称和 Agent 最大调用步数。
        plugin_manager: 提供“命令名 -> 已绑定插件实例的方法”的查找表。
        conversation_manager: 按会话读取、保存和清空历史消息。
        agent_runner: 运行“请求模型 -> 执行工具 -> 再请求模型”的循环。
    """

    # dataclass 自动生成构造方法；传入的是现有服务对象，并不会复制这些服务。
    config: AstrBotConfig
    plugin_manager: PluginManager
    conversation_manager: ConversationManager
    agent_runner: ToolLoopAgentRunner
