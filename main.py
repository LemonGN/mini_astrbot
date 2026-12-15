"""Start the independent teaching version of AstrBot."""

# 中文注释阅读约定：以第一阶段提交 ea4b59f 为对照。
# 【第二阶段新增】表示新增的文件、类、成员或能力；【第二阶段调整】表示原职责的迁移或实现变化。
# 【第三次调整】本轮插件增强与 WebUI 同步使用此标记；旧阶段标记保留，本入口运行逻辑未改动。
# 未标记为新增的队列、洋葱式 yield、会话深拷贝和工具循环，在第一阶段就已经存在。
# 建议先沿 main → InitialLoader → AstrBotCoreLifecycle 阅读，再追踪一条 /sid 或 /ask 消息。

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
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run a scripted conversation (offline by default)",
    )
    parser.add_argument(
        "--provider",
        choices=("deepseek", "mock"),
        help="Use DeepSeek or the offline mock",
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

    if args.demo and args.platform == "web":
        parser.error("--demo is only available with --platform terminal")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    # 显式指定的 --provider 优先；否则演示走离线 mock，交互聊天走真实 DeepSeek。
    # 例如 --demo --provider deepseek 仍会访问真实 API，演示本身不等于离线。
    provider_name = args.provider or ("mock" if args.demo else "deepseek")
    try:
        # start(...) 先构造协程对象，asyncio.run 才创建事件循环并执行它。
        # 后续平台、事件总线、模型请求都在这一个事件循环中协作运行。
        asyncio.run(
            InitialLoader().start(
                demo=args.demo,
                provider_name=provider_name,
                platform_name=args.platform,
                web_port=args.port,
            )
        )
    except KeyboardInterrupt:
        logger.info("[startup] Interrupted.")
    except (RuntimeError, ValueError) as exc:
        # 传播到入口的 RuntimeError 在此显示，并用非零退出码通知调用方。
        # 模型请求的 RuntimeError 通常已在 AgentRequestSubStage 转成回复，不会走到这里。
        logger.error("[error] %s", exc)
        sys.exit(1)
