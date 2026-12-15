"""提供独立 Agent 的确定性教学替身，可离线观察委托和返回。"""

from ...provider.entities import LLMResponse


class ThirdPartyDemoRunner:
    """模拟由 Mini 之外的 Agent 决定回复的执行边界。"""

    async def run(self, prompt: str) -> LLMResponse:
        """用固定规则响应传入的本轮文本。

        Args:
            prompt: 插件请求钩子处理后的提示词。

        Returns:
            包含提示词的演示回复，与其他 Agent 共用 LLMResponse 格式。
        """
        return LLMResponse(completion_text=f"第三方 Agent 演示：{prompt}")
