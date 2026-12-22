"""Bounded snapshots of message state. Never traverse clients or evaluate properties."""

import dataclasses
import math
import re
from enum import Enum
from functools import partial
from itertools import islice
from typing import Any

from astrbot_mini.core.agent.message import Message
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
from astrbot_mini.core.star.star_handler import StarHandlerMetadata
from pydantic import BaseModel

SECRET = re.compile(
    r"passw(or)?d|secret|api[_-]?key|authorization|cookie|credential|private[_-]?key|"
    r"(?:^|[_-])(?:access[_-]?|refresh[_-]?|auth[_-]?|bot[_-]?)token$",
    re.I,
)
INLINE = re.compile(
    r"(?i)(bearer\s+|(?:token|password|secret|api[_-]?key|authorization)[\"']?\s*[:=]\s*[\"']?)([^\s&\"',}]+)"
)
SKIP = {
    "raw_message",
    "bot",
    "client",
    "trace",
    "span",
    "default_config_tmpl",
    "async_stream",
}


def clean(text: str, limit: int = 16384) -> str:
    """Limit untrusted strings and strip inline secrets and binary payloads."""
    if text.startswith(("base64://", "data:image/", "data:audio/", "data:video/")):
        return f"<media · {len(text)} chars>"
    part = text[:limit].encode("utf-8", "replace").decode()
    part = INLINE.sub(r"\1••••", part)
    return part if len(text) <= limit else part + f"… [截断，原长 {len(text)}]"


def freeze(value: Any) -> Any:
    """Copy plain values, keeping an explicit marker for each omission."""
    budget = 2000
    remaining = 90000
    seen = set()

    def visit(item, depth):
        nonlocal budget, remaining
        budget -= 1
        if budget < 0 or remaining <= 0 or depth > 13:
            return "<截断>"
        if isinstance(item, Enum):
            return visit(item.value, depth + 1)
        if item is None or isinstance(item, bool):
            return item
        if isinstance(item, int):
            return item if abs(item) < 2**53 else str(item)
        if isinstance(item, float):
            return item if math.isfinite(item) else str(item)
        if isinstance(item, str):
            text = clean(item, min(remaining, 16384))
            remaining -= len(text)
            return text
        if isinstance(item, (bytes, bytearray, memoryview)):
            return f"<{len(item)} bytes>"
        if isinstance(item, StarHandlerMetadata):
            return item.handler_full_name
        if isinstance(item, partial):
            return visit(item.func, depth + 1)
        if callable(item):
            return getattr(item, "__qualname__", type(item).__name__)
        if id(item) in seen:
            return "<循环引用>"
        seen.add(id(item))
        try:
            if isinstance(item, (list, tuple, set, frozenset)):
                values = [visit(v, depth + 1) for v in islice(item, 160)]
                if len(item) > 160:
                    values.append(f"<省略 {len(item) - 160} 项>")
                return values
            if isinstance(item, dict):
                fields = item
            elif isinstance(item, (BaseModel, AstrBotMessage)):
                fields = vars(item)
                if isinstance(item, Message):
                    fields = dict(fields)
                    for flag in ("_no_save", "_turn_continuation"):
                        if getattr(item, flag, False):
                            fields[flag] = True
            elif dataclasses.is_dataclass(item):
                fields = {
                    f.name: getattr(item, f.name, None)
                    for f in dataclasses.fields(item)
                }
            else:
                return f"<{type(item).__name__}>"
            result = {}
            for key, val in islice(fields.items(), 160):
                name = (
                    clean(str(key), 160)
                    if isinstance(key, (int, str))
                    else type(key).__name__
                )
                if SECRET.search(name):
                    result[name] = "••••"
                elif name in SKIP and val is not None:
                    result[name] = f"<{type(val).__name__}>"
                else:
                    result[name] = visit(val, depth + 1)
            if len(fields) > 160:
                result["…"] = "<截断>"
            return result
        finally:
            seen.remove(id(item))

    try:
        return visit(value, 0)
    except Exception:
        return f"<无法读取 {type(value).__name__}>"


def event_state(event):
    """Read adapter fields and computed event identifiers at the same boundary."""
    return freeze(
        {
            "unified_msg_origin": event.unified_msg_origin,
            "session_id": event.message_obj.session_id,
            "is_stopped": event.is_stopped(),
            "completed": event.completed.is_set(),
            # The adapter update list is shared with all sessions in this browser.
            **{
                k: v
                for k, v in vars(event).items()
                if k not in {"updates", "update_lock", "completed"}
            },
        }
    )
