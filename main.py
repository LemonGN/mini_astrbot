"""Start the independent teaching version of AstrBot."""

# 学习入口：本文件选定运行模式，InitialLoader 再负责组装组件并启动消息循环。
# 上面的英文模块说明同时用作 --help 的描述，因此保留原文以保持命令行输出不变。
import argparse
import asyncio
import logging
import sys

from astrbot_mini.core.initial_loader import InitialLoader

if __name__ == "__main__":
    # 仅在直接运行脚本时启动；测试导入模块不会触发终端输入或模型请求。
    logging.basicConfig(
        level=logging.INFO, format="[%(name)s] %(message)s", stream=sys.stdout
    )
    parser = argparse.ArgumentParser(description=__doc__)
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
    args = parser.parse_args()
    # 显式指定的 --provider 优先；否则演示走离线 mock，交互聊天走真实 DeepSeek。
    # 例如 --demo --provider deepseek 仍会访问真实 API，演示本身不等于离线。
    provider_name = args.provider or ("mock" if args.demo else "deepseek")
    try:
        # start(...) 先构造协程对象，asyncio.run 才创建事件循环并执行它。
        # 后续平台、事件总线、模型请求都在这一个事件循环中协作运行。
        asyncio.run(InitialLoader().start(demo=args.demo, provider_name=provider_name))
    except KeyboardInterrupt:
        print("\n[startup] Interrupted.")
    except RuntimeError as exc:
        # 传播到入口的 RuntimeError 在此显示，并用非零退出码通知调用方。
        # 模型请求的 RuntimeError 通常已在 ProcessStage 转成回复，不会走到这里。
        print(f"[error] {exc}", file=sys.stderr)
        sys.exit(1)
