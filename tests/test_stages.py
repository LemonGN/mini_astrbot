"""Verify stage execution, short circuits, and Agent routing from real events."""

# 【第四次调整】验证新增阶段、提前停止、限流、Agent 分流和重复经过的阶段。
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from astrbot_mini.api.message_components import At, BaseMessageComponent, Image, Plain
from astrbot_mini.core.agent.events import (
    MessageCompleted,
    OutputReady,
    RequestFinished,
    RequestStarted,
    TurnFinished,
    TurnPrepared,
    TurnStarted,
)
from astrbot_mini.core.agent.runtime import AgentInput
from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot_mini.core.pipeline.rate_limit_check import stage as rate_limit
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
from astrbot_mini.core.platform.sources.web.web_event import WebMessageEvent
from astrbot_mini.core.provider.entities import LLMResponse
from astrbot_mini.core.star.filter import (
    CommandFilter,
    EventMessageType,
    EventMessageTypeFilter,
)
from astrbot_mini.core.star.star_handler import StarHandlerMetadata

TOP_LEVEL = [
    "WakingCheckStage",
    "WhitelistCheckStage",
    "SessionStatusCheckStage",
    "RateLimitStage",
    "ContentSafetyCheckStage",
    "PreProcessStage",
    "ProcessStage",
    "ResultDecorateStage",
    "RespondStage",
]
ORIGIN = "web:FriendMessage:A"
TAIL = TOP_LEVEL[-2:]
SENT_TAIL = [*TAIL, "OnAfterMessageSentEvent"]
LISTENER = ["StarRequestSubStage", "Main.handle_empty_mention", *TAIL]
AGENT_TURN = [
    "AgentRequestSubStage",
    "InternalAgentSubStage",
    "AgentSession.run_turn",
    "NativeAgentSession.execute_turn",
    "MainAgentSession._prepare_turn",
    "OnLLMRequestEvent",
    "ToolLoopAgentRunner.step_until_done",
    "ToolLoopAgentRunner.step · 第 1 轮",
    "ToolLoopAgentRunner._native_step",
    "ToolLoopAgentRunner._recorded_responses",
    "OnLLMResponseEvent",
    "NativeAgentSession._finish_turn",
]


class StageFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.core = AstrBotCoreLifecycle()
        self.addAsyncCleanup(self.core.stop)

    async def test_policy_gates_stop_in_order(self) -> None:
        """Verify that a denied message cannot run later stages."""
        config = AstrBotConfig(provider_name="mock", session_allowlist=["other"])
        await self.core.initialize(config)
        cases = (
            (" ", 1),
            ("/sid", 2),
            ("/sid", 3),
            ("/sid", 5),
        )
        for index, (message, stages) in enumerate(cases):
            if index == 2:
                config.session_allowlist = [ORIGIN]
                config.disabled_sessions = [ORIGIN]
            if index == 3:
                config.disabled_sessions = []
                config.blocked_keywords = ["SID"]
            with self.subTest(stopped_at=TOP_LEVEL[stages - 1]):
                event = WebMessageEvent(AstrBotMessage(message, "learner", "A"))
                await self.core.scheduler.execute(event)
                self.assertEqual(event.stage_trace, TOP_LEVEL[:stages])
                self.assertTrue(event.is_stopped())
                self.assertEqual(event.updates, [])
        self.assertEqual(self.core.conversation_manager.get_history(ORIGIN), [])

    async def test_routes_and_repeated_tail(self) -> None:
        """Observe successive plugin replies and two Agent requests in one event."""
        await self.core.initialize(AstrBotConfig(provider_name="mock"))
        self.assertEqual(
            [type(s).__name__ for s in self.core.scheduler.stages], TOP_LEVEL
        )

        async def cascade(event: WebMessageEvent):
            yield event.plain_result("first")
            yield event.request_llm("one")
            yield event.request_llm("two")

        self.core.plugin_manager.star_handlers.append(
            StarHandlerMetadata(cascade, [CommandFilter("cascade")], "cascade")
        )
        event = WebMessageEvent(AstrBotMessage("/cascade", "learner", "A"))
        await self.core.scheduler.execute(event)
        self.assertEqual(
            event.stage_trace,
            TOP_LEVEL[:-2] + LISTENER + SENT_TAIL + (AGENT_TURN + SENT_TAIL) * 2 + TAIL,
        )
        self.assertEqual(len(event.updates), 3)
        self.assertIsNone(event.get_result())
        self.assertIsNone(event.get_extra("provider_request"))

    async def test_greeting_matches_native_task_and_delivery_order(self) -> None:
        """Verify all three tasks and the empty, sent, empty tail sequence."""
        await self.core.initialize(AstrBotConfig(provider_name="mock"))
        tasks = {}
        respond_has_result = []

        class TracedEvent(WebMessageEvent):
            """Collect the live task and result at each stage entry."""

            def record_stage(self, name: str) -> None:
                """Capture stage ownership alongside the browser's normal trace.

                Args:
                    name: Entered stage.
                """
                super().record_stage(name)
                tasks[name] = asyncio.current_task()
                if name == "RespondStage":
                    respond_has_result.append(self.get_result() is not None)

        event = TracedEvent(AstrBotMessage("你好", "learner", "A"))
        await self.core.event_queue.put(event)
        await self.core.event_queue.put(None)
        await asyncio.wait_for(self.core.event_bus.dispatch(), timeout=3)

        self.assertTrue(event.completed.is_set())
        self.assertIsNone(event.error)
        self.assertEqual(
            event.stage_trace, TOP_LEVEL[:-2] + LISTENER + AGENT_TURN + SENT_TAIL + TAIL
        )
        self.assertEqual(respond_has_result, [False, True, False])
        self.assertEqual([item["type"] for item in event.updates], ["reply"])
        self.assertIn("你好", event.updates[0]["text"])
        event.publish("completed")
        self.assertEqual(event.updates[-1]["stages"], event.stage_trace)

        message_task = tasks["WakingCheckStage"]
        turn_task = tasks["NativeAgentSession.execute_turn"]
        step_task = tasks["ToolLoopAgentRunner._native_step"]
        self.assertEqual(len({message_task, turn_task, step_task}), 3)
        for name in ("Main.handle_empty_mention", "AgentSession.run_turn", *SENT_TAIL):
            self.assertIs(tasks[name], message_task)
        for name in (
            "OnLLMRequestEvent",
            "ToolLoopAgentRunner.step · 第 1 轮",
            "NativeAgentSession._finish_turn",
        ):
            self.assertIs(tasks[name], turn_task)
        for name in ("ToolLoopAgentRunner._recorded_responses", "OnLLMResponseEvent"):
            self.assertIs(tasks[name], step_task)

    async def test_single_mention_of_bot_replies_without_using_model(self) -> None:
        """Exercise the listener with a platform-supplied bot identity."""
        await self.core.initialize(AstrBotConfig(provider_name="mock"))
        message = AstrBotMessage("", "learner", "A", message=[At(42)], self_id="42")
        event = WebMessageEvent(message)
        await self.core.scheduler.execute(event)

        self.assertIn("Main.handle_empty_mention", event.stage_trace)
        self.assertNotIn("AgentRequestSubStage", event.stage_trace)
        self.assertEqual(
            [item["text"] for item in event.updates], ["[MiniAstrBot] 想要问什么呢？"]
        )

    async def test_media_segment_reaches_plugin_and_reply_preserves_order(self) -> None:
        await self.core.initialize(AstrBotConfig(provider_name="mock"))
        image = Image(url="https://example.com/sample.png")
        message = AstrBotMessage("", "learner", "A", message=[image])
        event = WebMessageEvent(message)

        async def reply(event: WebMessageEvent):
            self.assertEqual(event.get_messages(), [image])
            self.assertIsInstance(event.get_messages()[0], BaseMessageComponent)
            yield event.chain_result([At(qq="learner"), image, Plain("收到")])

        self.core.plugin_manager.star_handlers.append(
            StarHandlerMetadata(
                reply, [EventMessageTypeFilter(EventMessageType.ALL)], "media"
            )
        )

        await self.core.scheduler.execute(event)

        self.assertEqual(
            [update["text"] for update in event.updates],
            ["[MiniAstrBot] @learner [Image] 收到"],
        )
        self.assertEqual(self.core.conversation_manager.get_history(ORIGIN), [])

    async def test_unhandled_media_stays_out_of_default_text_agent(self) -> None:
        await self.core.initialize(AstrBotConfig(provider_name="mock"))
        message = AstrBotMessage("", "learner", "A", message=[Image(file="photo.png")])
        event = WebMessageEvent(message)

        await self.core.scheduler.execute(event)

        self.assertIn("ProcessStage", event.stage_trace)
        self.assertNotIn("OnLLMRequestEvent", event.stage_trace)
        self.assertEqual(event.updates, [])

    async def test_rate_limit_discard_and_stall(self) -> None:
        """Keep windows session-local and retry a stalled message after expiry."""
        config = AstrBotConfig(
            provider_name="mock", rate_limit_count=1, rate_limit_seconds=2
        )
        await self.core.initialize(config)
        first, discarded, other, stalled = [
            WebMessageEvent(AstrBotMessage("/sid", "learner", session))
            for session in ("A", "A", "B", "A")
        ]
        with patch.object(rate_limit, "monotonic", side_effect=[10, 11, 11, 11, 12]):
            await self.core.scheduler.execute(first)
            await self.core.scheduler.execute(discarded)
            await self.core.scheduler.execute(other)
            config.rate_limit_strategy = "stall"
            with patch.object(rate_limit, "asyncio") as loop:
                loop.sleep = AsyncMock()
                await self.core.scheduler.execute(stalled)
                loop.sleep.assert_awaited_once_with(1)
        self.assertEqual(discarded.stage_trace, TOP_LEVEL[:4])
        self.assertTrue(discarded.is_stopped())
        for event in (first, other, stalled):
            self.assertEqual(
                event.stage_trace,
                TOP_LEVEL[:-2] + LISTENER + SENT_TAIL + TAIL,
            )
            self.assertEqual(len(event.updates), 1)

    async def test_unsupported_runtime_is_rejected(self) -> None:
        """旧版离线演示配置应明确报错，避免意外请求真实模型。"""
        with self.assertRaisesRegex(ValueError, "local"):
            AstrBotConfig(agent_runner_type="third-party-demo")

    async def test_session_serializes_turns_and_journal_is_replayable(self):
        """T1 无需消费事件即可完成回合，排队请求必须读到刚提交的历史。"""
        await self.core.initialize(AstrBotConfig(provider_name="mock"))
        ctx = self.core.scheduler.ctx
        runtime = ctx.agent_runtimes["astrbot"]
        session = await runtime.open_session(ORIGIN)
        self.assertIs(await runtime.open_session(ORIGIN), session)
        entered, release = asyncio.Event(), asyncio.Event()
        seen = []

        async def chat(messages, *, tools):
            seen.append([m.content for m in messages])
            if len(seen) == 1:
                entered.set()
                await release.wait()
            return LLMResponse("回答")

        ctx.provider.text_chat = chat
        first, second = [
            WebMessageEvent(AstrBotMessage(text, "learner", "A"))
            for text in ("一", "二")
        ]
        a = await session.run_turn(AgentInput(first))
        self.addAsyncCleanup(a.cancel)
        await asyncio.wait_for(entered.wait(), 2)
        b = await session.run_turn(AgentInput(second))
        self.addAsyncCleanup(b.cancel)
        await asyncio.sleep(0)
        self.assertEqual(seen, [["一"]])
        release.set()
        await asyncio.wait_for(asyncio.gather(a.result(), b.result()), 2)
        self.assertEqual(seen[1], ["一", "回答", "二"])
        events = [event async for event in a.events()]
        self.assertEqual(
            [type(event.payload) for event in events],
            [
                TurnStarted,
                TurnPrepared,
                RequestStarted,
                RequestFinished,
                MessageCompleted,
                OutputReady,
                TurnFinished,
            ],
        )
        self.assertEqual(events[-2].payload.target_umo, ORIGIN)
        self.assertEqual(events[-2].payload.content, events[-1].payload.result.content)
        self.assertEqual(events[2].payload.request_id, events[3].payload.request_id)
        self.assertEqual(events, [event async for event in a.events()])
        self.assertTrue(all(event.turn_id == a.id for event in events))

    async def test_reset_stops_inflight_model_before_history_commit(self):
        """同一会话的重置命令可以在模型等待期间执行，旧结果不会覆盖清空操作。"""
        await self.core.initialize(AstrBotConfig(provider_name="mock"))
        started = asyncio.Event()

        async def wait_for_cancel(messages, *, tools):
            started.set()
            await asyncio.Event().wait()

        self.core.scheduler.ctx.provider.text_chat = wait_for_cancel
        first = WebMessageEvent(AstrBotMessage("请求", "learner", "A"))
        reset = WebMessageEvent(AstrBotMessage("/reset", "learner", "A"))
        task = asyncio.create_task(self.core.scheduler.execute(first))
        try:
            await asyncio.wait_for(started.wait(), 2)
            await asyncio.wait_for(self.core.scheduler.execute(reset), 2)
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
            self.assertTrue(first.is_stopped())
            self.assertIn("已清空", reset.updates[0]["text"])
            self.assertEqual(self.core.conversation_manager.get_history(ORIGIN), [])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
