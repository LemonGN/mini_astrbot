"""通过斜杠命令向用户发送一张随插件提供的示例图片。"""

from base64 import b64encode
from collections.abc import AsyncGenerator
from pathlib import Path

from astrbot_mini.api.event import AstrMessageEvent, MessageEventResult, filter
from astrbot_mini.api.message_components import Image, Plain
from astrbot_mini.api.star import Star, register


@register("image_reply", "Mini AstrBot", "用 /image 发送一张示例图片", "1.0.0")
class ImageReplyPlugin(Star):
    """示例插件以消息链交回图片，平台适配器负责展示。"""

    async def initialize(self) -> None:
        """启动时读取随插件打包的 PNG，并编码一次供命令复用。"""
        sample = Path(__file__).with_name("sample.png").read_bytes()
        self.image_url = f"data:image/png;base64,{b64encode(sample).decode('ascii')}"

    @filter.command("image")
    async def send_image(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """把图片回复交给装饰和发送阶段。

        Args:
            event: 匹配到 /image 的消息事件。

        Yields:
            包含一段说明和一张图片的消息链。
        """
        yield event.chain_result([Plain("示例图片"), Image(url=self.image_url)])
