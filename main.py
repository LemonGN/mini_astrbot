"""Start the independent teaching version of AstrBot."""

# 中文注释阅读约定：以第一阶段提交 ea4b59f 为对照。
# 【第二阶段新增】表示新增的文件、类、成员或能力；【第二阶段调整】表示原职责的迁移或实现变化。
# 【第三次调整】标记插件机制增强及配套 WebUI 的改动。
# 【第四次调整】标记 v2.0.0 的流水线对齐、Agent 分流、执行轨迹及配套说明。
#   1. 顶层阶段从 4 个增至 9 个。新增白名单、会话状态、限流、内容安全和预处理。
#      Pipeline rules and the Agent runner are configured in data/cmd_config.json.
#   2. ProcessStage 继续协调插件和 Agent 请求。AgentRequestSubStage 启动时按配置选择
#      InternalAgentSubStage 或 ThirdPartyAgentSubStage，四个嵌套阶段由此完整对应原版。
#      Set agent_runner_type to "third-party-demo" in the JSON file for the offline demo.
#   3. 终端日志和网页时间线记录每条消息实际进入的阶段，按顺序保留重复经过的阶段。
#   4. 给核心函数补充中文伪代码，并为阶段顺序、提前停止、限流和 Agent 分支增加测试。
#   5. 入口新增 --version。未显式指定 --provider 时，演示模式使用 Mock，普通模式使用 DeepSeek。
#      流水线配置校验失败时，由入口记录错误并以非零状态退出。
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
    # 【第四次调整】从包版本读取版本号，统一 --version 的输出来源。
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

    # 【第四次调整】将 --provider 的默认值延后到这里确定，确保 --demo 默认使用 Mock。
    # 显式传入 --provider deepseek 时优先使用 DeepSeek。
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
        # 【第四次调整】配置解析和校验产生的 ValueError 也通过这里报告并退出。
        # 内置 Agent 的模型请求错误通常由 InternalAgentSubStage 转成回复。
        logger.error("[error] %s", exc)
        sys.exit(1)
