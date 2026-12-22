"""通过实际消息流水线验证 Flask 的 HTTP 传输行为。"""

import asyncio
import json
import re
import sys
import unittest
from base64 import b64decode
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import flask
    import httpx
    from openai import AsyncOpenAI
except ImportError:
    flask = None

from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.core_lifecycle import AstrBotCoreLifecycle

SAMPLE_PATH = Path(__file__).resolve().parents[1] / "data/plugins/image_reply/sample.png"


@unittest.skipIf(flask is None, "Install mini_astrbot/requirements.txt to test Flask.")
class WebAdapterTests(unittest.IsolatedAsyncioTestCase):
    """验证实际 HTTP 服务与共享 EventBus、会话管理器之间的协作。"""

    async def asyncSetUp(self) -> None:
        """启动应用，让操作系统为 Flask 分配本地端口。"""
        self.lifecycle = AstrBotCoreLifecycle()
        # 【第三次调整】显式使用无管理员配置，避免环境变量影响普通成员的权限断言。
        await self.lifecycle.initialize(
            AstrBotConfig(provider_name="mock", platform_name="web", web_port=0, admins_id=[])
        )
        self.adapter = self.lifecycle.platform_manager.adapter
        self.running = asyncio.create_task(self.lifecycle.start())
        await asyncio.wait_for(self.adapter.ready.wait(), timeout=5)
        self.client = httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{self.adapter.port}", timeout=5
        )

    async def asyncTearDown(self) -> None:
        """先停止 HTTP 与消息任务，再释放插件资源。"""
        await self.client.aclose()
        self.running.cancel()
        await asyncio.gather(self.running, return_exceptions=True)
        await self.lifecycle.stop()

    async def collect(self, request_ids: set[str], client_id: str = "browser") -> list:
        """持续轮询，直到要求的消息全部处理结束。

        Args:
            request_ids: 需要等待完成通知的消息标识集合。
            client_id: 要检查的浏览器通知流。

        Returns:
            按顺序排列的浏览器入队、回复和完成通知。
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
        """验证无需构建的页面及本地 CSS、JavaScript 资源能正常返回。"""
        page = await self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("插件学习工作台", page.text)
        self.assertIn("多会话并发实验室", page.text)
        # 【第三次调整】静态资源测试覆盖本轮新增的学习示例数据模块。
        for asset in ("app.js", "learning.js", "style.css"):
            response = await self.client.get(f"/static/{asset}")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.text)
        self.assertIsInstance(self.adapter.app, flask.Flask)

    async def test_upload_reaches_deepseek_and_remains_in_the_session(self) -> None:
        """Verify the real SDK sends the original PNG and includes it in follow-ups."""
        from astrbot_mini.core.provider.sources.deepseek_source import DeepSeekProvider

        requests = []

        async def respond(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{
                "index": 0, "finish_reason": "stop",
                "message": {"role": "assistant", "content": "图片里有一座山。"},
            }]})

        client = AsyncOpenAI(
            api_key="test-image-key", base_url="https://api.deepseek.com",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
        )
        with patch("astrbot_mini.core.provider.sources.deepseek_source.AsyncOpenAI", return_value=client):
            provider = DeepSeekProvider(AstrBotConfig(deepseek_api_key="test-image-key", deepseek_model="deepseek-flash"))
        self.addAsyncCleanup(provider.close)
        self.lifecycle.scheduler.ctx.provider = provider

        sample = SAMPLE_PATH.read_bytes()
        fields = {"client_id": "browser", "session_id": "A"}
        for request_id, text in (("picture", "图片里有什么？"), ("no-caption", "")):
            response = await self.client.post(
                "/api/messages", data={**fields, "request_id": request_id, "text": text},
                files={"image": ("sample.bin", sample, "application/octet-stream")},
            )
            self.assertEqual(response.status_code, 202)
        response = await self.client.post("/api/messages", json={
            **fields, "request_id": "follow-up", "text": "山是什么颜色？",
        })
        self.assertEqual(response.status_code, 202)
        updates = await self.collect({"picture", "no-caption", "follow-up"})
        self.assertEqual([item["text"] for item in updates if item["type"] == "reply"], [
            "[MiniAstrBot] 图片里有一座山。",
        ] * 3)
        first_user = requests[0]["messages"][1]
        self.assertEqual(first_user["content"][0], {"type": "text", "text": "图片里有什么？"})
        image_url = first_user["content"][1]["image_url"]["url"]
        self.assertTrue(image_url.startswith("data:image/png;base64,"))
        self.assertEqual(b64decode(image_url.split(",", 1)[1]), sample)
        self.assertEqual(requests[1]["messages"][-1]["content"][0]["text"], "请描述这张图片。")
        self.assertEqual(requests[2]["messages"][1], first_user)
        self.assertEqual(requests[2]["messages"][-1]["content"], "山是什么颜色？")

    async def test_plugin_replies_with_a_renderable_png(self) -> None:
        """Check /image sends the bundled picture through the response pipeline."""
        response = await self.client.post("/api/messages", json={
            "client_id": "browser", "request_id": "plugin-image", "session_id": "A", "text": "/image",
        })
        self.assertEqual(response.status_code, 202)
        updates = await self.collect({"plugin-image"})
        reply = next(item for item in updates if item["type"] == "reply")
        self.assertEqual([part["type"] for part in reply["parts"]], ["text", "text", "image"])
        image_url = reply["parts"][-1]["url"]
        self.assertTrue(image_url.startswith("data:image/png;base64,"))
        self.assertEqual(b64decode(image_url.split(",", 1)[1]), SAMPLE_PATH.read_bytes())
        self.assertNotIn("AgentRequestSubStage", updates[-1]["stages"])

    async def test_image_upload_rejects_bad_format_and_oversized_files(self) -> None:
        """Validate the content rather than trusting the uploaded MIME type."""
        fields = {"client_id": "browser", "request_id": "bad-image", "session_id": "A", "text": ""}
        for contents, status in ((b"not a PNG", 400), (b"\0" * (5 * 1024**2 + 1), 413)):
            response = await self.client.post("/api/messages", data=fields, files={"image": ("test.png", contents, "image/png")})
            self.assertEqual(response.status_code, status)
            self.assertIn("error", response.json())
        self.assertTrue(self.lifecycle.event_queue.empty())

    # 【第三次调整】新增测试：页面目录与实际声明一致，且不包含配置值或模型密钥。
    async def test_learning_catalog_matches_loaded_declarations(self) -> None:
        """页面只展示实际注册信息，不包含插件配置值或模型密钥。"""
        page = await self.client.get("/")
        catalog = json.loads(re.search(r'id="learning-catalog">(.*?)</script>', page.text, re.S).group(1))
        self.assertEqual(catalog["provider"], "mock")
        self.assertEqual(catalog["sender_id"], "browser-learner")
        self.assertFalse(catalog["is_admin"])
        self.assertEqual(len(catalog["plugins"]), len(self.lifecycle.plugin_manager.plugins))
        plugins = {plugin["name"]: plugin for plugin in catalog["plugins"]}
        command = next(item for item in plugins["commands_lab"]["commands"] if "/lab greet" in item["names"])
        self.assertIn("/实验 问候", command["names"])
        self.assertIn("<name: str>", command["usage"])
        self.assertIn("[count: int = 1]", command["usage"])
        self.assertTrue(plugins["commands_lab"]["configurable"])
        self.assertNotIn("greeting", plugins["commands_lab"])
        self.assertIn("OnLLMRequestEvent", plugins["llm_lab"]["hooks"])
        self.assertEqual(plugins["llm_lab"]["tools"][0]["name"], "greet_user")
        self.assertEqual([item["priority"] for item in plugins["events_lab"]["listeners"]], [100, 0])
        self.assertNotIn("deepseek_api_key", page.text)
        self.assertEqual(page.headers["Cache-Control"], "no-store")

    # 【第三次调整】新增测试：元数据中的 HTML 字符只作为 JSON 数据嵌入页面。
    async def test_catalog_safely_embeds_plugin_metadata(self) -> None:
        """元数据中的 HTML 字符只作为 JSON 数据显示，不插入脚本。"""
        malicious = '</script><script>alert("metadata")</script>'
        self.adapter.catalog["plugins"][0]["desc"] = malicious
        page = await self.client.get("/")
        self.assertNotIn(malicious, page.text)
        catalog = json.loads(re.search(r'id="learning-catalog">(.*?)</script>', page.text, re.S).group(1))
        self.assertEqual(catalog["plugins"][0]["desc"], malicious)

    # 【第三次调整】新增测试：通过 HTTP 验证命令、过滤、钩子、工具和权限拒绝。
    async def test_learning_examples_use_real_pipeline_over_http(self) -> None:
        """通过实际 HTTP 验证参数、过滤、钩子、工具及权限错误的回复。"""
        commands = next(plugin for plugin in self.lifecycle.plugin_manager.plugins if plugin.plugin_metadata.get("name") == "commands_lab")
        commands.config["greeting"] = "你好"
        samples = {
            "typed": "/lab greet 小明 2",
            "alias": "/实验 问候 小红",
            "observe": "observe: 测试消息",
            "hooks": "/study 插件如何运行",
            "plugin-tool": "/tool_demo 小明",
            "bad-argument": "/lab greet 小明 wrong",
            "denied": "/lab settings greeting Hi",
        }
        for request_id, text in samples.items():
            response = await self.client.post("/api/messages", json={
                "client_id": "browser", "request_id": request_id,
                "session_id": "A", "text": text,
            })
            self.assertEqual(response.status_code, 202)
        updates = await self.collect(set(samples))
        replies = {
            request_id: [item["text"] for item in updates if item["request_id"] == request_id and item["type"] == "reply"]
            for request_id in samples
        }
        self.assertEqual(replies["typed"], ["[MiniAstrBot] 你好，小明！"] * 2)
        self.assertEqual(replies["alias"], ["[MiniAstrBot] 你好，小红！"])
        self.assertIn("先标注再回复", replies["observe"][0])
        self.assertEqual(len(replies["hooks"]), 3)
        self.assertIn("[学习示例]", replies["hooks"][1])
        self.assertIn("命令恢复执行", replies["hooks"][2])
        self.assertIn("请使用 greet_user 工具向 小明 问好。", replies["plugin-tool"][0])
        self.assertIn("Invalid argument count", replies["bad-argument"][0])
        self.assertIn("Permission denied", replies["denied"][0])
        completions = {item["request_id"]: item for item in updates if item["type"] == "completed"}
        for request_id in ("observe", "bad-argument", "denied"):
            self.assertTrue(completions[request_id]["stopped"])
            self.assertIsNone(completions[request_id]["error"])

    # 【第三次调整】新增测试：浏览器管理员身份只能来自服务端运行配置。
    async def test_browser_admin_identity_comes_from_runtime_configuration(self) -> None:
        """浏览器管理员身份取自服务端配置，不接受页面自行声明。"""
        core = AstrBotCoreLifecycle()
        self.addAsyncCleanup(core.stop)
        await core.initialize(AstrBotConfig(provider_name="mock", platform_name="web", admins_id=["browser-learner"]))
        page = core.platform_manager.adapter.app.test_client().get("/").get_data(as_text=True)
        catalog = json.loads(re.search(r'id="learning-catalog">(.*?)</script>', page, re.S).group(1))
        self.assertTrue(catalog["is_admin"])

    async def test_plugin_wait_does_not_block_other_commands(self) -> None:
        """通过显式同步验证并发顺序，不依赖运行速度或固定等待时间。"""
        entered = asyncio.Event()
        release = asyncio.Event()

        async def paused(event):
            """会话 A 发送第一条回复后，等待测试明确允许继续。

            Args:
                event: 当前消息事件。

            Yields:
                分别位于显式同步点之前和之后的回复。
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
            updates = await self.collect({"a2", "b1"})
            self.assertTrue(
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
                [item["request_id"] for item in replies], ["a1", "a2", "b1", "a1"]
            )
            self.assertEqual(replies[0]["text"], "[MiniAstrBot] first")
            self.assertEqual(replies[-1]["text"], "[MiniAstrBot] last")
        finally:
            release.set()

    async def test_histories_are_isolated_and_reset_uses_the_shared_manager(
        self,
    ) -> None:
        """验证 HTTP 入口仍保留正常的 Agent 和会话历史行为。"""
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
        self.assertIn("你说的是「calc 12 + 30」", replies["tool"])
        history = self.lifecycle.conversation_manager.get_history("web:FriendMessage:A")
        self.assertEqual(
            [item["content"] for item in history if item["role"] == "user"], ["third"]
        )

    async def test_polling_is_cursor_based_and_private_to_the_requesting_browser(
        self,
    ) -> None:
        """验证重复提交不会重复处理，不同浏览器的通知流互不混用。"""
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
        # 【第四次调整】验证网页完成通知携带当前消息实际走过的阶段。
        self.assertEqual(updates[-1]["stages"][0], "WakingCheckStage")
        self.assertEqual(
            updates[-1]["stages"][-8:],
            [
                "Main.handle_empty_mention",
                "ResultDecorateStage",
                "RespondStage",
                "ResultDecorateStage",
                "RespondStage",
                "OnAfterMessageSentEvent",
                "ResultDecorateStage",
                "RespondStage",
            ],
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
        """拒绝无效的 HTTP 数据，同时不影响后续消息。"""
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
        """关闭共享服务之前，先取消仍在执行的插件任务。"""
        entered = asyncio.Event()
        hold = asyncio.Event()

        async def blocked(event):
            """保持执行，直到生命周期管理器取消当前任务。

            Args:
                event: 当前消息事件。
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
