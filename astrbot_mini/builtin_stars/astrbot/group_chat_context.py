"""Collect group messages between agent requests, partitioned by UMO."""

from collections import deque
from datetime import datetime
from uuid import uuid4

from ...api.event import AstrMessageEvent, MessageChain
from ...api.message_components import At, Image, Plain, Reply
from ...api.provider import ProviderRequest
from ...core.platform.message_type import MessageType

GROUP_HISTORY_HEADER = (
    "<system_reminder>You are in a group chat. "
    "Belows are group chat context after your last reply:\n"
    "--- BEGIN CONTEXT---\n"
)
GROUP_HISTORY_FOOTER = "\n--- END CONTEXT ---\n</system_reminder>"


class GroupChatContext:
    """Cache pending group speech until the next addressed message."""

    def __init__(self, max_records: int) -> None:
        """Set up independent windows for each group.

        Args:
            max_records: Maximum queued messages, including the current question.
        """
        self.max_records = max_records
        self.raw_records: dict[str, deque[tuple[str, str]]] = {}

    async def handle_message(self, event: AstrMessageEvent) -> None:
        """Capture the sender, time and a text representation of this message.

        Args:
            event: An incoming group message that did not match a command.
        """
        if event.get_message_type() is not MessageType.GROUP_MESSAGE:
            return
        parts = [f"[{event.get_sender_name()}/{datetime.now():%H:%M:%S}]:"]
        for part in event.get_messages():
            if isinstance(part, Plain):
                parts.append(part.text)
            elif isinstance(part, Image):
                parts.append("[Image]")
            elif isinstance(part, At):
                if str(part.qq) in (event.get_self_id(), "all"):
                    parts.insert(1, "⚠️[DIRECTED AT YOU]")
                parts.append(f"[At: {part.name or part.qq}]")
            elif isinstance(part, Reply):
                text = part.message_str or MessageChain(
                    part.chain or []
                ).get_plain_text(True)
                parts.append(
                    f"[Quote({part.sender_nickname}: {text[:200]})]"
                    if text
                    else "[Quote]"
                )

        # EventBus serializes a UMO. No await separates the deque mutation and event marker.
        records = self.raw_records.setdefault(
            event.unified_msg_origin, deque(maxlen=self.max_records)
        )
        record_id = uuid4().hex
        records.append((record_id, " ".join(parts)))
        event.set_extra("_group_context_record_id", record_id)

    async def on_req_llm(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        """Append the preceding messages to the current user content exactly once.

        Args:
            event: Event whose record marks the end of the requested window.
            req: Request receiving a separate text block after the user's prompt.
        """
        umo = event.unified_msg_origin
        records = self.raw_records.get(umo)
        current = event.get_extra("_group_context_record_id")
        if not records or not current:
            return
        # Match by ID even if the bounded queue has already evicted older records.
        # A second request from the same event must never consume newer messages.
        for position, (record_id, _) in enumerate(records):
            if record_id == current:
                break
        else:
            return
        prior = [records.popleft()[1] for _ in range(position)]
        records.popleft()  # The current question is already present in req.prompt.
        if not records:
            self.raw_records.pop(umo)
        if prior:
            req.extra_user_content_parts.append(
                {
                    "type": "text",
                    "text": GROUP_HISTORY_HEADER
                    + "\n".join(prior)
                    + GROUP_HISTORY_FOOTER,
                }
            )

    async def remove_session(self, event: AstrMessageEvent) -> int:
        """Discard pending messages after a successful reset reply.

        Args:
            event: Reset command identifying the group to clear.

        Returns:
            Number of pending messages removed.
        """
        return len(self.raw_records.pop(event.unified_msg_origin, ()))
