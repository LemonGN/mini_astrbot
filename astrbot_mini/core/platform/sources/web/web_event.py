"""Publish browser replies while EventBus retains ownership of processing."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
from time import perf_counter
from typing import Any

from ....message.message_event_result import MessageEventResult
from ...astr_message_event import AstrMessageEvent


@dataclass(repr=False)
class WebMessageEvent(AstrMessageEvent):
    """Associate a message with a browser's thread-safe update stream.

    Attributes:
        platform_id: Namespace used for session history and locks.
        request_id: Identifier for one submitted message, not a session.
        updates: Browser update list shared with Flask's polling endpoint.
        update_lock: Protects updates across Flask threads and the event loop.
        submitted_at: Monotonic timestamp used to report elapsed milliseconds.
    """

    platform_id: str = "web"
    request_id: str = ""
    updates: list[dict[str, Any]] = field(default_factory=list, repr=False)
    update_lock: Lock = field(default_factory=Lock, repr=False)
    submitted_at: float = field(default_factory=perf_counter)

    def publish(self, kind: str, text: str | None = None) -> None:
        """Append queued, reply, or completed updates in their original order.

        Args:
            kind: Update type understood by the browser.
            text: Reply content, omitted for queue and completion notifications.
        """
        update = {
            "type": kind,
            "request_id": self.request_id,
            "session_id": self.message_obj.session_id,
            "elapsed_ms": round((perf_counter() - self.submitted_at) * 1000, 1),
        }
        if text is not None:
            update["text"] = text
        if kind == "completed":
            update["error"] = self.error
            update["stopped"] = self.is_stopped()
        with self.update_lock:
            self.updates.append(update)

    async def send(self, result: MessageEventResult) -> None:
        """Publish each reply immediately instead of waiting for event completion.

        Args:
            result: Decorated reply supplied by RespondStage.
        """
        self.publish("reply", result.text)
