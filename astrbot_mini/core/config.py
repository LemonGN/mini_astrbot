"""Mini AstrBot 的运行配置、默认值和校验。"""

# 教学版单独管理配置，不依赖父项目的配置系统。
import os
from dataclasses import dataclass, field
from math import isfinite

DEFAULT_LTM_SETTINGS = {
    "group_icl_enable": False,
    "group_message_max_cnt": 1000,
    "group_message_history_enable": False,
    "group_message_history_max_cnt": 700,
}
DEFAULT_SUBAGENT_SETTINGS = {
    "enabled": False,
    "max_concurrent_agents": 3,
    "task_timeout": 600,
}


@dataclass
class AstrBotConfig:
    """通过数据类保存配置，供生命周期、流水线和 Provider 读取。

    Attributes:
        bot_name: 发送前添加到回复中的名称，不会写入模型的历史回复。
        max_agent_steps: 允许使用工具的轮数上限，用完后模型还可进行一次无工具总结。
        provider_name: 模型来源。应用使用 DeepSeek，测试可指定替身。
        deepseek_api_key: 从环境变量读取的密钥，不包含在实例的 repr 输出中。
        deepseek_model: 从环境变量读取的模型名称，未设置时使用示例默认值。
        deepseek_base_url: 交给兼容 OpenAI 协议客户端的 API 基础地址。
        system_prompt: DeepSeek 每次请求前放置的系统指令，不属于用户会话历史。
        platform_name: 命令行选择的输入适配器：terminal 或 web。
        web_port: 网页适配器使用的本地 HTTP 端口。
        admins_id: 具备管理员角色的发送者 ID。
        session_allowlist: 允许通过的完整会话键或群 ID，留空时关闭检查。
        disabled_sessions: 整体禁用的会话键。
        blocked_keywords: 在输入正文中按字面匹配的禁用词。
        rate_limit_count: 每个会话在窗口内可通过的消息数，零表示关闭。
        rate_limit_seconds: 滑动窗口的秒数。
        rate_limit_strategy: 超限后丢弃消息或等待名额。
        agent_runner_type: 保留已有配置中的 local，使用内置 Agent。
        provider_ltm_settings: Independent limits and switches for group context and history.
        subagents: 子代理开关、并发数和任务超时秒数。
    """

    bot_name: str = "MiniAstrBot"
    max_agent_steps: int = 4
    provider_name: str = "deepseek"
    # default_factory 在每次创建配置实例时运行，能够读取当时的环境变量。
    # 若直接在类定义中读取，取到的则会是模块导入时的环境值。
    # field 用来自定义字段的行为， 用来通过参数控制字段的默认值
    deepseek_api_key: str = field(
        default_factory=lambda: os.environ.get("DEEPSEEK_API_KEY", ""), repr=False
    )
    deepseek_model: str = field(
        default_factory=lambda: os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")
    )
    deepseek_base_url: str = "https://api.deepseek.com"
    system_prompt: str = (
        "You are a helpful assistant. Reply in the user's language. "
        "Use the calculate tool for arithmetic involving two numbers. "
        "If a tool reports an error, explain it instead of inventing a result."
    )
    platform_name: str = "terminal"
    web_port: int = 6190
    admins_id: list[str] = field(
        default_factory=lambda: [
            item.strip()
            for item in os.environ.get("MINI_ADMINS", "").split(",")
            if item.strip()
        ]
    )
    # 【第四次调整】运行规则由 InitialLoader 从 cmd_config.json 读取。文件缺失时使用这里的默认值。
    session_allowlist: list[str] = field(default_factory=list)
    disabled_sessions: list[str] = field(default_factory=list)
    blocked_keywords: list[str] = field(default_factory=list)
    rate_limit_count: int = 0
    rate_limit_seconds: float = 10
    rate_limit_strategy: str = "discard"
    agent_runner_type: str = "local"
    provider_ltm_settings: dict[str, bool | int] = field(default_factory=dict)
    subagents: dict[str, bool | int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """在启动前校验 JSON 配置转换得到的流水线参数。

        Raises:
            ValueError: 会话或关键词列表、限流参数或 Agent 类型无效。
        """
        for name in ("session_allowlist", "disabled_sessions", "blocked_keywords"):
            items = getattr(self, name)
            if not isinstance(items, list) or not all(
                isinstance(item, str) for item in items
            ):
                raise ValueError(f"{name} must be an array of strings.")
        if type(self.rate_limit_count) is not int or self.rate_limit_count < 0:
            raise ValueError("rate_limit_count must be a non-negative integer.")
        if (
            type(self.rate_limit_seconds) not in (int, float)
            or not isfinite(self.rate_limit_seconds)
            or self.rate_limit_seconds <= 0
        ):
            raise ValueError("rate_limit_seconds must be a finite positive number.")
        if self.rate_limit_strategy not in ("discard", "stall"):
            raise ValueError("rate_limit_strategy must be discard or stall.")
        if self.agent_runner_type != "local":
            raise ValueError(
                "Mini 仅支持内置 Agent，请将 agent_runner_type 设为 local。"
            )
        if not isinstance(self.provider_ltm_settings, dict):
            raise ValueError("provider_ltm_settings must be an object.")
        unknown = self.provider_ltm_settings.keys() - DEFAULT_LTM_SETTINGS.keys()
        if unknown:
            raise ValueError(
                f"Unknown provider_ltm_settings: {', '.join(sorted(unknown))}."
            )
        self.provider_ltm_settings = DEFAULT_LTM_SETTINGS | self.provider_ltm_settings
        for name, value in self.provider_ltm_settings.items():
            if name.endswith("_enable"):
                if type(value) is not bool:
                    raise ValueError(f"{name} must be a boolean.")
            elif type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer.")
        if not isinstance(self.subagents, dict):
            raise ValueError("subagents 必须是 JSON 对象。")
        if unknown := self.subagents.keys() - DEFAULT_SUBAGENT_SETTINGS.keys():
            raise ValueError(f"未知的子代理设置：{', '.join(sorted(unknown))}。")
        self.subagents = DEFAULT_SUBAGENT_SETTINGS | self.subagents
        if type(self.subagents["enabled"]) is not bool:
            raise ValueError("subagents.enabled 必须是布尔值。")
        for name in ("max_concurrent_agents", "task_timeout"):
            value = self.subagents[name]
            if type(value) is not int or value < 1:
                raise ValueError(f"subagents.{name} 必须是正整数。")
