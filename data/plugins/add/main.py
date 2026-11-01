"""Ask the Agent to add two numbers with a tool, then verify its answer."""

import re
from collections.abc import AsyncGenerator
from decimal import Decimal, InvalidOperation, localcontext

from astrbot_mini.api.event import AstrMessageEvent, MessageEventResult, filter
from astrbot_mini.api.provider import LLMResponse, ProviderRequest
from astrbot_mini.api.star import Star, register


@register("add", "AstrBot Mini", "Verify a model's tool-assisted addition", "1.0.0")
class AdditionPlugin(Star):
    """Provide /add with two signed integer or decimal arguments."""

    @filter.command("add")
    async def add(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult | ProviderRequest, None]:
        """Announce an addition, request the model, and check its final answer.

        Args:
            event: Message containing /add followed by two numbers.

        Yields:
            Progress and validation replies, with an Agent request in between.
        """
        parts = event.message_str.split()
        number = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
        if len(parts) != 3 or not all(
            re.fullmatch(number, value) for value in parts[1:]
        ):
            yield event.plain_result(
                "用法：/add n1 n2，例如 /add 12 30 或 /add -3.5 2。"
                "请输入两个有效的整数或小数。"
            )
            return

        left, right = parts[1:]
        expression = f"{left} + {right}"
        # Use enough precision to check the sum independently of tool rounding.
        with localcontext() as context:
            context.prec = max(28, len(left) + len(right) + 1)
            expected = Decimal(left) + Decimal(right)

        # 1
        yield event.plain_result(f"现在让大模型使用工具计算 {expression}")
        event.set_extra("add.pending", True)
        event.set_extra("add.response", None)

        # 2
        try:
            # The response hook captures the answer before the pipeline sends it.
            yield event.request_llm(
                prompt=f"calc {expression}\n"
                "请使用 calculate 工具计算上面的加法，最终只输出结果数值，不要解释。"
            )
            # 在这里已经由 hook 给 response赋值了
            response = event.get_extra("add.response")
        finally:    # 恢复
            event.set_extra("add.pending", False)
            event.set_extra("add.response", None)   

        # 3
        if not isinstance(response, LLMResponse): 
            yield event.plain_result("错误：模型请求失败，无法校验计算结果。")
            return

        # Accept a bare number or the final value of an equation (also used by Mock).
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
        """Capture only the response requested by this command.

        Args:
            event: Message event carrying the command's pending marker.
            response: Final model response before delivery and history saving.
        """
        if event.get_extra("add.pending", False):
            event.set_extra("add.response", response)
