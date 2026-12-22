"""【第四次调整】用 Message 表示 Agent 与 Provider 之间的对话协议消息。

一轮请求在内存中操作 Message 对象。调用模型 API 和保存会话历史时转回字典，
以兼容插件上下文以及之前保存的历史格式。
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Message:
    """表示模型对话中的一条消息。

    Attributes:
        role: 消息角色，例如 system、user、assistant 或 tool。
        content: 文本或结构化内容列表。只有工具调用、没有正文时可为 None。
        tool_calls: 助手发起的工具调用列表，使用模型 API 的格式。
        tool_call_id: 工具结果对应的调用 ID，用于关联原来的工具调用。
        reasoning_content: 模型服务返回的推理内容，供后续请求使用。
        extra_fields: 插件或模型服务提供的其他 API 字段。
    """

    role: str
    content: str | list[dict[str, Any]] | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    reasoning_content: str | None = None
    extra_fields: dict[str, Any] = field(default_factory=dict)

    @classmethod    # 相当于构造方法
    def from_dict(cls, data: dict[str, Any]) -> "Message":
        """从插件传入的上下文或会话历史中构造一条消息。
 
        Args:
            data: 符合模型 API 格式的消息字典。

        Returns:
            保留额外 API 字段的消息对象。

        Raises:
            KeyError: 消息字典缺少 role 字段。
        """
        # 先复制最外层字典。取出已有成员后，剩余键交给 extra_fields 保存。
        fields = data.copy()
        return cls(
            role=fields.pop("role"),
            content=fields.pop("content", None),
            tool_calls=fields.pop("tool_calls", None),
            tool_call_id=fields.pop("tool_call_id", None),
            reasoning_content=fields.pop("reasoning_content", None),
            extra_fields=fields,
        )

    def to_dict(self) -> dict[str, Any]:
        """将消息转成模型 API 或会话历史使用的字典。

        Returns:
            符合 API 格式的消息字典。未设置的工具调用、调用 ID 和推理字段会省略。
        """
        data = {**self.extra_fields, "role": self.role, "content": self.content}
        if self.tool_calls is not None:
            data["tool_calls"] = self.tool_calls
        if self.tool_call_id is not None:
            data["tool_call_id"] = self.tool_call_id
        if self.reasoning_content is not None:
            data["reasoning_content"] = self.reasoning_content
        return data
