"""请求 Agent 使用工具计算两数之和，再校验最终答案。"""
# 【第三次调整】命令参数由框架注入；模型加法请求、响应捕获和本地校验沿用原有逻辑。

import re
from collections.abc import AsyncGenerator
from decimal import Decimal, InvalidOperation, localcontext

from astrbot_mini.api.event import AstrMessageEvent, MessageEventResult, filter
from astrbot_mini.api.provider import LLMResponse, ProviderRequest
from astrbot_mini.api.star import Star, register


@register("add", "AstrBot Mini", "Verify a model's tool-assisted addition", "1.0.0")
class AdditionPlugin(Star):
    """通过 /add 接收两个可带正负号的整数或小数。"""

    @filter.command("add")
    async def add(
        self, event: AstrMessageEvent, left: str, right: str
    ) -> AsyncGenerator[MessageEventResult | ProviderRequest, None]:
        """先说明计算任务，再请求模型，最后检查模型答案。

        Args:
            event: 包含 /add 及后续两个数值参数的消息事件。
            left: 框架注入的第一个数值文本，保留原始写法和精度。
            right: 框架注入的第二个数值文本，保留原始写法和精度。

        Yields:
            依次产出进度回复、Agent 请求和校验结果。
        """
        number = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
        # 参数由框架拆分并注入；框架会忽略多余参数，所以这里仍检查总数量。
        if len(event.get_message_str().split()) != 3 or not all(
            re.fullmatch(number, value) for value in (left, right)
        ):
            yield event.plain_result(
                "用法：/add n1 n2，例如 /add 12 30 或 /add -3.5 2。"
                "请输入两个有效的整数或小数。"
            )
            return

        expression = f"{left} + {right}"
        # 使用足够的小数精度独立计算校验值，避免工具舍入影响判断。
        with localcontext() as context:
            context.prec = max(28, len(left) + len(right) + 1)
            expected = Decimal(left) + Decimal(right)

        # 1
        yield event.plain_result(f"现在让大模型使用工具计算 {expression}")
        event.set_extra("add.pending", True)
        event.set_extra("add.response", None)

        # 2
        try:
            # 响应钩子会在流水线发送模型答案之前捕获该答案。
            # 【第四次调整】计算要求作为自然语言提交。由 Provider 的 tool_calls 决定是否执行 calculate。
            yield event.request_llm(
                prompt=f"请使用 calculate 工具计算 {expression}，最终只输出结果数值。"
            )
            # 在这里已经由 hook 给 response赋值了
            response = event.get_extra("add.response")
        finally:  # 恢复
            event.set_extra("add.pending", False)
            event.set_extra("add.response", None)

        # 3
        if not isinstance(response, LLMResponse):
            yield event.plain_result("错误：模型请求失败，无法校验计算结果。")
            return

        # 支持纯数值，也接受末尾为结果的等式。
        answer = response.completion_text.rsplit("=", 1)[-1].strip()
        try:
            actual = (
                Decimal(answer)
                if re.fullmatch(rf"{number}(?:[eE][+-]?[0-9]+)?", answer)
                else None
            )
        except InvalidOperation:
            actual = None
        if actual is None or not actual.is_finite():
            yield event.plain_result(
                f"错误：模型回复未提供可校验的结果数值，正确结果应为 {expected}。"
            )
        elif actual == expected:
            yield event.plain_result("大模型计算正确")
        else:
            yield event.plain_result(
                f"大模型计算错误：模型结果为 {actual}，正确结果应为 {expected}。"
            )

    # 推荐写法：
    # 让(hook)插件的回调不是主线， 而是控制在流水线里的特定时机时，做些小操作，
    # 比如存一个什么值之类的 （把event 当做容器来用， 直接往上挂属性）
    # 让主流程写在 add 函数里， 回调操作之后还能回到 add 里边的主线任务
    @filter.on_llm_response()
    async def on_llm_response(
        self, event: AstrMessageEvent, response: LLMResponse
    ) -> None:
        """只捕获由当前命令发起的模型请求响应。

        Args:
            event: 携带当前命令等待标记的消息事件。
            response: 尚未发送或保存到历史的模型最终响应。
        """
        if event.get_extra("add.pending", False):
            event.set_extra("add.response", response)
