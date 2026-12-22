"""Start the independent teaching version of AstrBot."""

# 中文注释阅读约定：以第一阶段提交 ea4b59f 为对照。
# 【第二阶段新增】表示新增的文件、类、成员或能力；【第二阶段调整】表示原职责的迁移或实现变化。
# 【第三次调整】标记插件机制增强及配套 WebUI 的改动。
# 【第四次调整】补齐流水线，加入平台消息段和本地 Agent 的分层任务。
#   1. 顶层阶段从 4 个增至 9 个。新增白名单、会话状态、限流、内容安全和预处理。
#      白名单、禁用会话、禁用词和限流参数通过 data/cmd_config.json 配置。
#   2. ProcessStage 先执行插件。显式请求交给 AgentRequestSubStage。已唤醒且未发送、
#      未停止、插件也未禁用默认回复时，普通消息再进入同一个内置 Agent 入口。
#   3. 平台消息用 BaseMessageComponent 及其子类表示文本、提及、图片、引用等消息段。
#      AstrBotMessage 保留入站消息段的顺序。插件可用 get_messages() 读取消息段，
#      用 chain_result() 构造基于 MessageChain 的回复。网页可以直接显示图片。
#   4. Agent 和 Provider 之间用 Message 表示对话历史、工具调用和工具结果。
#      工具调用由模型返回的 tool_calls 驱动。
#   5. T1 是 EventBus 创建的消息任务，负责流水线和发送。AgentSession.run_turn()
#      创建回合任务 T2，立即把 AgentTurn 交给 T1。T2 在会话锁中准备请求、执行和保存历史。
#      每轮 step() 由 AgentEventStream 启动 T3 执行模型请求及工具处理。
#      T2 把单步事件写入回合日志，T1 通过 present_turn 读取可见回复。T3 等待 T2
#      接收事件，无需等待 T1 发完消息。提前退出时，各层负责取消并回收自己的子任务。
#   6. 普通消息先经过空提及监听器。没有产出的插件生成器会补一次空 yield，
#      ProcessStage 耗尽后调度器也会再顺序检查下游。因此普通消息「你好」得到一条回复时，
#      装饰和发送阶段各进入三次，只有第二次实际发送。日志和网页保留重复阶段。
#   7. 入口新增 --version。网页和终端聊天都使用 DeepSeek。

# 学习入口：本文件选定运行模式，InitialLoader 再负责组装组件并启动消息循环。
# 上面的英文模块说明同时用作 --help 的描述，因此保留原文以保持命令行输出不变。
import argparse
import asyncio
import logging
import sys

from astrbot_mini import __version__
from astrbot_mini.core.initial_loader import InitialLoader

logger = logging.getLogger(__name__)

if __name__ == "__main__":
    # 仅在直接运行脚本时启动；测试导入模块不会触发终端输入或模型请求。
    logging.basicConfig(
        level=logging.DEBUG,
        format="[%(levelname)s] [%(name)s] %(message)s",
        stream=sys.stdout,
    )
    parser = argparse.ArgumentParser(description=__doc__)
    # 【第四次调整】从包版本读取版本号，统一 --version 的输出来源。
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--provider",
        choices=("deepseek",),
        default="deepseek",
        help="Model provider (default: DeepSeek)",
    )
    parser.add_argument(
        "--platform",
        choices=("terminal", "web"),
        default="web",
        help="Read terminal input or serve the browser session simulator",
    )
    parser.add_argument(
        "--port", type=int, default=6190, help="Local web adapter port (default: 6190)"
    )
    args = parser.parse_args()

    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    try:
        # start(...) 先构造协程对象，asyncio.run 才创建事件循环并执行它。
        # 后续平台、事件总线、模型请求都在这一个事件循环中协作运行。
        asyncio.run(
            InitialLoader().start(
                provider_name=args.provider,
                platform_name=args.platform,
                web_port=args.port,
            )
        )
    except KeyboardInterrupt:
        logger.info("[startup] Interrupted.")
    except (RuntimeError, ValueError) as exc:
        # 【第四次调整】配置解析和校验产生的 ValueError 也通过这里报告并退出。
        # 内置 Agent 的模型请求错误通常由 InternalAgentSubStage 转成回复。
        logger.error("[error] %s", exc)
        sys.exit(1)
