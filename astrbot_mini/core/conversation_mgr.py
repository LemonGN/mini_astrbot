"""按会话键在内存中保存模型协议消息，进程重启后历史清空。

保存的不只是聊天文本，还包括 assistant 的工具请求、对应的 tool 结果和
可能存在的 reasoning_content，保证下一次请求可以接续完整的对话协议。
"""

# 【第一阶段已有】历史的读、存都做深拷贝；【第二阶段调整】调用位置从 ProcessStage 迁入 AgentRequestSubStage。
# 深拷贝保证本轮失败可以丢弃副本；并发读改写的顺序则由新增的 EventBus 会话锁保证。
"""
EventBus 会话锁: 使得 同一会话串行处理，不同会话并发处理。 （不是多核cpu那个并行）
- 同一会话：后一条事件等待前一条完整处理结束，再取得锁开始处理。
- 不同会话：各自使用自己的锁，可以交错推进。
这里是并发，因为多个消息处理任务由同一个事件循环调度。


显然一个会话的历史可以用 history: list[dict[str, Any]] 来表示
所以 histories字典就是一个 dict[key <-> history]
"""
from copy import deepcopy
from typing import Any


class ConversationManager:
    """隔离不同会话的历史，并用深拷贝划分请求过程与已保存状态的边界。"""

    def __init__(self) -> None:
        """创建空的会话字典，以事件的 unified_msg_origin 作为会话键。"""
        self.histories: dict[str, list[dict[str, Any]]] = {}

    def get_history(self, session_id: str) -> list[dict[str, Any]]:
        """取出历史副本，允许调用方在副本上追加本轮消息。

        Args:
            session_id: 会话的唯一标识，正常聊天时使用事件的统一来源键。

        Returns:
            完整协议消息的深拷贝；会话不存在时返回一个新的空列表。
        """
        # 工具参数等字段可能嵌套字典和列表，浅拷贝仍会共享这些内部对象。
        return deepcopy(self.histories.get(session_id, []))

    def save_history(self, session_id: str, messages: list[dict[str, Any]]) -> None:
        """保存已成功生成回复的完整对话，供下一轮加载。

        Args:
            session_id: 要保存历史的会话标识。
            messages: 本轮更新后的协议消息，含工具往返及模型思考字段。
        """
        # 保存时也深拷贝，防止调用方后续修改请求列表时连带改动已保存历史。
        self.histories[session_id] = deepcopy(messages)

    def clear(self, session_id: str) -> None:
        """删除指定会话的全部历史，其他会话不受影响。

        Args:
            session_id: /reset 命令要求重置的会话标识。
        """
        # 默认值 None 使尚未开始聊天的会话也能安全重置。
        self.histories.pop(session_id, None)
