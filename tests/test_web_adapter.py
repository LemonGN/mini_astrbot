"""Verify Flask HTTP transport through the real message-processing pipeline."""

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import flask
    import httpx
except ImportError:
    flask = None

from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.core_lifecycle import AstrBotCoreLifecycle


@unittest.skipIf(flask is None, "Install mini_astrbot/requirements.txt to test Flask.")
class WebAdapterTests(unittest.IsolatedAsyncioTestCase):
    """Exercise a real HTTP server sharing one EventBus and session manager."""

    async def asyncSetUp(self) -> None:
        """Start the application with Flask on an OS-selected local port."""
        self.lifecycle = AstrBotCoreLifecycle()
        await self.lifecycle.initialize(
            AstrBotConfig(provider_name="mock", platform_name="web", web_port=0)
        )
        self.adapter = self.lifecycle.platform_manager.adapter
        self.running = asyncio.create_task(self.lifecycle.start())
        await asyncio.wait_for(self.adapter.ready.wait(), timeout=5)
        self.client = httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{self.adapter.port}", timeout=5
        )

    async def asyncTearDown(self) -> None:
        """Stop HTTP and message tasks before releasing plugin resources."""
        await self.client.aclose()
        self.running.cancel()
        await asyncio.gather(self.running, return_exceptions=True)
        await self.lifecycle.stop()

    async def collect(self, request_ids: set[str], client_id: str = "browser") -> list:
        """Poll until all requested messages have finished.

        Args:
            request_ids: Message identifiers whose completions must be observed.
            client_id: Browser update stream to inspect.

        Returns:
            Ordered queue, reply, and completion notifications for the browser.
        """
        deadline = asyncio.get_running_loop().time() + 5
        while asyncio.get_running_loop().time() < deadline:
            response = await self.client.get(
                "/api/updates", params={"client_id": client_id, "after": 0}
            )
            self.assertEqual(response.status_code, 200)
            updates = response.json()["updates"]
            completed = {
                update["request_id"]
                for update in updates
                if update["type"] == "completed"
            }
            if request_ids <= completed:
                return updates
            await asyncio.sleep(0.01)
        self.fail("Timed out waiting for browser message completion.")

    async def test_page_and_assets_are_served_by_flask(self) -> None:
        """Serve a buildless page and its local CSS and JavaScript assets."""
        page = await self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("多会话并发实验室", page.text)
        for asset in ("app.js", "style.css"):
            response = await self.client.get(f"/static/{asset}")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.text)
        self.assertIsInstance(self.adapter.app, flask.Flask)

    async def test_other_session_replies_while_same_session_waits(self) -> None:
        """Observe concurrency without relying on wall-clock speed or sleeps."""
        entered = asyncio.Event()
        release = asyncio.Event()

        async def paused(event):
            """Hold session A after delivering its first reply.

            Args:
                event: Current message event.

            Yields:
                Replies before and after the explicit synchronization point.
            """
            yield event.plain_result("first")
            entered.set()
            await release.wait()
            yield event.plain_result("last")

        handler = next(
            metadata
            for metadata in self.lifecycle.plugin_manager.star_handlers
            if metadata.handler_name == "helloworld"
        )
        handler.handler = paused
        try:
            first = await self.client.post(
                "/api/messages",
                json={
                    "client_id": "browser",
                    "request_id": "a1",
                    "session_id": "A",
                    "text": "/helloworld",
                },
            )
            self.assertEqual(first.status_code, 202)
            await asyncio.wait_for(entered.wait(), timeout=2)
            for request_id, session_id in (("a2", "A"), ("b1", "B")):
                response = await self.client.post(
                    "/api/messages",
                    json={
                        "client_id": "browser",
                        "request_id": request_id,
                        "session_id": session_id,
                        "text": "/sid",
                    },
                )
                self.assertEqual(response.status_code, 202)
            updates = await self.collect({"b1"})
            self.assertFalse(
                any(
                    item["request_id"] == "a2" and item["type"] == "reply"
                    for item in updates
                )
            )
            self.assertFalse(
                any(
                    item["request_id"] == "a1" and item["type"] == "completed"
                    for item in updates
                )
            )
            release.set()
            updates = await self.collect({"a1", "a2", "b1"})
            replies = [item for item in updates if item["type"] == "reply"]
            self.assertEqual(
                [item["request_id"] for item in replies], ["a1", "b1", "a1", "a2"]
            )
            self.assertEqual(replies[0]["text"], "[MiniAstrBot] first")
            self.assertEqual(replies[2]["text"], "[MiniAstrBot] last")
        finally:
            release.set()

    async def test_histories_are_isolated_and_reset_uses_the_shared_manager(
        self,
    ) -> None:
        """Preserve normal Agent behavior behind the new HTTP adapter."""
        samples = (
            ("first", "A", "first"),
            ("second", "A", "second"),
            ("other", "B", "other"),
            ("reset", "A", "/reset"),
            ("third", "A", "third"),
            ("tool", "B", "calc 12 + 30"),
        )
        for request_id, session_id, text in samples:
            response = await self.client.post(
                "/api/messages",
                json={
                    "client_id": "browser",
                    "request_id": request_id,
                    "session_id": session_id,
                    "text": text,
                },
            )
            self.assertEqual(response.status_code, 202)
        updates = await self.collect({item[0] for item in samples})
        replies = {
            item["request_id"]: item["text"]
            for item in updates
            if item["type"] == "reply"
        }
        self.assertIn("你上一条说的是「first」", replies["second"])
        self.assertNotIn("你上一条", replies["other"])
        self.assertNotIn("你上一条", replies["third"])
        self.assertIn("12 + 30 = 42", replies["tool"])
        history = self.lifecycle.conversation_manager.get_history("web:FriendMessage:A")
        self.assertEqual(
            [item["content"] for item in history if item["role"] == "user"], ["third"]
        )

    async def test_polling_is_cursor_based_and_private_to_the_requesting_browser(
        self,
    ) -> None:
        """Do not duplicate a submitted message or mix browser update streams."""
        payload = {
            "client_id": "browser",
            "request_id": "once",
            "session_id": "A",
            "text": "/sid",
        }
        self.assertEqual(
            (await self.client.post("/api/messages", json=payload)).status_code, 202
        )
        self.assertEqual(
            (await self.client.post("/api/messages", json=payload)).status_code, 409
        )
        updates = await self.collect({"once"})
        self.assertEqual(
            [item["type"] for item in updates], ["queued", "reply", "completed"]
        )
        response = await self.client.get(
            "/api/updates", params={"client_id": "browser", "after": len(updates)}
        )
        self.assertEqual(response.json(), {"cursor": len(updates), "updates": []})
        other = await self.client.get("/api/updates", params={"client_id": "another"})
        self.assertEqual(other.json(), {"cursor": 0, "updates": []})

    async def test_invalid_requests_do_not_enqueue_and_empty_input_completes(
        self,
    ) -> None:
        """Reject invalid HTTP data without breaking subsequent messages."""
        payload = {
            "client_id": "browser",
            "request_id": "invalid",
            "session_id": "A",
            "text": "/sid",
        }
        for invalid in (
            [],
            {**payload, "session_id": "bad:session"},
            {**payload, "text": 123},
        ):
            self.assertEqual(
                (await self.client.post("/api/messages", json=invalid)).status_code, 400
            )
        response = await self.client.post(
            "/api/messages", json=payload, headers={"Origin": "https://example.com"}
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(self.lifecycle.event_queue.empty())
        self.assertEqual(
            (
                await self.client.get(
                    "/api/updates", params={"client_id": "browser", "after": -1}
                )
            ).status_code,
            400,
        )
        payload.update(request_id="blank", text="   ")
        self.assertEqual(
            (await self.client.post("/api/messages", json=payload)).status_code, 202
        )
        updates = await self.collect({"blank"})
        self.assertEqual([item["type"] for item in updates], ["queued", "completed"])
        self.assertTrue(updates[-1]["stopped"])

    async def test_shutdown_reclaims_waiters_and_stops_http(self) -> None:
        """Cancel an active plugin before closing the shared services."""
        entered = asyncio.Event()
        hold = asyncio.Event()

        async def blocked(event):
            """Remain active until lifecycle cancellation.

            Args:
                event: Current message event.
            """
            entered.set()
            await hold.wait()

        handler = next(
            metadata
            for metadata in self.lifecycle.plugin_manager.star_handlers
            if metadata.handler_name == "sid"
        )
        handler.handler = blocked
        response = await self.client.post(
            "/api/messages",
            json={
                "client_id": "browser",
                "request_id": "blocked",
                "session_id": "A",
                "text": "/sid",
            },
        )
        self.assertEqual(response.status_code, 202)
        await asyncio.wait_for(entered.wait(), timeout=2)
        await asyncio.wait_for(self.lifecycle.stop(), timeout=3)
        await asyncio.gather(self.running, return_exceptions=True)
        self.assertFalse(self.adapter._completion_tasks)
        self.assertFalse(self.lifecycle.event_bus._pending_tasks)
        self.assertTrue(all(task.done() for task in self.lifecycle._tasks))
        with self.assertRaises(httpx.ConnectError):
            await self.client.get("/")


if __name__ == "__main__":
    unittest.main()
