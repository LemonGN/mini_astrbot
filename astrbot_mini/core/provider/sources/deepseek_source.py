"""DeepSeek 适配器：把统一的消息和工具定义转换为 SDK 请求，再归一化响应。

【第二阶段调整】移除固定的 calculate schema，改为序列化调用方传入的 FunctionTool。
真实请求、错误归一化、多工具响应和思考字段续传在第一阶段就存在；这里不执行本地工具。
"""

import json
import logging
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    RateLimitError,
)

from ...agent.message import Message
from ...agent.tool import FunctionTool
from ...config import AstrBotConfig
from ..entities import LLMResponse, ToolCall
from ..provider import Provider

logger = logging.getLogger(__name__)


class DeepSeekProvider(Provider):
    """转换模型请求和响应格式，不执行本地工具。"""

    def __init__(self, config: AstrBotConfig) -> None:
        """按配置创建可复用的 SDK 客户端，尚不请求模型。

        Args:
            config: API 密钥、模型名、基础地址和系统提示等配置。
        """
        self.config = config
        # 关闭 SDK 自动重试，让每个 Agent 步骤对应一次 SDK 请求。
        # 构造客户端不会请求模型；连接参数保存在实例中，多轮对话复用这个客户端，退出时统一关闭。
        self.client = AsyncOpenAI(
            api_key=config.deepseek_api_key,
            base_url=config.deepseek_base_url,
            timeout=120.0,
            max_retries=0,
        )

    async def text_chat(
        self, messages: list[Message] | list[dict[str, Any]], tools: list[FunctionTool]
    ) -> LLMResponse:
        """发起一次请求，并保留文本、所有工具请求和续传字段。

        Args:
            messages: 完整协议历史，包含工具往返与续传字段；系统消息只临时添加到请求。
            tools: 【第二阶段调整】任意可用工具定义，只有描述部分进入 API 请求。

        Returns:
            不依赖 SDK 数据类型的 LLMResponse。

        Raises:
            RuntimeError: 网络或 API 请求失败，或响应缺失、截断、为空、工具格式无效。
        """
        # 【第四次调整】在调用 SDK 前把 Message 转回协议字典，已有字典照原格式传入。
        history = [
            item.to_dict() if isinstance(item, Message) else item for item in messages
        ]
        image_urls = [
            url
            for item in history
            if isinstance(item.get("content"), list)
            for part in item["content"]
            if isinstance(part, dict)
            and part.get("type") == "image_url"
            and isinstance(image := part.get("image_url"), dict)
            and isinstance(url := image.get("url"), str)
        ]
        if image_urls and self.config.deepseek_model not in (
            "deepseek-flash",
            "deepseek-v4-flash-vision-exp",
        ):
            raise RuntimeError("图片聊天需要将 DEEPSEEK_MODEL 设置为 deepseek-flash。")
        # 给 48 MiB 请求体上限预留正文、工具定义和 JSON 编码空间。
        if (
            sum(len(url) for url in image_urls if url.startswith("data:"))
            > 45 * 1024**2
        ):
            raise RuntimeError("会话中的图片太多，请发送 /reset 清空历史后继续。")
        # 在本次 SDK 请求最前面加入 Provider 的系统指令，会话消息仍保存在 history 中。
        request: dict[str, Any] = {
            "model": self.config.deepseek_model,
            "messages": [
                {
                    "role": "system",
                    "content": self.config.system_prompt,
                },  # ！！！！ 注意：  发消息时，是 prompt + Message ！！！！
                *history,
            ],
            "stream": False,
            # 沿用第一阶段的非流式思考模式设置；它不是本次注释工作新增的运行配置。
            "reasoning_effort": "high",
            "extra_body": {"thinking": {"type": "enabled"}},
        }
        if tools:
            # 【第二阶段调整】序列化任意传入工具的 schema；handler 留在宿主进程，不能当 JSON 发给模型。
            request["tools"] = [tool.to_openai_tool() for tool in tools]
        logger.info(
            "[provider] DeepSeek request: model=%s, messages=%s, tools=%s",
            self.config.deepseek_model,
            len(messages),
            [tool.name for tool in tools],
        )
        try:
            # 真正的网络请求发生在这里。await 网络 I/O 时其他会话任务可推进，模型返回后才继续解析。
            response = await self.client.chat.completions.create(**request)
        # 把 SDK 异常归一化成上层可处理的 RuntimeError；错误文本不回显密钥或远端响应正文。
        except AuthenticationError:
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

        # 无可用结果或输出截断时拒绝保存半成品；AgentRequestSubStage 会保持旧历史不变。
        if not response.choices:
            raise RuntimeError("DeepSeek returned no response choices.")
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise RuntimeError("DeepSeek reached its output limit before completing.")
        message = choice.message
        tool_calls = []
        # 保留模型返回的全部调用；只取第一个会漏掉后续 tool_call_id，破坏完整往返。
        for call in message.tool_calls or []:
            try:
                # SDK 工具参数是 JSON 字符串；转换成 dict 后，Runner 才能用 **arguments 调用本地函数。
                arguments = json.loads(call.function.arguments)
            except (TypeError, ValueError):
                raise RuntimeError(
                    "DeepSeek returned invalid JSON tool arguments."
                ) from None
            # 能解析 JSON 还不够：数组等并非关键字参数字典，空调用 ID 也无法关联工具结果。
            if not isinstance(arguments, dict) or not call.id:
                raise RuntimeError("DeepSeek returned an invalid tool call.")
            tool_calls.append(ToolCall(call.function.name, arguments, id=call.id))
        text = message.content or ""
        # 工具请求允许正文为空；最终回答没有可展示内容则视为协议错误。
        if not tool_calls and not text.strip():
            raise RuntimeError("DeepSeek returned an empty final response.")
        return LLMResponse(
            completion_text=text,
            tool_calls=tool_calls,
            # 续传字段保留在协议历史中，不用于终端展示；缺失值统一为显式空字符串。
            reasoning_content=getattr(message, "reasoning_content", None) or "",
        )

    async def close(self) -> None:
        """在事件循环退出前关闭底层 HTTP 连接。"""
        # 必须在事件循环关闭前等待 HTTP 连接清理；资源持有者 ProviderManager 负责调用 close。
        await self.client.close()
