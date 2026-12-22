"""【第四次调整】消息任务提交回合，回合任务独立执行，读取者按自己的进度读取日志。"""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from ..platform.astr_message_event import AstrMessageEvent
from .events import (
    OutputReady,
    RuntimeErrorInfo,
    RuntimeEvent,
    RuntimeEventPayload,
    TurnFinished,
    TurnResult,
    TurnStarted,
    TurnStatus,
)

logger = logging.getLogger(__name__)


@dataclass
class AgentInput:
    """一次回合的输入。会话可复用，触发事件只属于这一次输入。"""

    event: AstrMessageEvent


class AgentTurn:
    """持有一次执行的任务和可重复读取的事件日志。"""

    def __init__(self, session: AgentSession, input: AgentInput) -> None:
        self.id = uuid4().hex
        self.session = session
        self.input = input
        self._task: asyncio.Task[TurnResult]
        self._events: list[RuntimeEvent] = []
        self._changed = asyncio.Event()

    @property
    def done(self) -> bool:
        """回合是否已完成收尾。"""
        return self._task.done()

    def emit(self, payload: RuntimeEventPayload) -> None:
        """追加一条独立的事件快照并唤醒读取者。

        Args:
            payload: 本轮的运行事件内容。

        Raises:
            RuntimeError: 回合已经发布了结束事件。
        """
        if self._events and isinstance(self._events[-1].payload, TurnFinished):
            raise RuntimeError("回合已经结束。")
        self._events.append(
            RuntimeEvent(
                event_id=uuid4().hex,
                turn_id=self.id,
                created_at=datetime.now(timezone.utc),
                payload=deepcopy(payload),
            )
        )
        self._changed.set()

    async def events(self) -> AsyncGenerator[RuntimeEvent, None]:
        """从头读取日志，读到末尾时等待新事件。

        Yields:
            独立的事件副本，直到本轮结束。
        """
        position = 0
        while True:
            self._changed.clear()
            while position < len(self._events):
                event = self._events[position]
                position += 1
                yield deepcopy(event)
                if isinstance(event.payload, TurnFinished):
                    return
            await self._changed.wait()

    async def result(self) -> TurnResult:
        """独立等待最终结果，取消单个等待者时保留回合任务。

        Returns:
            回合结束状态与最终回复。
        """
        try:
            return await asyncio.shield(self._task)
        except asyncio.CancelledError:
            if self._task.cancelled():
                return TurnResult(TurnStatus.CANCELLED, reason="cancelled")
            raise

    async def cancel(self) -> None:
        """主动取消未结束的回合，并等待其单步任务完成清理。"""
        if not self.done:
            self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)


class AgentSession(ABC):
    """为同一会话安排回合任务。锁覆盖请求准备、模型和工具循环、历史提交。"""

    def __init__(self, umo: str) -> None:
        self.umo = umo
        self._execution_lock = asyncio.Lock()
        self._turns: set[AgentTurn] = set()

    async def run_turn(self, input: AgentInput) -> AgentTurn:
        """在消息任务 T1 中创建回合任务 T2，立即交回读取入口。

        Args:
            input: 本轮的消息输入。

        Returns:
            已调度的回合，可读取事件或直接等待结果。

        Raises:
            ValueError: 输入事件属于其他会话。
        """
        if input.event.unified_msg_origin != self.umo:
            raise ValueError("输入事件与会话不匹配。")
        input.event.record_stage("AgentSession.run_turn")
        turn = AgentTurn(self, input)
        self._turns.add(turn)

        async def execute() -> TurnResult:
            """在会话内串行执行，结束时通知所有读取者。"""
            result = TurnResult(TurnStatus.CANCELLED, reason="cancelled")
            try:
                async with self._execution_lock:
                    turn.emit(TurnStarted())
                    if not input.event.is_stopped():
                        result = await self.execute_turn(turn)
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.exception("[agent] 回合执行失败。")
                result = TurnResult(
                    TurnStatus.FAILED,
                    reason="error",
                    error=RuntimeErrorInfo(
                        "execution_failed", str(exc) or type(exc).__name__
                    ),
                )
            finally:
                # 该通知描述最终结果。展示层已经读取 MessageCompleted，不会重复发送正文。
                if result.status == TurnStatus.COMPLETED and result.content:
                    turn.emit(OutputReady(self.umo, "reply", result.content))
                turn.emit(TurnFinished(result))
                self._turns.discard(turn)
            return result

        def completed(task: asyncio.Task[TurnResult]) -> None:
            """若协程在首次执行前就被取消，仍要发布终止事件。"""
            if task.cancelled() and turn in self._turns:
                self._turns.discard(turn)
                turn.emit(
                    TurnFinished(TurnResult(TurnStatus.CANCELLED, reason="cancelled"))
                )

        turn._task = asyncio.create_task(
            execute(), name="NativeAgentSession.execute_turn"
        )
        turn._task.add_done_callback(completed)
        return turn

    @abstractmethod
    async def execute_turn(self, turn: AgentTurn) -> TurnResult:
        """执行已经取得会话锁的回合并返回最终结果。"""
