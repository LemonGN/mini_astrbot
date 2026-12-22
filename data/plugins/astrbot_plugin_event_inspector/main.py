"""Mini AstrBot WebUI port of LemonGN/astrbot_plugin_event_inspector v1.1.0."""

import asyncio
import json
import uuid
from concurrent.futures import TimeoutError as FutureTimeoutError
from pathlib import Path

from astrbot_mini.api.star import Context, Star
from astrbot_mini.core.utils.path_utils import get_astrbot_data_path

from .store import History

NAME = "astrbot_plugin_event_inspector"


class EventInspector(Star):
    """Serve the original inspector UI from Mini's loopback-only Flask server."""

    def __init__(self, context: Context):
        super().__init__(context)
        self.history = History(
            get_astrbot_data_path() / "plugin_data" / NAME / "events.sqlite3"
        )
        self.inspector = None
        self.lock = asyncio.Lock()
        self.generation = uuid.uuid4().hex
        self.closed = False

    def register_web(self, app, queue, handlers):
        """Mount the inspector on the same server as the chat interface.

        Args:
            app: Web adapter's Flask application.
            queue: Queue read by the event bus.
            handlers: Live declarations owned by this plugin manager.

        Returns:
            Local path to the plugin page.
        """
        from flask import Blueprint, Response, jsonify, request

        from .hooks import Inspector

        loop = asyncio.get_running_loop()
        self.inspector = Inspector(queue, self.history, handlers)
        view = Blueprint(
            NAME,
            __name__,
            url_prefix="/inspector",
            static_folder=str(Path(__file__).parent / "views" / "inspector"),
            static_url_path="",
        )

        @view.before_request
        def local_only():
            # Mini has no dashboard login. Reject foreign hosts and browser origins.
            origin = request.headers.get("Origin")
            if (
                request.remote_addr != "127.0.0.1"
                or request.host.split(":")[0].lower() not in {"127.0.0.1", "localhost"}
                or (origin and origin != request.host_url.rstrip("/"))
                or request.headers.get("Sec-Fetch-Site") == "cross-site"
            ):
                return jsonify(error="仅限本机 WebUI 访问。"), 403

        @view.after_request
        def set_headers(response):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Frame-Options"] = "DENY"
            return response

        @view.get("/")
        def index():
            return view.send_static_file("index.html")

        @view.get("/api/state", defaults={"action": "state"})
        @view.get("/api/event/<key>", defaults={"action": "event"})
        @view.post("/api/capture", defaults={"action": "capture"})
        @view.post("/api/clear", defaults={"action": "clear"})
        def dispatch(action, key=None):
            if request.method == "POST" and (request.content_length or 0) > 1024:
                return jsonify(error="请求过大。"), 413
            body = request.get_json(silent=True) if request.method == "POST" else None
            if self.closed or loop.is_closed():
                return jsonify(error="事件追踪已关闭。"), 503
            # Flask runs on worker threads. Only the bot's own loop may install
            # probes or inspect mutable in-flight traces and asyncio tasks.
            future = asyncio.run_coroutine_threadsafe(
                self._dispatch(action, key, request.args.get("version"), body), loop
            )
            try:
                data, status = future.result(timeout=10)
            except FutureTimeoutError:
                future.cancel()
                return jsonify(error="事件追踪请求超时。"), 503
            except Exception:
                self.logger.exception("Event inspector request failed")
                return jsonify(error="事件追踪请求失败，请检查服务日志。"), 500
            return Response(data, status=status, mimetype="application/json")

        app.register_blueprint(view)
        return view.url_prefix + "/"

    async def _dispatch(self, action, key, version, body):
        """Handle a request on the owner loop and detach data before crossing threads.

        Args:
            action: State, detail, capture or clear operation.
            key: Trace identifier for a detail request.
            version: Last history revision displayed by this client.
            body: Decoded command body, if any.

        Returns:
            Encoded JSON and HTTP status.
        """
        async with self.lock:
            inspector = self.inspector
            if self.closed or inspector is None:
                return json.dumps({"error": "插件已卸载。"}), 503
            if self.history.worker is None:
                await self.history.start()
            if action == "event":
                trace = next(
                    (t for t in inspector.running.values() if t.id == key), None
                )
                trace = trace or self.history.pending.get(key)
                result = (
                    trace.export()
                    if trace
                    else await asyncio.to_thread(self.history.read, key)
                )
                if not result:
                    return json.dumps({"error": "事件已过期或被清理。"}), 404
                return json.dumps(result, ensure_ascii=False), 200
            if action == "capture":
                if (
                    not isinstance(body, dict)
                    or not isinstance(body.get("enabled"), bool)
                    or body.get("mode") not in ("basic", "standard", "full")
                ):
                    return json.dumps({"error": "追踪配置无效。"}), 400
                inspector.configure(body["enabled"], body["mode"])
            elif action == "clear":
                if not isinstance(body, dict) or body.get("confirm") is not True:
                    return json.dumps({"error": "请确认清空历史。"}), 400
                inspector.close(discard=True)
                await self.history.clear()
                inspector.skipped = 0
            current = f"{self.generation}-{self.history.revision}"
            response = {
                "enabled": inspector.enabled,
                "mode": inspector.mode,
                "version": current,
                "skipped": inspector.skipped + self.history.failures,
                "running": [trace.summary() for trace in inspector.running.values()],
            }
            if version != current:
                response["events"] = list(self.history.index.values())
            return json.dumps(response, ensure_ascii=False), 200

    async def terminate(self):
        """Restore probes before draining the asynchronous history writer."""
        async with self.lock:
            self.closed = True
            if self.inspector:
                self.inspector.close()
            await self.history.close()
