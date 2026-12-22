"""保存一条消息从分发到结束的追踪记录。"""

from dataclasses import dataclass, field
from time import monotonic
from typing import Any
from uuid import uuid4


@dataclass
class TraceSpan:
    """每条消息独立持有的追踪标识和按时间排列的记录。"""

    trace_id: str = field(default_factory=lambda: uuid4().hex)
    records: list[dict[str, Any]] = field(default_factory=list)

    def record(self, action: str, **fields: Any) -> None:
        """在实际发生路由或阶段切换时记录时间和相关字段。

        Args:
            action: 当前动作的名称。
            **fields: 当前动作附带的状态或名称。
        """
        self.records.append({"action": action, "time": monotonic(), **fields})
