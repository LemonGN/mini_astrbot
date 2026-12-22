"""Exercise group observers, request hooks, tool calls and delivery on the real event bus."""

import asyncio
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch

from astrbot_mini.api.message_components import At, Image, Plain, Reply
from astrbot_mini.builtin_stars.astrbot.main import Main
from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
from astrbot_mini.core.platform.message_type import MessageType
from astrbot_mini.core.platform.sources.web.web_event import WebMessageEvent
from astrbot_mini.core.platform_message_history_mgr import PlatformMessageHistoryManager
from astrbot_mini.core.provider.entities import LLMResponse, ProviderRequest, ToolCall
from astrbot_mini.core.star.star_handler import EventType, StarHandlerMetadata

UMO = "web:GroupMessage:G1"
TOOL = "get_group_message_history"


class GroupChatTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.core = AstrBotCoreLifecycle()
        self.addAsyncCleanup(self.core.stop)
        config = AstrBotConfig(
            provider_name="mock",
            platform_name="web",
            provider_ltm_settings={
                "group_icl_enable": True,
                "group_message_max_cnt": 3,
                "group_message_history_enable": True,
                "group_message_history_max_cnt": 8,
            },
        )
        await self.core.initialize(config)
        self.settings = config.provider_ltm_settings
        self.manager = self.core.platform_message_history_manager
        self.manager.path = Path(folder.name) / "groups.sqlite3"
        self.cache = next(
            p for p in self.core.plugin_manager.plugins if isinstance(p, Main)
        ).group_chat_context
        self.model = AsyncMock(return_value=LLMResponse("answer"))
        self.core.scheduler.ctx.provider.text_chat = self.model
        self.requests = []

        async def capture(event, request):
            """Observe requests before the agent substage releases its event reference.

            Args:
                event: Event passed to request hooks.
                request: Decorated request about to be submitted.
            """
            self.requests.append(request)

        self.core.plugin_manager.star_handlers.append(
            StarHandlerMetadata(capture, [], "capture", EventType.OnLLMRequestEvent)
        )
        self.core._tasks.append(asyncio.create_task(self.core.event_bus.dispatch()))

    async def send(
        self, text, group="G1", member="alice", at=False, parts=None, platform="web"
    ):
        """Wait for one admitted event to finish.

        Args:
            text: Plain message body.
            group: Group ID, or an empty string for private chat.
            member: Sender identity.
            at: Whether the message addresses the bot.
            parts: Optional custom message chain.
            platform: Platform instance ID.

        Returns:
            Completed event with its actual hook and dispatch state.
        """
        message = AstrBotMessage(
            text,
            member,
            group or "G1",
            group_id=group,
            self_id="bot",
            type=MessageType.GROUP_MESSAGE if group else MessageType.FRIEND_MESSAGE,
            message=parts or [],
        )
        if at:
            message.message.insert(0, At("bot"))
        event = WebMessageEvent(message, platform_id=platform)
        await self.core.event_queue.put(event)
        await asyncio.wait_for(event.completed.wait(), 5)
        self.assertIsNone(event.error)
        return event

    async def test_pending_speech_is_injected_once_and_scoped_to_the_group(self):
        first = await self.send("meet at five")
        self.assertEqual(first.get_extra("handlers_parsed_params"), {})
        self.assertFalse(first.is_at_or_wake_command)
        self.assertEqual(first.updates, [])
        self.assertEqual(
            [stage for stage in first.stage_trace if stage.startswith("Main.")],
            [
                "Main.handle_empty_mention",
                "Main.persist_group_message",
                "Main.on_message",
            ],
        )
        await self.send("another group", group="G2")
        await self.send("different platform", platform="qq")
        command = await self.send("/sid")
        self.assertEqual(
            list(command.get_extra("handlers_parsed_params").values()), [{}]
        )
        self.model.assert_not_awaited()
        self.assertEqual(self.core.conversation_manager.get_history(UMO), [])
        private = await self.send("private", group="")
        self.assertEqual(self.requests[-1].extra_user_content_parts, [])
        self.assertNotIn(
            TOOL, [tool.name for tool in self.model.await_args.kwargs["tools"]]
        )
        self.assertIsNone(private.get_extra("_current_platform_message_history_id"))
        question = await self.send("when?", member="bob", at=True)
        self.assertIsNone(question.get_extra("provider_request"))
        request = self.requests[-1]
        self.assertEqual(request.prompt, "when?")
        self.assertEqual(request.contexts, [])
        blocks = self.model.await_args.args[0][0].content
        self.assertEqual(blocks[0], {"type": "text", "text": "when?"})
        self.assertEqual(blocks[1:], request.extra_user_content_parts)
        block = blocks[1]["text"]
        self.assertRegex(block, r"\[alice/\d\d:\d\d:\d\d\]: meet at five")
        for excluded in (
            "when?",
            "/sid",
            "another group",
            "different platform",
            "private",
        ):
            self.assertNotIn(excluded, block)
        self.assertNotIn(UMO, self.cache.raw_records)
        await self.send("again", at=True)
        self.assertEqual(self.requests[-1].extra_user_content_parts, [])
        self.assertEqual(self.requests[-1].contexts[0]["content"], blocks)
        self.assertIn("web:GroupMessage:G2", self.cache.raw_records)
        self.assertIn("qq:GroupMessage:G1", self.cache.raw_records)

    async def test_bounded_memory_with_images_quotes_and_stale_event_markers(self):
        self.settings["group_message_history_enable"] = False
        stale = await self.send("evicted")
        await self.send("", parts=[Image(url="data:image/png;base64,private")])
        await self.send(
            "note",
            parts=[
                Reply("r", sender_nickname="Pat", message_str="hello"),
                Plain("note"),
            ],
        )
        question = await self.send("what?", at=True)
        block = self.requests[-1].extra_user_content_parts[0]["text"]
        self.assertIn("[Image]", block)
        self.assertIn("[Quote(Pat: hello)]", block)
        self.assertNotIn("evicted", block)
        self.assertNotIn("base64", block)
        self.assertFalse(self.manager.path.exists())
        self.assertNotIn(
            TOOL, [tool.name for tool in self.model.await_args.kwargs["tools"]]
        )
        await self.send("future")
        for event in (question, stale):
            request = ProviderRequest("again")
            await self.cache.on_req_llm(event, request)
            self.assertEqual(request.extra_user_content_parts, [])
        self.assertEqual(len(self.cache.raw_records[UMO]), 1)

    async def test_archive_survives_reopen_and_omits_media_payloads(self):
        self.settings["group_icl_enable"] = False
        self.settings["group_message_history_max_cnt"] = 3
        await self.send("other", group="G2")
        await self.send("old")
        await self.send(
            "", parts=[Image(file="secret.png", url="data:image/png;base64,hidden")]
        )
        event = await self.send("question", member="bob", at=True)
        self.assertEqual(self.requests[-1].extra_user_content_parts, [])
        self.assertEqual(self.cache.raw_records, {})
        reopened = PlatformMessageHistoryManager(self.manager.path)
        rows = await reopened.get("web", UMO)
        self.assertEqual([row.content["type"] for row in rows], ["user", "user", "bot"])
        self.assertEqual([row.sender_id for row in rows], ["alice", "bob", "bot"])
        self.assertEqual(
            rows[0].content["message"], [{"type": "plain", "text": "[Image]"}]
        )
        self.assertEqual(
            rows[1].id, event.get_extra("_current_platform_message_history_id")
        )
        self.assertEqual(rows[1].content["message"][0]["type"], "at")
        self.assertEqual(rows[2].content["message"][0]["text"], "answer")
        self.assertEqual(len(await reopened.get("web", "web:GroupMessage:G2")), 1)
        self.assertEqual(
            (await reopened.get("web", UMO, page=2, page_size=1))[0], rows[1]
        )

    async def test_tool_search_is_scoped_paginated_and_excludes_current_message(self):
        await self.send("plan A")
        await self.send("plan B")
        await self.send("plan C", member="bob")
        await self.send("plan D", group="G2")
        self.model.side_effect = [
            LLMResponse(
                "checking",
                [ToolCall(TOOL, {"sender": "Ali", "keyword": "PLAN", "limit": 1})],
            ),
            LLMResponse("final"),
        ]
        event = await self.send("plan question", at=True)
        tool = next(t for t in self.model.await_args.kwargs["tools"] if t.name == TOOL)
        history = self.core.conversation_manager.get_history(UMO)
        result = next(m["content"] for m in history if m["role"] == "tool")
        self.assertIn(",USER,alice,plan B", result)
        self.assertIn("has_more=true", result)
        for excluded in ("plan A", "plan C", "plan D", "plan question"):
            self.assertNotIn(excluded, result)
        cursor = int(result.split("next_before_id=")[1].splitlines()[0])
        page = await tool.call(event, before_id=cursor)
        self.assertIn("plan A", page)
        self.assertNotIn("plan B", page)
        self.assertNotIn("plan question", await tool.call(event, before_id=9999))
        rows = await self.manager.get("web", UMO)
        self.assertEqual(
            [
                r.content["message"][0]["text"]
                for r in rows
                if r.content["type"] == "bot"
            ],
            ["final"],
        )
        self.assertNotIn(TOOL, [t.name for t in self.core.plugin_manager.llm_tools])
        self.model.side_effect = None
        private = await self.send("hello", group="")
        self.assertTrue((await tool.call(private)).startswith("error:"))
        self.assertNotIn(TOOL, [t.name for t in self.model.await_args.kwargs["tools"]])

    async def test_reset_clears_pending_speech_after_send_but_keeps_archive(self):
        await self.send("first", at=True)
        await self.send("pending")
        await self.send("other", group="G2")
        with patch.object(WebMessageEvent, "send", side_effect=RuntimeError("offline")):
            failed = WebMessageEvent(
                AstrBotMessage("/reset", "alice", "G1", type=MessageType.GROUP_MESSAGE)
            )
            await self.core.event_queue.put(failed)
            await asyncio.wait_for(failed.completed.wait(), 5)
            self.assertIn("offline", failed.error)
        self.assertIn(UMO, self.cache.raw_records)
        reset = await self.send("/reset")
        self.assertTrue(reset.get_extra("_clean_group_context_session"))
        self.assertNotIn(UMO, self.cache.raw_records)
        self.assertIn("web:GroupMessage:G2", self.cache.raw_records)
        self.assertEqual(self.core.conversation_manager.get_history(UMO), [])
        self.assertIn(
            "pending",
            json.dumps([row.content for row in await self.manager.get("web", UMO)]),
        )

    async def test_disabled_options_and_blocked_events_do_not_create_a_database(self):
        self.core.config.blocked_keywords = ["blocked"]
        rejected = await self.send("blocked", at=True)
        self.assertTrue(rejected.is_stopped())
        await self.send("private", group="")
        self.settings.update(AstrBotConfig().provider_ltm_settings)
        await self.send("background")
        await self.send("hello", at=True)
        self.assertFalse(self.manager.path.exists())
        self.assertEqual(self.cache.raw_records, {})
        self.assertEqual(self.requests[-1].extra_user_content_parts, [])
        self.assertNotIn(TOOL, [t.name for t in self.model.await_args.kwargs["tools"]])

    async def test_group_web_form_and_json_share_the_same_event_bus(self):
        adapter = self.core.platform_manager.adapter
        adapter._loop = asyncio.get_running_loop()
        client = adapter.app.test_client()
        info = {
            "client_id": "page",
            "request_id": "one",
            "session_id": "G1",
            "text": "lunch",
        }
        bad = await asyncio.to_thread(
            client.post, "/api/messages", json={**info, "group_member": "admin"}
        )
        self.assertEqual(bad.status_code, 400)
        first = await asyncio.to_thread(
            client.post, "/api/messages", json={**info, "group_member": "web-lin"}
        )
        self.assertEqual(first.status_code, 202)
        second = await asyncio.to_thread(
            client.post,
            "/api/messages",
            data={
                **info,
                "request_id": "two",
                "group_member": "web-zhou",
                "mention_bot": "1",
                "text": "where?",
                "image": (BytesIO(b"GIF89a..."), "photo.gif"),
            },
        )
        self.assertEqual(second.status_code, 202)
        await asyncio.wait_for(self.core.event_queue.join(), 5)
        self.model.assert_awaited_once()
        blocks = self.model.await_args.args[0][0].content
        self.assertEqual([b["type"] for b in blocks], ["text", "text", "image_url"])
        self.assertIn("小林", blocks[1]["text"])
        self.assertIn("lunch", blocks[1]["text"])
        rows = await self.manager.get("web", UMO)
        self.assertEqual([r.sender_name for r in rows], ["小林", "小周", "bot"])

    def test_config_merges_defaults_and_rejects_ambiguous_settings(self):
        config = AstrBotConfig(provider_ltm_settings={"group_icl_enable": True})
        self.assertEqual(config.provider_ltm_settings["group_message_max_cnt"], 1000)
        self.assertFalse(config.provider_ltm_settings["group_message_history_enable"])
        self.assertEqual(
            config.provider_ltm_settings["group_message_history_max_cnt"], 700
        )
        for settings in (
            None,
            {"x": 1},
            {"group_icl_enable": "false"},
            {"group_message_max_cnt": 0},
        ):
            with self.assertRaises(ValueError):
                AstrBotConfig(provider_ltm_settings=settings)
