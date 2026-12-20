"""跟踪一次请求经过钩子、模型工具和结果发送的完整过程。"""
# 【第三次调整】新增示例：模型与发送钩子、生成器恢复，以及插件 LLM 工具。

from astrbot_mini.api import llm_tool
from astrbot_mini.api.event import AstrMessageEvent, filter
from astrbot_mini.api.provider import LLMResponse, ProviderRequest
from astrbot_mini.api.star import Star
from astrbot_mini.core.star.filter import GreedyStr


class LLMLab(Star):
    """只对本插件明确标记的请求执行钩子修改。"""

    # 使用@filter.xxx 实际上是给 handler 添加了 attr, 有：
    #   event_filters: list[HandlerFilter]
    #   event_type:    EventType
    #   extras_configs
    #   command_name    :str  (if isinstance(condition, CommandFilter)时候才有这个)
    @filter.on_astrbot_loaded()  # 相当于 @filter._decorate(EventType.OnAstrBotLoadedEvent)， 不过在filter.py里简化了
    async def ready(self):
        """所有管理器、插件和流水线阶段初始化完成后执行。"""
        self.logger.info("LLMLab is ready; try /study or /tool_demo.")

    @filter.command("study")  # AdapterMessageEvent
    async def study(self, event: AstrMessageEvent, question: GreedyStr):
        """产出模型请求，等模型回复发送后恢复命令的后续执行。

        Args:
            event: 保存本次请求专属状态的消息事件。
            question: 传给模型的提问正文。

        Yields:
            依次产出进度提示、模型请求和检查结果。
        """
        if not question:
            yield event.plain_result("用法：/study 你想学习的问题")
            return
        event.set_extra("llm_lab.active", True)
        try:
            yield event.plain_result("准备请求模型。")
            yield event.request_llm(prompt=question)
            response = event.get_extra("llm_lab.response")
            if response is not None:
                yield event.plain_result(
                    f"命令恢复执行，模型正文有 {len(response.completion_text)} 个字符。"
                )
        finally:
            # 即使钩子停止事件或任务被取消，也会执行此处的清理。
            event.set_extra("llm_lab.active", False)
            event.set_extra("llm_lab.response", None)

    @filter.command("tool_demo")
    async def tool_demo(self, event: AstrMessageEvent, name: str = "learner"):
        """Ask the model to greet someone using the plugin tool.

        Args:
            event: The current message event.
            name: The person to greet.

        Yields:
            A model request asking for a call to greet_user.
        """
        yield event.request_llm(prompt=f"请使用 greet_user 工具向 {name} 问好。")

    @filter.on_llm_request()
    async def before_model(self, event: AstrMessageEvent, request: ProviderRequest):
        """在请求模型之前修改当前命令生成的请求。

        Args:
            event: 带有本插件请求标记的事件。
            request: 可修改提示词、上下文和系统指令的请求对象。
        """
        if event.get_extra(
            "llm_lab.active", False
        ):  # 如果是True， 说明这个是使用 /study 提问的，那就操作prompt
            request.system_prompt += "Explain the answer for a beginner."
            self.logger.info("LLMLab request hook ran.")

    @filter.on_llm_response()
    async def after_model(self, event: AstrMessageEvent, response: LLMResponse):
        """在保存历史和发送回复之前捕获最终响应。

        Args:
            event: 与暂停中的命令生成器共享的事件。
            response: 模型工具循环结束后的最终响应。
        """
        if event.get_extra("llm_lab.active", False):
            event.set_extra("llm_lab.response", response)

    @filter.on_decorating_result()
    async def decorate(self, event: AstrMessageEvent):
        """修改本次展示内容，不改变已保存的模型历史。

        Args:
            event: 包含待发送结果、可供读取和修改的事件。
        """
        if event.get_extra("llm_lab.active", False) and event.get_result() is not None:
            result = event.get_result()
            event.set_result(
                event.plain_result("[学习示例] " + result.get_plain_text())
            )

    @filter.after_message_sent()
    async def delivered(self, event: AstrMessageEvent):
        """观察当前回复成功发送的时机，不在此准备新的回复。

        Args:
            event: 当前回复已经通过适配器发送成功的事件。
        """
        if event.get_extra("llm_lab.active", False):
            self.logger.info("LLMLab reply delivered to %s.", event.unified_msg_origin)

    @llm_tool(name="greet_user")
    async def greet_user(self, event: AstrMessageEvent, name: str) -> str:
        """生成问候文本，并标明发起工具请求的会话。

        Args:
            event: 由框架注入的当前事件，不作为模型可填写的参数。
            name: 要问候的名字。

        Returns:
            作为工具消息返回给模型的问候文本。
        """
        return f"Hello, {name}! Session: {event.unified_msg_origin}"
