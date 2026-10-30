"""流水线第二站：根据事件选择插件命令或 Agent，并准备待发送结果。

本阶段不直接发送回复。每次把回复写入 event.result 后执行 yield，调度器便暂时
转入“装饰 -> 发送”；下游完成后再恢复这里，从而支持一个插件连续产出多条回复。
"""

from collections.abc import AsyncGenerator
from contextlib import aclosing

from ...message.message_event_result import MessageEventResult
from ...platform.astr_message_event import AstrMessageEvent
from ..stage import Stage


class ProcessStage(Stage):
    """执行命令，或使用当前会话的历史消息运行 Agent。"""

    async def process(self, event: AstrMessageEvent) -> AsyncGenerator[None, None]:
        """准备一条或多条回复，并在 Agent 正常返回后更新会话历史。

        Args:
            event: 已通过唤醒检查的事件，可能带有选中的命令处理器。

        Yields:
            不携带数据的控制信号，通知调度器使用 event.result 执行装饰和发送。

        Raises:
            TypeError: 插件异步生成器产出的对象不是 MessageEventResult。
        """
        text = event.message_obj.message_str
        if event.activated_handler is not None:
            print(f"[plugin] Executing {text.split()[0]}; skipping the agent.")
            # 处理器已绑定到具体插件实例；调用后可能得到协程，也可能得到异步生成器。
            output = event.activated_handler(event)
            if isinstance(output, AsyncGenerator):
                # 外层调度器关闭本阶段时，这层 aclosing 也会关闭插件生成器，
                # 使插件在 finally 中安排的清理逻辑得到执行。
                async with aclosing(output):
                    async for result in output:
                        if not isinstance(result, MessageEventResult):
                            raise TypeError(
                                "Plugins must yield MessageEventResult values."
                            )
                        event.set_result(result)
                        # 暂停本阶段，让调度器先装饰、发送这一次产出的回复。
                        yield
                        # 下游正常返回后清空待发送结果，下一次产出单独处理，
                        # 避免沿用上一条已装饰的结果。
                        event.result = None
            else:
                # /help、/sid 等协程命令自行调用 set_result()；等待它完成，
                # 再统一让下游处理结果，即使命令未准备结果也可以安全经过后续阶段。
                await output
                yield
            return
        if text.startswith("/"):
            # 命令格式正确但未匹配到插件时，就地提示并返回，不写入模型聊天历史。
            event.set_result(MessageEventResult("未知命令，输入 /help 查看帮助。"))
            yield
            return

        # 使用包含平台和会话标识的键隔离历史，避免不同来源的对话混在一起。
        session_id = event.unified_msg_origin
        # get_history() 返回深拷贝；Agent 在这个工作副本上追加协议消息，
        # 本次请求失败时可以舍弃副本，不会留下半次工具调用等不完整记录。
        messages = self.ctx.conversation_manager.get_history(session_id)
        print(f"[conversation] Loaded {len(messages)} history messages.")
        messages.append({"role": "user", "content": text})
        try:
            # run() 会把 assistant、tool_calls、tool 和最终回答追加到 messages，
            # 返回值 answer 则只有最终展示给用户的文本。
            answer = await self.ctx.agent_runner.run(
                messages, max_steps=self.ctx.config.max_agent_steps
            )
        except RuntimeError as exc:
            print("[provider] Request failed; keeping the saved history unchanged.")
            # 将错误说明作为本次回复送往下游，但不提交这次修改过的会话副本。
            event.set_result(MessageEventResult(str(exc)))
            yield
            return
        # 保存发生在回复装饰之前，因此模型历史不会包含终端展示用的机器人前缀。
        self.ctx.conversation_manager.save_history(session_id, messages)
        print("[conversation] Saved complete assistant and tool message history.")
        event.set_result(MessageEventResult(answer))
        yield
