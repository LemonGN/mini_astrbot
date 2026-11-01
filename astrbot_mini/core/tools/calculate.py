"""【第二阶段新增文件】将计算实现和工具声明从 Agent、Provider 中移出。

计算能力原来就有：第一阶段 Runner 内部解析并运算，DeepSeek Provider 内部固定写 schema。
现在 calculate() 负责具体运算，CALCULATE_TOOL 是绑定该函数的 FunctionTool 实例，不是新类。
"""

import re
from decimal import Decimal, DecimalException

from ..agent.tool import FunctionTool


async def calculate(expression: str) -> str:
    """对两个带可选正负号的十进制数执行一次运算。

    Args:
        expression: 例如 12 + 30 或 -3.5 * 2 的表达式文本。

    Returns:
        表达式及计算结果，或者可供模型解释的参数、运算错误文本。
    """
    # 只接受两个数字和一个运算符，fullmatch 要求整段匹配；不用 eval，不执行任意 Python 表达式。
    number = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
    match = (
        re.fullmatch(rf"\s*({number})\s*([+*/-])\s*({number})\s*", expression)
        if isinstance(expression, str)
        else None
    )
    if not match:
        return "错误：请输入两个数字的运算，例如 12 + 5 或 -3.5 * 2。"
    left, operator, right = match.groups()
    try:
        # 从字符串构造 Decimal，避免先转 float 的二进制误差；除法仍受 Decimal 上下文精度限制。
        a, b = Decimal(left), Decimal(right)
        if operator == "+":
            value = a + b
        elif operator == "-":
            value = a - b
        elif operator == "*":
            value = a * b
        else:
            value = a / b
    except DecimalException:
        return "错误：运算失败，请检查是否除以零或数字过大。"
    return f"{expression.strip()} = {value}"


# 【第二阶段新增声明位置】下面创建的是工具定义实例，handler=calculate 引用函数而不是立即执行它。
CALCULATE_TOOL = FunctionTool(
    name="calculate",
    description=(
        "Calculate one arithmetic operation on two signed decimal numbers. "
        "Supports +, -, *, /. Example: -3.5 * 2."
    ),
    parameters={
        "type": "object",
        "properties": {
            "expression": {
                "type": "string",
                "description": "Two numbers joined by one operator.",
            }
        },
        "required": ["expression"],
        "additionalProperties": False,
    },
    handler=calculate,
)
