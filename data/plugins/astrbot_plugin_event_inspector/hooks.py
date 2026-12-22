"""Reversible instrumentation for the Mini AstrBot pipeline and native sessions."""

import asyncio
import inspect
import logging
import sys
from contextvars import ContextVar
from functools import wraps

from astrbot_mini.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot_mini.core.agent.runtime import AgentSession, AgentTurn
from astrbot_mini.core.astr_agent_runtime import session as native_session
from astrbot_mini.core.astr_agent_runtime.main_session import MainAgentSession
from astrbot_mini.core.astr_agent_runtime.session import NativeAgentSession
from astrbot_mini.core.event_bus import EventBus
from astrbot_mini.core.pipeline.process_stage.method import star_request
from astrbot_mini.core.pipeline.process_stage.method.agent_request import (
    AgentRequestSubStage,
)
from astrbot_mini.core.pipeline.process_stage.method.agent_sub_stages import internal
from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
from astrbot_mini.core.pipeline.stage import registered_stages
from astrbot_mini.core.star.star_handler import EventType
from astrbot_mini.core.star.star_manager import PluginManager

from .snapshots import clean, freeze
from .trace import Trace

logger = logging.getLogger(__name__)


def observe(fn, *args, **kwargs):
    """Keep probe failures outside the observed application's control flow."""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        logger.warning(
            "Event inspector skipped %s (%s)", fn.__name__, type(exc).__name__
        )
        return None


class Inspector:
    def __init__(self, queue, store, handlers):
        self.handlers = handlers
        self.queue = queue
        self.store = store
        self.enabled = False
        self.mode = "full"
        self.running = {}
        self.patches = []
        self.scope = ContextVar("event_inspector", default=None)
        self.skipped = 0
        self.adapters = set()

    def _replace(self, owner, name, replacement):
        old = vars(owner).get(name)
        self.patches.append((owner, name, old, replacement))
        setattr(owner, name, replacement)

    def _restore(self):
        for owner, name, old, replacement in reversed(self.patches):
            if vars(owner).get(name) is replacement:
                if old is None:
                    delattr(owner, name)
                else:
                    setattr(owner, name, old)
        self.patches.clear()
        self.adapters.clear()

    def configure(self, enabled, mode):
        if enabled and not self.patches:
            try:
                self._install()
            except Exception:
                self._restore()
                raise
        self.enabled = enabled
        self.mode = mode
        if not enabled and not self.running:
            self._restore()

    def close(self, *, discard=False):
        self.enabled = False
        for trace in list(self.running.values()):
            if discard:
                trace.finished = True
                trace.event = None
            else:
                self._finish(trace, state="cancelled")
        self.running.clear()
        self._restore()

    def _start(self, event):
        if not self.enabled:
            return
        if len(self.running) >= 24:
            self.skipped += 1
            return
        trace = Trace(event, self.mode)
        self.running[id(event)] = trace
        cls = type(event)
        if cls not in self.adapters:
            self.adapters.add(cls)
            self._method(cls, "send", "send")

    def _finish(self, trace, exc=None, state="ok"):
        if trace.finished:
            return
        self.running.pop(id(trace.event), None)
        observe(trace.finish, exc, state)
        observe(self.store.enqueue, trace)
        if not self.enabled and not self.running:
            self._restore()

    def _install(self):
        """Observe this adapter's queue, including a get() already awaiting a message."""
        pop = self.queue.get_nowait

        @wraps(pop)
        def dequeue():
            event = pop()
            if (
                self.enabled
                and event is not None
                and sys._getframe(1).f_code is asyncio.Queue.get.__code__
            ):
                observe(self._start, event)
            return event

        self._replace(self.queue, "get_nowait", dequeue)
        # 消息任务可能在首次执行前被取消。总线完成回调仍能从任务表中找到原事件。
        done = EventBus._on_task_done

        @wraps(done)
        def on_done(bus, task):
            event = bus._pending_tasks.get(task)
            if trace := self.running.get(id(event)):
                observe(
                    self._finish,
                    trace,
                    state="cancelled" if task.cancelled() else "error",
                )
            return done(bus, task)

        self._replace(EventBus, "_on_task_done", on_done)
        execute = PipelineScheduler.execute

        @wraps(execute)
        async def pipeline(scheduler, event, *args, **kwargs):
            trace = self.running.get(id(event))
            if not trace or "dispatched" in trace.root:
                return await execute(scheduler, event, *args, **kwargs)
            trace.root["dispatched"] = trace.now()
            span = observe(trace.begin, 0, "pipeline", "PipelineScheduler.execute")
            error = None
            try:
                return await self._timed(
                    execute(scheduler, event, *args, **kwargs), trace, span
                )
            except BaseException as exc:
                error = exc
                raise
            finally:
                observe(trace.end, span, error)
                observe(self._finish, trace, error)

        self._replace(PipelineScheduler, "execute", pipeline)
        for stage in [
            *registered_stages,
            star_request.StarRequestSubStage,
            AgentRequestSubStage,
            internal.InternalAgentSubStage,
        ]:
            self._method(stage, "process", "stage")
        for owner, method, kind in [
            (PipelineScheduler, "_process_stages", "helper"),
            (star_request, "call_handler", "helper"),
            (PluginManager, "call_event", "helper"),
            (AgentSession, "run_turn", "turn"),
            (NativeAgentSession, "execute_turn", "turn"),
            (MainAgentSession, "_prepare_turn", "turn"),
            (NativeAgentSession, "_finish_turn", "turn"),
            (AgentTurn, "events", "helper"),
            (AgentTurn, "result", "helper"),
            (internal, "present_turn", "helper"),
            (native_session, "execute_native_loop", "helper"),
            (ToolLoopAgentRunner, "step_until_done", "runner"),
            (ToolLoopAgentRunner, "step", "step"),
            (ToolLoopAgentRunner, "_native_step", "producer"),
            (ToolLoopAgentRunner, "_recorded_responses", "llm"),
            (ToolLoopAgentRunner, "_recorded_tool_results", "tool"),
        ]:
            self._method(owner, method, kind)
        for metadata in self.handlers:
            if metadata.event_type is not EventType.OnAstrBotLoadedEvent:
                self._handler(metadata)

        emit = AgentTurn.emit

        @wraps(emit)
        def publish(turn, payload):
            result = emit(turn, payload)
            current = self._current()
            if current and current[0].event is turn.input.event:
                trace, parent = current
                observe(trace.execution.publish, trace.spans[parent], turn, payload)
            return result

        self._replace(AgentTurn, "emit", publish)

    def _current(self):
        scope = self.scope.get()
        if scope is not None:
            trace = self.running.get(scope[0])
            if trace and trace.id == scope[2] and scope[1] < len(trace.spans):
                return trace, scope[1]
        return None

    async def _timed(self, awaited, trace, span):
        if span is None or trace.finished or span["end"] is not None:
            return await awaited
        token = self.scope.set((id(trace.event), span["id"], trace.id))
        clock = trace.execution
        task = asyncio.current_task()
        previous = clock.executing.get(task)
        try:
            clock.switch(task, span)
            if previous is None:
                return await clock.drive(awaited, task)
            return await awaited
        finally:
            clock.switch(task, previous)
            self.scope.reset(token)

    def _method(self, owner, method, kind):
        """Wrap one real pipeline entry without modifying the runner's shared state.

        Args:
            owner: Defining class or module.
            method: Attribute to restore after the last in-flight trace.
            kind: Node type used by the execution tree.
        """
        original = getattr(owner, method)
        name = method if inspect.ismodule(owner) else f"{owner.__name__}.{method}"

        @wraps(original)
        def wrapped(*positional, **kwargs):
            result = original(*positional, **kwargs)
            current = self._current()
            if not current:
                return result
            trace, _ = current
            instance = positional[0] if positional else kwargs.get("self")
            args = positional[1:]
            fields = {"helper": kind == "helper"}
            if kind == "stage" or method == "_process_stages":
                if (args[0] if args else kwargs.get("event")) is not trace.event:
                    return result
                if method == "_process_stages":
                    fields["args"] = {
                        "from_stage": args[1]
                        if len(args) > 1
                        else kwargs.get("from_stage", 0)
                    }
            elif kind == "send":
                if instance is not trace.event or type(instance) is not owner:
                    return result
                fields["args"] = {"args": args, "kwargs": kwargs}
            elif kind == "turn":
                turn = args[0] if args else kwargs.get("turn", kwargs.get("input"))
                if (
                    getattr(getattr(turn, "input", turn), "event", None)
                    is not trace.event
                ):
                    return result
                if method == "execute_turn":
                    fields["turnId"] = turn.id
            elif method == "call_handler":
                fields["args"] = {"handler": args[0], "kwargs": kwargs}
            elif method == "call_event":
                fields["args"] = {"hook": args[0].name}
            elif owner is ToolLoopAgentRunner:
                # 新版执行器直接持有本轮的运行上下文。
                if (
                    getattr(instance.run_context.context, "event", None)
                    is not trace.event
                ):
                    return result
                if kind == "runner":
                    fields["args"] = {
                        "max_step": args[0] if args else kwargs.get("max_step")
                    }
                elif kind == "tool":
                    tool = args[0] if args else kwargs["tool"]
                    fields["args"] = {
                        "name": tool.name,
                        "id": args[1] if len(args) > 1 else kwargs["call_id"],
                        "arguments": args[2] if len(args) > 2 else kwargs["arguments"],
                    }
            return self._wrap(result, kind, name, instance=instance, **fields)

        if inspect.iscoroutinefunction(original) and hasattr(
            inspect, "markcoroutinefunction"
        ):
            inspect.markcoroutinefunction(wrapped)
        self._replace(owner, method, wrapped)

    def _handler(self, metadata):
        """Observe bound handlers and hooks through the Mini instance's registry.

        Args:
            metadata: A declaration used for both matching and dispatch.
        """
        original = metadata.handler
        plugin = getattr(original, "__self__", None)
        plugin_name = (
            getattr(plugin, "plugin_metadata", {}).get("name") or original.__module__
        )
        fields = {
            "plugin": plugin_name,
            "priority": freeze(metadata.extras_configs.get("priority", 0)),
        }
        if metadata.event_type is not EventType.AdapterMessageEvent:
            fields["hook"] = metadata.event_type.name

        @wraps(original)
        def invoke(event, *args, **kwargs):
            result = original(event, *args, **kwargs)
            current = self._current()
            if not current or current[0].event is not event:
                return result
            return self._wrap(
                result,
                "handler",
                original.__qualname__,
                args={"args": args, "kwargs": kwargs},
                **fields,
            )

        if inspect.iscoroutinefunction(original) and hasattr(
            inspect, "markcoroutinefunction"
        ):
            inspect.markcoroutinefunction(invoke)
        self._replace(metadata, "handler", invoke)

    def _wrap(self, result, kind, name, instance=None, **fields):
        # Defer allocation until the first await/anext, especially for streams
        # constructed in one stage and consumed in a different task.
        if inspect.isasyncgen(result):
            return self._generate(result, kind, name, instance, fields)
        if inspect.iscoroutine(result):
            return self._await(result, kind, name, fields)
        return result

    async def _await(self, coroutine, kind, name, fields):
        current = self._current()
        if current is None:
            return await coroutine
        trace, caller = current
        span = observe(trace.begin, caller, kind, name, **fields)
        if span is None:
            return await coroutine
        error = None
        try:
            result = await self._timed(coroutine, trace, span)
            if trace.finished:
                return result
            if name == "AgentSession.run_turn":
                task = getattr(result, "_task", None)
                if task is not None:
                    trace.execution.created[task] = trace.now()
                span["turnId"] = result.id
            if name == "NativeAgentSession.execute_turn":
                status = getattr(getattr(result, "status", None), "value", None)
                if status in ("failed", "cancelled"):
                    if result.error:
                        span["error"] = clean(result.error.message)
                    observe(
                        trace.end,
                        span,
                        state="error" if status == "failed" else "cancelled",
                    )
            observe(trace.end, span)
            if kind == "handler" or result is not None:
                observe(trace.output, span, result, "return")
            return result
        except BaseException as exc:
            error = exc
            raise
        finally:
            observe(trace.end, span, error)
            if kind == "handler" and not trace.finished and trace.mode != "basic":
                span["argsAfter"] = observe(trace.save, freeze(fields["args"]))

    async def _generate(self, generator, kind, name, instance, fields):
        current = self._current()
        span = None
        if current:
            trace, caller = current
            span = observe(trace.begin, caller, kind, name, **fields)
        if span is None:
            try:
                async for value in generator:
                    yield value
            finally:
                await generator.aclose()
            return
        clock = trace.execution
        if kind == "runner":
            observe(trace.checkpoint, span, instance, "初始")
        if kind == "step":
            parent = span["parent"]
            trace.steps[parent] = trace.steps.get(parent, 0) + 1
            span["round"] = trace.steps[parent]
        error = None
        try:
            while True:
                try:
                    value = await self._timed(anext(generator), trace, span)
                except StopAsyncIteration:
                    break
                if kind == "step":
                    observe(trace.payload, span, value)
                if name == "AgentTurn.events":
                    observe(clock.consume, span, value)
                point = observe(trace.pause, span, value)
                # Keep the logical edge separate from the context token. The
                # consuming scheduler runs outside the generator's active frame.
                if span["task"] == trace.spans[caller].get("task"):
                    clock.suspended[caller] = span["id"]
                try:
                    yield value
                finally:
                    if clock.suspended.get(caller) == span["id"]:
                        clock.suspended.pop(caller)
                    clock.delivering.pop(span["id"], None)
                    observe(trace.resume, point)
        except BaseException as exc:
            error = exc
            try:
                await self._timed(generator.aclose(), trace, span)
            except BaseException as close_exc:
                error = close_exc
                raise
            raise
        finally:
            observe(trace.end, span, error)
            if not trace.finished and kind == "step":
                parent = trace.spans[span["parent"]]
                if parent["kind"] == "runner":
                    observe(trace.checkpoint, parent, instance, f"Step {span['round']}")
            elif not trace.finished and kind == "runner":
                observe(trace.checkpoint, span, instance, "结束")
                span["reason"] = getattr(instance.run_context, "run_end_reason", None)
            elif not trace.finished and kind == "handler" and trace.mode != "basic":
                span["argsAfter"] = observe(trace.save, freeze(fields["args"]))
