"""终端适配器：把键盘或演示文本转成消息事件，再等待每条事件处理结束。

本文件是消息主线的起点：输入 → AstrBotMessage → TerminalMessageEvent
→ commit_event 入队 → 等待 EventBus 设置 completed → 读取下一条输入。
"""

# 【第一阶段已有】每次入队后等待 event.completed，让终端交互保持顺序。
# 【第二阶段调整】总线已有并发能力，但此适配器仍一次提交一条；跨会话并发可通过测试观察。
import logging
import signal

from ...astrbot_message import AstrBotMessage
from ...platform import Platform
from .terminal_event import TerminalMessageEvent

logger = logging.getLogger(__name__)


class TerminalAdapter(Platform):
    """负责接收输入，不参与决定由哪个插件或模型处理消息。"""

    async def run(self, demo: bool = False) -> None:
        """逐条读取输入并等待处理完成，使教学日志与回复顺序清晰可读。

        Args:
            demo: 为 True 时使用固定样例；它只决定输入来源，不决定 Provider。

        Raises:
            RuntimeError: 事件总线记录了消息处理错误时，将错误传回应用入口。
        """
        logger.info("[terminal] Ready. Try /help, /sid, calc 12 + 30, or /quit.")
        # 样例覆盖命令、聊天历史、工具往返、工具错误、重置、未知命令及空消息。
        # iter/next 逐次取一条；即使样例用尽，也会以 /quit 正常结束。
        samples = iter(
            [
                "/help",
                "/sid",
                "/helloworld",
                "你好，我叫小明",
                "我刚才说了什么？",
                "calc 12 + 30",
                # 【第二阶段新增样例】演示插件请求模型，然后再进入工具循环。
                "/ask calc 6 * 7",
                "calc 10 / 0",
                "/reset",
                "这是新对话吗？",
                "/missing",
                "   ",
                "/quit",
            ]
        )
        while True:
            if demo:
                text = next(samples, "/quit")
                print(f"\nyou> {text}")
            else:
                # input 是同步阻塞调用，仅适合此处“上一条处理完才读下一条”的
                # 教学场景；等待输入时总线也在等新事件，没有待发送的上一条回复。
                # 真正接入网络平台时应使用异步 I/O，以免阻塞其他后台任务。
                # 暂时让 Ctrl+C 直接中断 input，随后恢复原来的 SIGINT 处理器。
                previous_handler = signal.signal(
                    signal.SIGINT, signal.default_int_handler
                )
                try:
                    # 此处仍是每条处理完成才继续读取的单终端教学模式；同步 input 不适合真实多平台输入。
                    text = input("\nyou> ")  # noqa: ASYNC250
                except EOFError:
                    # 终端输入流关闭也视为正常结束，平台管理器会负责发送 None。
                    return
                finally:
                    signal.signal(signal.SIGINT, previous_handler)
            if text.strip() == "/quit":
                # /quit 由输入层消费，不会进入命令插件或调用模型。
                return
            # 本示例只模拟一个用户和一个会话。先构造平台无关的消息数据，
            # 再包装成知道如何向终端发送结果的事件子类。
            message = AstrBotMessage(text, sender_id="learner", session_id="local")
            event = TerminalMessageEvent(message)
            logger.info("[platform] Normalized input; committing event.")
            self.commit_event(event)
            # 入队不代表处理完成；等待通知时让出执行权，总线才可消费队列。
            # 一条事件可能没有回复，也可能由插件 yield 多条回复，最终都只在
            # 整条流水线结束后设置 completed，再继续读取下一条输入。
            await event.completed.wait()    
            #  asyncio.Event 是一个信号，由总线来置位
            if event.error:
                raise RuntimeError(event.error)
