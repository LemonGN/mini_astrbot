"""选择输入适配器，并在适配器停止时通知事件总线。"""

import asyncio
from typing import TYPE_CHECKING

from ..config import AstrBotConfig
from .astr_message_event import AstrMessageEvent
from .sources.terminal.terminal_adapter import TerminalAdapter

if TYPE_CHECKING:
    from ..star.star_manager import PluginManager


class PlatformManager:
    """让终端或浏览器输入共用应用的消息队列。"""

    def __init__(
        self,
        event_queue: asyncio.Queue[AstrMessageEvent | None],
        config: AstrBotConfig,
        plugin_manager: "PluginManager | None" = None,
    ) -> None:
        """保存共享队列、适配器配置和插件管理器引用。

        Args:
            event_queue: 由应用 EventBus 消费的队列。
            config: 选择的平台和本地 HTTP 端口。
            plugin_manager: 已加载的插件管理器，用于生成网页学习目录。
        """
        self.event_queue = event_queue
        self.config = config
        # 【第三次调整】构造函数新增可选插件管理器引用，供网页适配器读取实际注册信息。
        self.plugin_manager = plugin_manager

    async def initialize(self) -> None:
        """创建选定的适配器，此时不启动输入循环。

        Raises:
            RuntimeError: 平台名称未知，或缺少网页模式依赖。
        """
        if self.config.platform_name == "terminal":
            self.adapter = TerminalAdapter(self.event_queue)
        elif self.config.platform_name == "web":
            try:
                # 只有选择网页平台时才导入 Flask 适配器。
                from .sources.web.web_adapter import WebAdapter
            except ImportError:
                raise RuntimeError(
                    "Install web dependencies with: python -m pip install "
                    "-r mini_astrbot/requirements.txt"
                ) from None
            # 【第三次调整】向网页适配器注入插件管理器与运行配置，终端继续使用原有路径。
            self.adapter = WebAdapter(
                self.event_queue,
                port=self.config.web_port,
                plugin_manager=self.plugin_manager,
                config=self.config,
            )
        else:
            raise RuntimeError("Unknown platform; choose terminal or web.")

    async def run(self, demo: bool = False) -> None:
        """运行适配器，并确保退出时发出输入结束标记。

        Args:
            demo: 重放终端示例，而不是读取键盘输入。
        """
        try:
            await self.adapter.run(demo=demo)
        finally:
            self.event_queue.put_nowait(None)
