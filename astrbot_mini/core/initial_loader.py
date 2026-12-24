"""启动衔接层：把命令行选择转换为配置，再交给生命周期对象。

【第二阶段调整】本文件不再分别清理插件和 Provider，而是在 finally 中调用统一的
lifecycle.stop()。这里关注“先初始化、再运行、最后收尾”，不处理具体消息。
下一步阅读 core_lifecycle.py，观察真正持有组件的对象。

在原版中：
main.py 调用
        ↓
InitialLoader 的三个工作
        ├── 创建并初始化 AstrBotCoreLifecycle
        ├── 创建 AstrBotDashboard，并传入同一个 lifecycle  （mini中没有）
        └── 并发运行核心与 Dashboard    （mini中没有）
"""

import json

from .config import AstrBotConfig
from .core_lifecycle import AstrBotCoreLifecycle
from .utils.path_utils import get_astrbot_data_path


class InitialLoader:
    """组织初始化、持续运行和退出清理的先后顺序。"""

    async def start(
        self,
        provider_name: str = "deepseek",
        platform_name: str = "terminal",
        web_port: int = 6190,
    ) -> None:
        """初始化并运行 Mini，始终尝试回收已创建的资源。

        Args:
            provider_name: 模型服务名称。正常启动使用 DeepSeek，测试可注入替身。
            platform_name: 本次启动的终端或网页适配器。
            web_port: 网页适配器监听的本地 HTTP 端口。

        Raises:
            ValueError: 流水线配置文件读取失败，或格式和参数有误。
        """
        # 【第四次调整】从独立数据目录加载运行规则。缺少文件时使用默认值，
        # 文件存在时检查是否为 JSON 对象、是否只包含支持的字段，再交给 AstrBotConfig 校验。
        config_path = get_astrbot_data_path() / "cmd_config.json"
        try:
            try:
                settings = json.loads(config_path.read_text(encoding="utf-8-sig"))
            except FileNotFoundError:
                settings = {}
            if not isinstance(settings, dict):
                raise ValueError("Expected a JSON object.")
            unknown_keys = settings.keys() - {
                "session_allowlist",
                "disabled_sessions",
                "blocked_keywords",
                "rate_limit_count",
                "rate_limit_seconds",
                "rate_limit_strategy",
                "agent_runner_type",
                "provider_ltm_settings",
                "subagents",
            }
            if unknown_keys:
                raise ValueError(
                    f"Unknown settings: {', '.join(sorted(unknown_keys))}."
                )
            config = AstrBotConfig(
                provider_name=provider_name,
                platform_name=platform_name,
                web_port=web_port,
                **settings,
            )
        except (ValueError, OSError, OverflowError) as exc:
            raise ValueError(f"Could not load {config_path}: {exc}") from exc

        # 这里的 lifecycle 是局部变量，不是 InitialLoader 的成员；对象创建后尚未启动任何消息任务。
        lifecycle = AstrBotCoreLifecycle()
        try:
            # 配置先交给生命周期装配组件。await 等待初始化完成，避免终端提前接收到消息。
            await lifecycle.initialize(config)
            await lifecycle.start()
        finally:
            # 【第二阶段调整】初始化中途失败也会进入 finally，由 stop 检查哪些资源已经创建。
            # 插件清理即使出错，也应继续尝试关闭 Provider；具体顺序统一在生命周期中定义。
            await lifecycle.stop()
