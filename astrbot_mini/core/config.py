"""小项目的集中配置：默认值与环境变量在这里汇合，不依赖大项目配置系统。"""

# 教学版单独管理配置，不依赖父项目的配置系统。
import os
from dataclasses import dataclass, field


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
    # 【第三次调整】新增管理员 ID 配置，从 MINI_ADMINS 读取；默认不授予管理员权限。
    admins_id: list[str] = field(
        default_factory=lambda: [
            user.strip()
            for user in os.environ.get("MINI_ADMINS", "").split(",")
            if user.strip()
        ]
    )
