"""Exercise the installed event inspector through the WebUI and real event bus."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
from astrbot_mini.core.provider.entities import LLMResponse, ToolCall
from astrbot_mini.core.star.filter import CommandFilter
from astrbot_mini.core.star.star_handler import StarHandlerMetadata
from data.plugins.astrbot_plugin_event_inspector.main import EventInspector


class InspectorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.core = AstrBotCoreLifecycle()
        self.addAsyncCleanup(self.core.stop)
        await self.core.initialize(
            AstrBotConfig(provider_name="mock", platform_name="web")
        )
        self.adapter = self.core.platform_manager.adapter
        self.client = self.adapter.app.test_client()
        self.plugin = next(
            p for p in self.core.plugin_manager.plugins if isinstance(p, EventInspector)
        )
        self.plugin.history.path = Path(folder.name) / "events.sqlite3"
        self.core._tasks.append(asyncio.create_task(self.core.event_bus.dispatch()))

    async def api(self, path, **kwargs):
        """Drive Flask from a worker thread, as in the live web adapter.

        Args:
            path: Inspector endpoint relative to the plugin API.
            **kwargs: Optional JSON body or request headers.

        Returns:
            Decoded response for an accepted request.
        """
        method = self.client.post if "json" in kwargs else self.client.get
        response = await asyncio.to_thread(method, "/inspector/api/" + path, **kwargs)
        self.assertEqual(response.status_code, 200, response.data)
        return response.get_json()

    async def record(self, text, key="first", **group_fields):
        """Wait for storage and read a trace back through the public API.

        Args:
            text: Message to submit to the WebUI.
            key: Unique request identifier.
            **group_fields: Optional group member and structured mention.

        Returns:
            Stored trace for the message.
        """
        await self.adapter.submit("browser", key, "A", text, **group_fields)
        await asyncio.wait_for(self.core.event_queue.join(), 4)
        await self.plugin.history.queue.join()
        state = await self.api("state")
        item = next(event for event in state["events"] if event["trace"] == key)
        return await self.api("event/" + item["id"])

    async def test_greeting_tree_matches_native_task_and_dispatch_boundaries(self):
        self.assertIn(b"/inspector/", self.client.get("/").data)
        with self.client.get("/inspector/") as response:
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"mini.js", response.data)
        self.assertFalse((await self.api("state"))["enabled"])
        original = PipelineScheduler.execute
        await self.api("capture", json={"enabled": True, "mode": "full"})
        doc = await self.record("你好")
        spans = doc["spans"]
        self.assertEqual(doc["info"]["state"], "ok")
        self.assertEqual(
            [s["name"] for s in spans if s.get("taskRoot")],
            [
                "PipelineScheduler.execute",
                "NativeAgentSession.execute_turn",
                "ToolLoopAgentRunner._native_step",
            ],
        )
        self.assertEqual([s["task"] for s in spans if s.get("taskRoot")], [1, 2, 3])
        self.assertEqual(
            [link["kind"] for link in doc["links"]], ["task", "task", "output"]
        )
        self.assertEqual(sum(s["name"] == "WebMessageEvent.send" for s in spans), 1)
        for name, task, parent_name in (
            ("Main.decorate_llm_req", 2, "MainAgentSession._prepare_turn"),
            ("Main.persist_llm_response", 3, "ToolLoopAgentRunner._native_step"),
            ("Main.after_message_sent", 1, "RespondStage.process"),
        ):
            hook = next(span for span in spans if span["name"] == name)
            self.assertEqual(hook["task"], task)
            parent = spans[hook["parent"]]
            while parent.get("helper"):
                parent = spans[parent["parent"]]
            self.assertEqual(parent["name"], parent_name)
        for stage in ("ResultDecorateStage.process", "RespondStage.process"):
            calls = [s for s in spans if s["name"] == stage]
            self.assertEqual([bool(s.get("empty")) for s in calls], [True, False, True])
            parents = []
            for span in calls:
                parent = spans[span["parent"]]
                while parent.get("helper"):
                    parent = spans[parent["parent"]]
                parents.append(parent["name"])
            self.assertEqual(
                parents,
                [
                    "StarRequestSubStage.process",
                    "InternalAgentSubStage.process",
                    "PipelineScheduler.execute",
                ],
            )
        for span in spans[1:]:
            parent = spans[span["parent"]]
            self.assertLessEqual(parent["start"], span["start"])
            self.assertLessEqual(span["start"], span["end"])
            self.assertLessEqual(span["end"], parent["end"])
        await self.api("capture", json={"enabled": False, "mode": "full"})
        self.assertIs(PipelineScheduler.execute, original)
        self.assertFalse(self.plugin.inspector.patches)
        self.assertFalse((await self.api("clear", json={"confirm": True}))["events"])
        self.assertIsNone(self.plugin.history.read(doc["info"]["id"]))

    async def test_direct_send_and_llm_control_match_process_decision(self):
        """直接发送和禁止默认回复均跳过模型，追踪页应显示各自真实的原因。"""

        async def direct(event):
            await event.send(event.plain_result("已直接发送"))

        async def quiet(event):
            event.should_call_llm(True)

        self.core.plugin_manager.star_handlers.extend(
            [
                StarHandlerMetadata(direct, [CommandFilter("direct")], "direct"),
                StarHandlerMetadata(quiet, [CommandFilter("quiet")], "quiet"),
            ]
        )
        await self.api("capture", json={"enabled": True, "mode": "full"})
        for command, sent in (("direct", True), ("quiet", False)):
            with self.subTest(command=command):
                doc = await self.record("/" + command, command)
                self.assertEqual(doc["info"]["llm"], 0)
                spans = doc["spans"]
                self.assertEqual(
                    sum(s["name"] == "WebMessageEvent.send" for s in spans), int(sent)
                )
                process = next(s for s in spans if s["name"] == "ProcessStage.process")
                self.assertEqual(
                    process["decision"],
                    {
                        "is_at_or_wake_command": True,
                        "_has_send_oper": sent,
                        "call_llm": not sent,
                        "is_stopped": False,
                    },
                )

    async def test_group_tree_observers_run_before_the_optional_agent(self):
        self.core.config.provider_ltm_settings["group_icl_enable"] = True
        await self.api("capture", json={"enabled": True, "mode": "full"})
        quiet = await self.record("Meet at five", group_member="web-lin")
        question = await self.record(
            "When?", "second", group_member="web-zhou", mention_bot=True
        )
        self.assertEqual(quiet["info"]["user"], "web-lin")
        self.assertEqual(question["info"]["user"], "web-zhou")
        self.assertEqual(question["info"]["nickname"], "小周")
        self.assertEqual(question["info"]["session"], quiet["info"]["session"])
        for doc in (quiet, question):
            listeners = [
                span["name"]
                for span in doc["spans"]
                if span["name"].startswith("Main.") and not span.get("hook")
            ]
            self.assertEqual(
                listeners,
                [
                    "Main.handle_empty_mention",
                    "Main.persist_group_message",
                    "Main.on_message",
                ],
            )
        self.assertEqual(quiet["info"]["llm"], 0)
        self.assertNotIn("WebMessageEvent.send", [s["name"] for s in quiet["spans"]])
        self.assertEqual(question["info"]["llm"], 1)
        self.assertEqual(
            sum(s["name"] == "WebMessageEvent.send" for s in question["spans"]), 1
        )
        self.assertIn("Meet at five", json.dumps(question["pool"]))

    async def test_plugin_return_yield_and_multi_step_tool_flow(self):
        async def by_return(event):
            return event.request_llm("returned")

        self.core.plugin_manager.star_handlers.append(
            StarHandlerMetadata(by_return, [CommandFilter("byreturn")], "by_return")
        )
        await self.api("capture", json={"enabled": True, "mode": "full"})
        first = await self.record("/byreturn")
        agent = next(
            s for s in first["spans"] if s["name"] == "AgentRequestSubStage.process"
        )
        trigger = first["spans"][agent["trigger"]]
        self.assertEqual(trigger["outputs"][0]["op"], "return")
        self.assertLessEqual(trigger["end"], agent["start"])
        self.assertEqual(first["spans"][agent["parent"]]["name"], "call_handler")
        self.core.scheduler.ctx.provider.text_chat = AsyncMock(
            side_effect=[
                LLMResponse("checking", [ToolCall("greet_user", {"name": "Lily"})]),
                LLMResponse("answer"),
            ]
        )
        doc = await self.record("/tool_demo Lily", "second")
        agent = next(
            s for s in doc["spans"] if s["name"] == "AgentRequestSubStage.process"
        )
        self.assertEqual(agent["parent"], agent["trigger"])
        self.assertEqual(doc["spans"][agent["trigger"]]["outputs"][0]["op"], "yield")
        steps = [s for s in doc["spans"] if s["kind"] == "step"]
        self.assertEqual([s["round"] for s in steps], [1, 2])
        self.assertEqual(
            [[op["kind"] for op in s["operations"]] for s in steps],
            [["llm", "tool"], ["llm"]],
        )
        for step in steps:
            for operation in step["operations"]:
                self.assertEqual(operation["state"], "ok")
                self.assertLessEqual(operation["start"], operation["end"])
        # 原插件只保留模型与工具生成器的暂停次数，详细结果单独保存在步骤的操作中。
        self.assertEqual(
            [
                (span["kind"], span["yields"])
                for span in doc["spans"]
                if span["kind"] in ("llm", "tool")
            ],
            [("llm", 1), ("tool", 1), ("llm", 1)],
        )
        runner = next(s for s in doc["spans"] if s["kind"] == "runner")
        self.assertEqual(len(runner["checkpoints"]), 4)
        self.assertEqual(doc["info"]["tools"], 1)
        self.assertEqual(doc["info"]["llm"], 2)
        self.assertEqual(sum(link["kind"] == "output" for link in doc["links"]), 2)
        self.assertNotIn('"updates":', json.dumps(doc["pool"]))

    async def test_concurrent_sessions_and_stop_while_in_flight(self):
        started, resume = asyncio.Event(), asyncio.Event()

        async def waiting(*args, **kwargs):
            started.set()
            await resume.wait()
            return LLMResponse("done")

        self.core.scheduler.ctx.provider.text_chat = waiting
        await self.api("capture", json={"enabled": True, "mode": "basic"})
        await self.adapter.submit("browser", "waiting", "B", "private")
        await asyncio.wait_for(started.wait(), 2)
        await self.api("capture", json={"enabled": True, "mode": "standard"})
        await self.adapter.submit("browser", "quick", "A", "/image")
        for _ in range(100):
            if self.plugin.history.index:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(len(self.plugin.history.index), 1)
        state = await self.api("capture", json={"enabled": False, "mode": "full"})
        self.assertEqual([s["trace"] for s in state["running"]], ["waiting"])
        await self.adapter.submit("browser", "ignored", "A", "/sid")
        resume.set()
        await asyncio.wait_for(self.core.event_queue.join(), 2)
        state = await self.api("state")
        self.assertEqual(
            {s["session"]: s["mode"] for s in state["events"]},
            {"A": "standard", "B": "basic"},
        )
        self.assertEqual(len(state["events"]), 2)
        self.assertFalse(self.plugin.inspector.patches)
        for summary in state["events"]:
            doc = await self.api("event/" + summary["id"])
            if summary["mode"] == "basic":
                self.assertEqual(len(doc["pool"]), 1)
            else:
                self.assertNotIn("private", json.dumps(doc))
                self.assertNotIn("base64,", json.dumps(doc))

    async def test_reject_foreign_requests_and_invalid_commands(self):
        for headers in ({"Origin": "https://example.org"}, {"Host": "example.org"}):
            response = self.client.get("/inspector/api/state", headers=headers)
            self.assertEqual(response.status_code, 403)
        for route in ("capture", "clear"):
            response = await asyncio.to_thread(
                self.client.post, "/inspector/api/" + route, json={}
            )
            self.assertEqual(response.status_code, 400)
        self.assertFalse(self.plugin.inspector.enabled)
