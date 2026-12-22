"""向浏览器发布回复，由 EventBus 继续管理消息处理任务。"""
# 【第三次调整】统一网页事件的中文说明。

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
from time import perf_counter
from typing import Any

from ....message.components import Image
from ....message.message_event_result import MessageChain, MessageEventResult
from ...astr_message_event import AstrMessageEvent


@dataclass(repr=False)
class WebMessageEvent(AstrMessageEvent):
    """将消息关联到浏览器对应的线程安全通知流。

    Attributes:
        platform_id: 会话历史和锁使用的平台命名空间。
        request_id: 单条提交消息的标识，与会话标识不同。
        updates: 与 Flask 轮询接口共享的浏览器通知列表。
        update_lock: 保护 Flask 线程和事件循环之间共享的通知列表。
        submitted_at: 用于计算消息耗时的单调时钟时间戳。
    """

    platform_id: str = "web"
    request_id: str = ""
    updates: list[dict[str, Any]] = field(default_factory=list, repr=False)
    update_lock: Lock = field(default_factory=Lock, repr=False)
    submitted_at: float = field(default_factory=perf_counter)

    def __post_init__(self) -> None:
        """用网页请求标识关联浏览器提交和事件追踪。"""
        if self.request_id:
            self.trace.trace_id = self.request_id

    def publish(
        self,
        kind: str,
        text: str | None = None,
        *,
        parts: list[dict[str, str]] | None = None,
    ) -> None:
        """按实际发生顺序追加入队、回复或完成通知。

        Args:
            kind: 浏览器能够识别的通知类型。
            text: 回复正文；入队和完成通知中省略此字段。
            parts: 含可显示图片时提供的有序消息段。
        """
        update = {
            "type": kind,
            "request_id": self.request_id,
            "session_id": self.message_obj.session_id,
            "elapsed_ms": round((perf_counter() - self.submitted_at) * 1000, 1),
        }
        if text is not None:
            update["text"] = text
        if parts is not None:
            update["parts"] = parts
        if kind == "completed":
            update["error"] = self.error
            update["stopped"] = self.is_stopped()
            # 【第四次调整】完成通知发出时复制阶段轨迹，供 Flask 线程读取。
            update["stages"] = self.stage_trace.copy()
        with self.update_lock:
            self.updates.append(update)

    async def send(self, result: MessageEventResult) -> None:
        """每条回复产生后立即发布，不等待整条消息处理结束。

        Args:
            result: RespondStage 提供的已装饰回复。
        """
        parts = []
        has_image = False
        for segment in result.chain:
            if (
                isinstance(segment, Image)
                and segment.url
                and segment.url.startswith(
                    (
                        "https://",
                        "http://",
                        "data:image/png;base64,",
                        "data:image/jpeg;base64,",
                        "data:image/gif;base64,",
                        "data:image/webp;base64,",
                    )
                )
            ):
                parts.append({"type": "image", "url": segment.url})
                has_image = True
            else:
                text = MessageChain([segment]).get_plain_text(
                    with_other_comps_mark=True
                )
                parts.append({"type": "text", "text": text})
        # 用户可见图片保持消息链顺序。旧消息仍可使用 text 字段展示。
        self.publish(
            "reply",
            result.get_plain_text(with_other_comps_mark=True),
            parts=parts if has_image else None,
        )
        self._has_send_oper = True
