"""将 Flask 的 HTTP 请求交给应用长期运行的 asyncio 事件循环。"""

import asyncio
import inspect
import logging
import re
from concurrent.futures import TimeoutError as FutureTimeoutError
from pathlib import Path
from threading import Lock, Thread
from typing import TYPE_CHECKING, Any, get_type_hints

from flask import Flask, Response, jsonify, render_template, request
from werkzeug.serving import make_server

from ...astr_message_event import AstrMessageEvent
from ...astrbot_message import AstrBotMessage
from ...platform import Platform
from .web_event import WebMessageEvent

if TYPE_CHECKING:
    from ....config import AstrBotConfig
    from ....star.star_manager import PluginManager

logger = logging.getLogger(__name__)


class WebAdapter(Platform):
    """通过 Flask 提供学习页面，由 EventBus 统一处理全部消息。

    HTTP 处理函数运行在 Werkzeug 线程中，不得直接修改
    asyncio 队列，也不能为消息处理另起一个事件循环。
    """

    def __init__(
        self,
        event_queue: asyncio.Queue[AstrMessageEvent | None],
        port: int = 6190,
        plugin_manager: "PluginManager | None" = None,
        config: "AstrBotConfig | None" = None,
    ) -> None:
        """创建路由、缓存和学习目录，此时不启动 HTTP 或流水线任务。

        Args:
            event_queue: 由应用 EventBus 消费的共享消息队列。
            port: 本地端口；测试中设为零可让操作系统分配端口。
            plugin_manager: 提供当前已加载的插件、命令、钩子和工具声明。
            config: 用于显示当前模型和浏览器模拟身份的运行配置。
        """
        super().__init__(event_queue)
        self.port = port
        self.ready = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._closing = False
        self._request_ids: set[str] = set()
        self._updates: dict[str, list[dict[str, Any]]] = {}
        self._update_lock = Lock()
        self._completion_tasks: set[asyncio.Task[None]] = set()
        # 【第三次调整】浏览器身份统一为成员字段，增加不含配置值和密钥的学习目录快照。
        self.sender_id = "browser-learner"
        self.catalog = {
            "provider": config.provider_name if config else "unknown",
            "sender_id": self.sender_id,
            "is_admin": bool(config and self.sender_id in config.admins_id),
            "plugins": [],
        }
        # 【第三次调整】提取真实注册的命令参数、别名、过滤器、优先级、监听器、钩子和工具。
        if plugin_manager is not None:
            # 在启动阶段生成只读快照，Flask 线程不直接遍历运行中的注册表。
            # 不向页面传递插件配置值，避免把配置中的密钥等内容暴露到浏览器。
            from ....star.filter import CommandFilter
            from ....star.star_handler import EventType

            for plugin in plugin_manager.plugins:
                metadata = plugin.plugin_metadata
                item = {
                    "name": metadata.get("name", type(plugin).__name__),
                    "desc": metadata.get("desc", ""),
                    "version": metadata.get("version", ""),
                    "configurable": getattr(plugin, "config", None) is not None,
                    "commands": [],
                    "listeners": [],
                    "hooks": [],
                    "tools": [],
                }
                for handler in plugin_manager.star_handlers:
                    if getattr(handler.handler, "__self__", None) is not plugin:
                        continue
                    if handler.event_type is not EventType.AdapterMessageEvent:
                        item["hooks"].append(handler.event_type.name)
                        continue
                    declaration = {
                        "handler": handler.handler_name,
                        "filters": [
                            type(condition).__name__
                            for condition in handler.event_filters
                        ],
                        "priority": handler.extras_configs.get("priority", 0),
                    }
                    commands = [
                        condition
                        for condition in handler.event_filters
                        if isinstance(condition, CommandFilter)
                    ]
                    if not commands:
                        item["listeners"].append(declaration)
                        continue
                    parameters = []
                    hints = get_type_hints(handler.handler)
                    for parameter in list(
                        inspect.signature(handler.handler).parameters.values()
                    )[1:]:
                        annotation = hints.get(parameter.name, str)
                        label = f"{parameter.name}: {getattr(annotation, '__name__', str(annotation))}"
                        parameters.append(
                            f"<{label}>"
                            if parameter.default is inspect.Parameter.empty
                            else f"[{label} = {parameter.default}]"
                        )
                    for condition in commands:
                        names = [
                            "/" + name
                            for name in condition.get_complete_command_names()
                        ]
                        item["commands"].append(
                            {
                                **declaration,
                                "names": names,
                                "usage": " ".join([names[0], *parameters]),
                            }
                        )
                item["tools"] = [
                    {"name": tool.name, "description": tool.description}
                    for tool in plugin_manager.llm_tools
                    if getattr(tool.handler, "__self__", None) is plugin
                ]
                self.catalog["plugins"].append(item)
        static_path = Path(__file__).resolve().parent / "static"
        # 【第三次调整】在原有静态资源服务之外启用模板目录，主页可嵌入注册信息。
        self.app = Flask(
            __name__, static_folder=str(static_path), template_folder=str(static_path)
        )
        self.app.config["MAX_CONTENT_LENGTH"] = 32768
        self.app.add_url_rule("/", view_func=self.index)
        self.app.add_url_rule("/api/messages", view_func=self.receive, methods=["POST"])
        self.app.add_url_rule("/api/updates", view_func=self.updates)

    def index(self) -> Response:
        """渲染包含当前插件注册快照的学习页面。

        Returns:
            包含只读学习目录、禁用页面缓存的 HTML 响应。
        """
        # 【第三次调整】主页安全嵌入 JSON 快照并禁用页面缓存，现有消息 API 协议不变。
        response = self.app.make_response(
            render_template("index.html", catalog=self.catalog)
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    def receive(self) -> tuple[Response, int]:
        """校验 HTTP 消息，再提交给应用已有的事件循环。

        Returns:
            入队确认，或带 HTTP 状态码的输入校验和服务错误。
        """
        origin = request.headers.get("Origin")
        if origin and origin != request.host_url.rstrip("/"):
            return jsonify(error="Cross-origin requests are not allowed."), 403
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Messages must be JSON objects."), 400
        for key, limit in (("client_id", 80), ("request_id", 80), ("session_id", 64)):
            value = payload.get(key)
            if not isinstance(value, str) or not re.fullmatch(
                rf"[\w-]{{1,{limit}}}", value
            ):
                return jsonify(
                    error=f"{key} must be 1-{limit} letters, digits, _ or -."
                ), 400
        text = payload.get("text")
        if not isinstance(text, str) or len(text) > 4000:
            return jsonify(
                error="text must be a string of at most 4000 characters."
            ), 400
        if self._loop is None or self._closing:
            return jsonify(error="The web adapter is stopping."), 503
        # Flask 只等待消息完成入队，不等待模型或插件执行结束。
        future = asyncio.run_coroutine_threadsafe(
            self.submit(
                payload["client_id"], payload["request_id"], payload["session_id"], text
            ),
            self._loop,
        )
        try:
            future.result(timeout=5)
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
        except FutureTimeoutError:
            future.cancel()
            return jsonify(
                error="Message submission timed out; check the timeline."
            ), 503
        except RuntimeError:
            return jsonify(error="The web adapter is stopping."), 503
        return jsonify(
            request_id=payload["request_id"], session_id=payload["session_id"]
        ), 202

    def updates(self) -> tuple[Response, int]:
        """读取当前浏览器在上次游标之后的新通知。

        Returns:
            按顺序排列的通知及新游标，或游标无效时的错误。
        """
        client_id = request.args.get("client_id", "")
        if not re.fullmatch(r"[\w-]{1,80}", client_id):
            return jsonify(error="A valid client_id is required."), 400
        try:
            cursor = int(request.args.get("after", "0"))
        except ValueError:
            return jsonify(error="after must be a nonnegative cursor."), 400
        with self._update_lock:
            stream = self._updates.get(client_id, [])
            if not 0 <= cursor <= len(stream):
                return jsonify(error="The update cursor is out of range."), 400
            snapshot = stream[cursor:]
            next_cursor = len(stream)
        return jsonify(updates=snapshot, cursor=next_cursor), 200

    async def submit(
        self, client_id: str, request_id: str, session_id: str, text: str
    ) -> None:
        """在应用事件循环中标准化消息并提交到队列。

        Args:
            client_id: 浏览器标识，仅用于确定通知接收方。
            request_id: 用于区分当前这条消息的全局唯一标识。
            session_id: 会话历史和事件总线锁共同使用的会话标识。
            text: 原始消息文本，包含命令参数。

        Raises:
            ValueError: 消息请求标识已被提交过。
            RuntimeError: 应用已开始关闭。
        """
        if self._closing:
            raise RuntimeError("The web adapter is stopping.")
        if request_id in self._request_ids:
            raise ValueError("request_id has already been submitted.")
        self._request_ids.add(request_id)
        with self._update_lock:
            stream = self._updates.setdefault(client_id, [])
        # 【第三次调整】事件构造复用 sender_id，使目录显示的身份与实际消息身份一致。
        event = WebMessageEvent(
            AstrBotMessage(text, self.sender_id, session_id),
            request_id=request_id,
            updates=stream,
            update_lock=self._update_lock,
        )
        event.publish("queued")
        self.commit_event(event)
        # 这些任务只监听完成通知；真正执行流水线的任务由 EventBus 管理。
        task = asyncio.create_task(self.notify_completion(event))
        self._completion_tasks.add(task)
        task.add_done_callback(self._completion_tasks.discard)

    async def notify_completion(self, event: WebMessageEvent) -> None:
        """独立等待消息结束，让 HTTP 请求可以在入队后立即返回。

        Args:
            event: 完成标记由 EventBus 控制的消息事件。
        """
        await event.completed.wait()
        event.publish("completed")

    async def run(self, demo: bool = False) -> None:
        """通过受管理的线程运行 Flask，直到应用任务被取消。

        Args:
            demo: 网页模式不支持此参数，请使用页面中的实验按钮。

        Raises:
            RuntimeError: 请求了终端演示模式，或 HTTP 服务无法启动。
        """
        if demo:
            raise RuntimeError(
                "Use the browser experiment instead of --demo in web mode."
            )
        self._loop = asyncio.get_running_loop()
        logging.getLogger("werkzeug").setLevel(logging.WARNING)
        try:
            server = make_server("127.0.0.1", self.port, self.app, threaded=True)
        except (OSError, SystemExit) as exc:
            raise RuntimeError(
                f"Could not listen on 127.0.0.1:{self.port}. Try another --port."
            ) from exc
        self.port = server.server_port
        thread = Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.1},
            name="mini-astrbot-flask",
            daemon=True,
        )
        thread.start()
        self.ready.set()
        logger.info("[web] Flask ready at http://127.0.0.1:%s", self.port)
        logger.info("[web] Press Ctrl+C to stop the application.")
        try:
            await asyncio.Event().wait()
        finally:
            self._closing = True
            await asyncio.to_thread(server.shutdown)
            await asyncio.to_thread(thread.join)
            server.server_close()
            tasks = tuple(self._completion_tasks)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
