"""Bridge Flask HTTP requests to the application's persistent asyncio loop."""

import asyncio
import logging
import re
from concurrent.futures import TimeoutError as FutureTimeoutError
from pathlib import Path
from threading import Lock, Thread
from typing import Any

from flask import Flask, Response, jsonify, request
from werkzeug.serving import make_server

from ...astr_message_event import AstrMessageEvent
from ...astrbot_message import AstrBotMessage
from ...platform import Platform
from .web_event import WebMessageEvent

logger = logging.getLogger(__name__)


class WebAdapter(Platform):
    """Serve the simulator with Flask while EventBus handles all messages.

    HTTP handlers run in Werkzeug threads. They must never directly modify an
    asyncio queue or start a separate event loop for message processing.
    """

    def __init__(
        self, event_queue: asyncio.Queue[AstrMessageEvent | None], port: int = 6190
    ) -> None:
        """Create routes and buffers without starting HTTP or pipeline tasks.

        Args:
            event_queue: Shared queue consumed by the application's EventBus.
            port: Loopback port; zero lets the OS select a port in tests.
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
        static_path = Path(__file__).resolve().parent / "static"
        self.app = Flask(__name__, static_folder=str(static_path))
        self.app.config["MAX_CONTENT_LENGTH"] = 32768
        self.app.add_url_rule("/", view_func=self.index)
        self.app.add_url_rule("/api/messages", view_func=self.receive, methods=["POST"])
        self.app.add_url_rule("/api/updates", view_func=self.updates)

    def index(self) -> Response:
        """Serve the simulator page.

        Returns:
            The local HTML page from Flask's static directory.
        """
        return self.app.send_static_file("index.html")

    def receive(self) -> tuple[Response, int]:
        """Validate an HTTP message and submit it to the existing event loop.

        Returns:
            Acceptance metadata or a validation/service error with HTTP status.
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
        # Flask waits only for enqueueing, never for the model or plugin to finish.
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
        """Return this browser's updates after its last acknowledged cursor.

        Returns:
            Ordered updates and a new cursor, or an invalid-cursor error.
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
        """Normalize and enqueue a message on the application's event loop.

        Args:
            client_id: Browser identifier used only for update delivery.
            request_id: Globally unique identifier for this message.
            session_id: Session key shared by history storage and bus locks.
            text: Original message text, including command arguments.

        Raises:
            ValueError: The request identifier has already been submitted.
            RuntimeError: Application shutdown has begun.
        """
        if self._closing:
            raise RuntimeError("The web adapter is stopping.")
        if request_id in self._request_ids:
            raise ValueError("request_id has already been submitted.")
        self._request_ids.add(request_id)
        with self._update_lock:
            stream = self._updates.setdefault(client_id, [])
        event = WebMessageEvent(
            AstrBotMessage(text, "browser-learner", session_id),
            request_id=request_id,
            updates=stream,
            update_lock=self._update_lock,
        )
        event.publish("queued")
        self.commit_event(event)
        # These tasks only observe completion; pipeline tasks belong to EventBus.
        task = asyncio.create_task(self.notify_completion(event))
        self._completion_tasks.add(task)
        task.add_done_callback(self._completion_tasks.discard)

    async def notify_completion(self, event: WebMessageEvent) -> None:
        """Wait independently so the HTTP request can return immediately.

        Args:
            event: Event whose completed flag is controlled by EventBus.
        """
        await event.completed.wait()
        event.publish("completed")

    async def run(self, demo: bool = False) -> None:
        """Run Flask in a managed thread until application cancellation.

        Args:
            demo: Unsupported here; use the experiment button in the browser.

        Raises:
            RuntimeError: Demo mode is requested or the HTTP server cannot start.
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
