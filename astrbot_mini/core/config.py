"""小项目的集中配置：默认值与环境变量在这里汇合，不依赖大项目配置系统。"""

# 教学版单独管理配置，不依赖父项目的配置系统。
import os
from dataclasses import dataclass, field
from math import isfinite


def _env_items(name: str) -> list[str]:
    """读取逗号分隔的设置并忽略空项。

    Args:
        name: 要读取的环境变量名。

    Returns:
        去除首尾空白后的非空条目。
    """
    return [
        item.strip() for item in os.environ.get(name, "").split(",") if item.strip()
    ]


@dataclass
class AstrBotConfig:
    """通过数据类保存配置，供生命周期、流水线和 Provider 读取。

    Attributes:
        bot_name: 发送前添加到回复中的名称，不会写入模型的历史回复。
        max_agent_steps: 每次聊天最多请求模型的次数，工具执行本身不单独计步。
        provider_name: 模型来源；入口会根据命令行参数选择 deepseek 或 mock。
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
        agent_runner_type: 内置 Agent 或第三方 Agent 的离线演示。
    """

    bot_name: str = "MiniAstrBot"
    max_agent_steps: int = 4
    provider_name: str = "deepseek"
    # default_factory 在每次创建配置实例时运行，能够读取当时的环境变量。
    # 若直接在类定义中读取，取到的则会是模块导入时的环境值。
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
    admins_id: list[str] = field(default_factory=lambda: _env_items("MINI_ADMINS"))
    session_allowlist: list[str] = field(
        default_factory=lambda: _env_items("MINI_SESSION_ALLOWLIST")
    )
    disabled_sessions: list[str] = field(
        default_factory=lambda: _env_items("MINI_DISABLED_SESSIONS")
    )
    blocked_keywords: list[str] = field(
        default_factory=lambda: _env_items("MINI_BLOCKED_KEYWORDS")
    )
    rate_limit_count: int = field(
        default_factory=lambda: int(os.environ.get("MINI_RATE_LIMIT_COUNT", "0"))
    )
    rate_limit_seconds: float = field(
        default_factory=lambda: float(os.environ.get("MINI_RATE_LIMIT_SECONDS", "10"))
    )
    rate_limit_strategy: str = field(
        default_factory=lambda: os.environ.get("MINI_RATE_LIMIT_STRATEGY", "discard")
    )
    agent_runner_type: str = field(
        default_factory=lambda: os.environ.get("MINI_AGENT_RUNNER", "local")
    )

    def __post_init__(self) -> None:
        """检查限流参数和 Agent 分支设置。

        Raises:
            ValueError: 条数、时间窗口、策略或 Agent 类型无效。
        """
        if self.rate_limit_count < 0:
            raise ValueError("MINI_RATE_LIMIT_COUNT must be non-negative.")
        if not isfinite(self.rate_limit_seconds) or self.rate_limit_seconds <= 0:
            raise ValueError("MINI_RATE_LIMIT_SECONDS must be finite and positive.")
        if self.rate_limit_strategy not in {"discard", "stall"}:
            raise ValueError("MINI_RATE_LIMIT_STRATEGY must be discard or stall.")
        if self.agent_runner_type not in {"local", "third-party-demo"}:
            raise ValueError("MINI_AGENT_RUNNER must be local or third-party-demo.")
