"""Verify stage execution, short circuits, and Agent routing from real events."""

import unittest
from unittest.mock import AsyncMock, patch

from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot_mini.core.pipeline.rate_limit_check import stage as rate_limit
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
from astrbot_mini.core.platform.sources.web.web_event import WebMessageEvent
from astrbot_mini.core.star.filter import CommandFilter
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
        tail = TOP_LEVEL[-2:]
        self.assertEqual(
            event.stage_trace,
            TOP_LEVEL[:-2]
            + ["StarRequestSubStage"]
            + tail
            + (["AgentRequestSubStage", "InternalAgentSubStage"] + tail) * 2,
        )
        self.assertEqual(len(event.updates), 3)
        self.assertIsNone(event.get_result())
        self.assertIsNone(event.get_extra("provider_request"))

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
                TOP_LEVEL[:-2] + ["StarRequestSubStage"] + TOP_LEVEL[-2:],
            )
            self.assertEqual(len(event.updates), 1)

    async def test_third_party_demo_runs_without_local_provider(self) -> None:
        """Exercise the alternate route with normalized input and no local history."""
        await self.core.initialize(AstrBotConfig(agent_runner_type="third-party-demo"))
        event = WebMessageEvent(AstrBotMessage("hello\r\nworld\r!", "learner", "A"))
        await self.core.scheduler.execute(event)
        self.assertEqual(
            event.stage_trace,
            TOP_LEVEL[:-2]
            + ["AgentRequestSubStage", "ThirdPartyAgentSubStage"]
            + TOP_LEVEL[-2:],
        )
        self.assertEqual(
            event.updates[0]["text"], "[MiniAstrBot] 第三方 Agent 演示：hello\nworld\n!"
        )
        self.assertIsNone(self.core.provider_manager.provider)
        self.assertEqual(self.core.conversation_manager.get_history(ORIGIN), [])
