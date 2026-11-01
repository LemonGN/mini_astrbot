"""Select an input adapter and signal the bus when that adapter stops."""

import asyncio

from ..config import AstrBotConfig
from .astr_message_event import AstrMessageEvent
from .sources.terminal.terminal_adapter import TerminalAdapter


class PlatformManager:
    """Run terminal or browser input against the application's shared queue."""

    def __init__(
        self,
        event_queue: asyncio.Queue[AstrMessageEvent | None],
        config: AstrBotConfig,
    ) -> None:
        """Keep references to the shared queue and adapter configuration.

        Args:
            event_queue: Queue consumed by the application's EventBus.
            config: Selected platform and local HTTP port.
        """
        self.event_queue = event_queue
        self.config = config

    async def initialize(self) -> None:
        """Create the selected adapter without starting its input loop.

        Raises:
            RuntimeError: The platform is unknown or web dependencies are missing.
        """
        if self.config.platform_name == "terminal":
            self.adapter = TerminalAdapter(self.event_queue)
        elif self.config.platform_name == "web":
            try:
                # Terminal mock mode remains usable without third-party packages.
                from .sources.web.web_adapter import WebAdapter
            except ImportError:
                raise RuntimeError(
                    "Install web dependencies with: python -m pip install "
                    "-r mini_astrbot/requirements.txt"
                ) from None
            self.adapter = WebAdapter(self.event_queue, port=self.config.web_port)
        else:
            raise RuntimeError("Unknown platform; choose terminal or web.")

    async def run(self, demo: bool = False) -> None:
        """Run the adapter and always signal the end of its input.

        Args:
            demo: Replay terminal samples instead of reading keyboard input.
        """
        try:
            await self.adapter.run(demo=demo)
        finally:
            self.event_queue.put_nowait(None)
