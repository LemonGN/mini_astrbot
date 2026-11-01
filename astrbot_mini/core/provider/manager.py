"""根据配置创建模型服务，并统一提供获取实例和关闭客户端的入口。

生命周期先等待 initialize() 完成，再把 get_provider() 返回的实例交给 Agent。
这样，Agent 无须了解 API 密钥、SDK 导入和不同模型服务的构造方式。


# 注意： 延迟导入： 先让软件运行起来， 缺什么通过抛出异常来提醒
# 延迟导入让离线教学模式在未安装 SDK 的环境中也能运行。因为毕竟不是没有sdk就没法用miniastrbot了

提供商适配器管理器(ProviderManager)负责根据配置创建 指定的提供商适配器（例如 DeepseekProvider）的实例


"""

import logging

from ..config import AstrBotConfig
from .provider import Provider
from .sources.mock_source import MockProvider

logger = logging.getLogger(__name__)


class ProviderManager:
    """持有一个模型服务实例，将配置选择与 Agent 的执行流程分开。"""

    def __init__(self, config: AstrBotConfig) -> None:
        """保存配置，暂不创建网络客户端或发起模型请求。

        Args:
            config: 模型服务的选择，以及 DeepSeek 的密钥、地址、模型等配置。
        """
        self.config = config
        # 先保存“尚未初始化”的状态；只有 initialize 成功后，get_provider 才允许取出实例。
        self.provider: Provider | None = None

    async def initialize(self) -> None:
        """创建明确指定的模型服务，配置不完整时直接报告启动错误。

        Raises:
            RuntimeError: 模型服务名称无效，或 DeepSeek 缺少密钥、所需 SDK。
        """
        if self.config.provider_name == "mock":
            # Mock 只依赖标准库；这个分支不会导入 OpenAI SDK，也不需要密钥。
            self.provider = MockProvider()
            logger.info("[provider] MockProvider initialized; no API key is required.")
        elif self.config.provider_name == "deepseek":
            # 用户选择真实服务时，配置错误必须显式暴露，避免误以为已调用真实模型。
            if not self.config.deepseek_api_key.strip():
                raise RuntimeError(
                    "Set DEEPSEEK_API_KEY before starting DeepSeek. "
                    "Use --provider mock for offline practice."
                )
            try:
                # 延迟导入让离线教学模式在未安装 SDK 的环境中也能运行。因为毕竟不是没有sdk就没法用miniastrbot了
                from .sources.deepseek_source import DeepSeekProvider
            except ImportError:
                raise RuntimeError(
                    "Install the SDK with: python -m pip install "
                    "-r mini_astrbot/requirements.txt"
                ) from None
            self.provider = DeepSeekProvider(self.config)
            logger.info(
                "[provider] DeepSeek initialized: model=%s", self.config.deepseek_model
            )
        else:
            raise RuntimeError("Unknown provider; choose deepseek or mock.")

    async def terminate(self) -> None:
        """在事件循环退出前关闭客户端；尚未创建实例时无需清理。"""
        if self.provider is not None:
            await self.provider.close()

    def get_provider(self) -> Provider:
        """取得已经完成初始化的模型服务，供 Agent 注入使用。

        Returns:
            本次运行使用的唯一模型服务实例。

        Raises:
            RuntimeError: 尚未成功执行 initialize()，没有可用的模型服务。
        """
        if self.provider is None:
            raise RuntimeError("ProviderManager must be initialized first.")
        # 返回同一个 Provider 实例的引用，不创建第二个客户端；Runner 因而无须了解密钥或 SDK 构造。
        return self.provider
