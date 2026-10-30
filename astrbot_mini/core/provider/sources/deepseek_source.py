"""通过 OpenAI 兼容的异步 SDK 调用 DeepSeek，并转换请求与响应协议。

这个模块负责网络访问、工具参数描述和响应校验；工具真正的执行由 Agent 负责。
传给 Agent 的是统一的 LLMResponse，而不是 SDK 专属对象。
"""

import json
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    RateLimitError,
)

from ...config import AstrBotConfig
from ..entities import LLMResponse, ToolCall
from ..provider import Provider


class DeepSeekProvider(Provider):
    """把 Mini 的消息与工具描述转换成 API 请求，再还原为统一响应。"""

    def __init__(self, config: AstrBotConfig) -> None:
        """创建异步网络客户端，密钥来自配置，不在源码中硬编码。

        Args:
            config: 从环境变量等来源读取的密钥、模型、API 地址及系统提示词。
        """
        self.config = config
        # 创建客户端不代表已经请求模型；实际请求发生在 text_chat() 的 await 处。
        # 关闭 SDK 自动重试，让一次 Agent 步骤对应一次这里发起的模型请求。
        self.client = AsyncOpenAI(
            api_key=config.deepseek_api_key,
            base_url=config.deepseek_base_url,
            timeout=120.0,
            max_retries=0,
        )

    async def text_chat(
        self, messages: list[dict[str, Any]], tools: list[str]
    ) -> LLMResponse:
        """异步请求下一轮响应，保留工具循环需要的协议字段。

        Args:
            messages: 完整对话历史，包括 assistant 的思考字段、工具请求和 tool 结果。
                这里构造新的请求列表，不会把 system 消息写回传入的历史列表。
            tools: Agent 当前能执行的工具名称，本示例只描述 calculate。

        Returns:
            统一响应，保存文本、每一项工具调用，以及后续请求需要的思考字段。

        Raises:
            RuntimeError: API 请求失败，或响应为空、被截断、工具参数不符合协议。
        """
        # system 说明模型的整体行为；后面按原顺序展开历史，保留工具请求与结果的对应。
        request: dict[str, Any] = {
            "model": self.config.deepseek_model,
            "messages": [
                {"role": "system", "content": self.config.system_prompt},
                *messages,
            ],
            "stream": False,
            # 启用思考模式，但只等待完整响应；本示例没有逐个文本片段的流式输出。
            "reasoning_effort": "high",
            "extra_body": {"thinking": {"type": "enabled"}},
        }
        if "calculate" in tools:
            # 工具描述告诉模型“可以请求什么函数、参数长什么样”，并不会执行函数。
            # expression 的语法还会在 Agent 内再次检查，不能直接信任模型生成的参数。
            request["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": "calculate",
                        "description": (
                            "Calculate one arithmetic operation on two signed decimal "
                            "numbers. Supports +, -, *, /. Example: -3.5 * 2."
                        ),
                        "parameters": {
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
                    },
                }
            ]
        print(
            f"[provider] DeepSeek request: model={self.config.deepseek_model}, "
            f"messages={len(messages)}, tools={tools}"
        )
        try:
            # await 将网络等待交还事件循环；模型返回工具调用时也会从这里得到响应。
            response = await self.client.chat.completions.create(**request)
        except AuthenticationError:
            # 将 SDK 异常转换为应用层提示；不把原始 API 响应直接展示给终端用户。
            raise RuntimeError(
                "DeepSeek authentication failed. Check DEEPSEEK_API_KEY."
            ) from None
        except RateLimitError:
            raise RuntimeError(
                "DeepSeek rate limit reached. Check your quota or try again later."
            ) from None
        except APITimeoutError:
            raise RuntimeError(
                "DeepSeek request timed out. Please try again."
            ) from None
        except APIConnectionError:
            raise RuntimeError(
                "Could not connect to DeepSeek. Check your network connection."
            ) from None
        except APIStatusError as exc:
            raise RuntimeError(
                f"DeepSeek API returned HTTP {exc.status_code}. "
                "Check the model, account balance, and request settings."
            ) from None

        # 先排除没有候选项或输出被截断的情况，避免把不完整结果当成有效回复存入历史。
        if not response.choices:
            raise RuntimeError("DeepSeek returned no response choices.")
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise RuntimeError("DeepSeek reached its output limit before completing.")
        message = choice.message
        tool_calls = []
        # 一次响应可能请求多个工具，必须全部保留；Agent 会逐个执行并提交各自结果。
        for call in message.tool_calls or []:
            try:
                # API 的 arguments 是 JSON 字符串，内部统一转换成字典供 Agent 读取。
                arguments = json.loads(call.function.arguments)
            except (TypeError, ValueError):
                raise RuntimeError(
                    "DeepSeek returned invalid JSON tool arguments."
                ) from None
            # 即使 JSON 能解析，数组、数字等也不是有效参数对象；调用标识也不可缺失。
            if not isinstance(arguments, dict) or not call.id:
                raise RuntimeError("DeepSeek returned an invalid tool call.")
            tool_calls.append(ToolCall(call.function.name, arguments, id=call.id))
        text = message.content or ""
        # 工具请求可以没有文本；只有既无工具又无有效文本才属于不可用的空响应。
        if not tool_calls and not text.strip():
            raise RuntimeError("DeepSeek returned an empty final response.(真能发生吗？)")
        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            # 思考字段是协议续传数据：Agent 写入 assistant 历史，后续工具请求继续携带。
            # getattr 兼容 SDK 对额外字段的表示；本 Provider 缺失此字段时统一返回空字符串。
            reasoning_content=getattr(message, "reasoning_content", None) or "",
        )

    async def close(self) -> None:
        """在应用事件循环退出前关闭底层 HTTP 连接，完成网络资源清理。"""
        await self.client.close()
