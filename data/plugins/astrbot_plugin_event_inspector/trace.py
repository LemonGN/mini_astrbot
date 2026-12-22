"""One event's immutable snapshots and monotonic, relative execution intervals."""

import asyncio
import hashlib
import json
import time
import traceback
import uuid
from itertools import islice

from astrbot_mini.core.agent.events import (
    RequestFinished,
    RequestStarted,
    ToolFinished,
    ToolRejected,
    ToolStarted,
)
from astrbot_mini.core.provider.entities import ProviderRequest

from .execution import Execution
from .snapshots import clean, event_state, freeze


class Trace:
    def __init__(self, event, mode):
        self.epoch = time.perf_counter_ns()
        self.started = time.time()
        self.id = uuid.uuid4().hex
        self.event = event
        self.mode = mode
        sender = getattr(event.message_obj, "sender", None)
        self.info = {
            "schema": 2,
            "id": self.id,
            "time": self.started,
            "mode": mode,
            "trace": event.trace.trace_id,
            "user": clean(str(getattr(sender, "user_id", "") or ""), 160),
            "nickname": clean(event.get_sender_name() or "", 80),
            "group": clean(str(event.get_group_id() or ""), 160),
            "platform": clean(str(event.get_platform_id()), 128),
            "session": clean(str(event.get_session_id()), 160),
            "message": clean(
                event.message_str or event.get_message_outline() or "", 300
            ),
        }
        self.spans = []
        self.pool = ["<已达到单事件快照上限>"]
        self.hashes = {}
        self.bytes = 0
        self.limited = False
        self.finished = False
        self.snapshot_us = 0
        self.requests = {}
        self.steps = {}
        self.operations = {}
        self.execution = Execution(self)
        self.counts = {"tool": 0, "llm": 0}
        self.root = self.begin(None, "event", "AstrMessageEvent", start=0)

    def now(self):
        return (time.perf_counter_ns() - self.epoch) // 1000

    def save(self, value):
        """Intern already detached JSON values within this trace."""
        if self.mode == "basic":
            return None
        raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        digest = hashlib.sha256(raw).digest()
        if digest in self.hashes:
            return self.hashes[digest]
        if self.bytes + len(raw) > 1_500_000:
            self.limited = True
            return 0
        self.bytes += len(raw)
        ref = len(self.pool)
        self.pool.append(value)
        self.hashes[digest] = ref
        return ref

    def snapshot(self):
        if self.mode != "basic":
            # Field serialization can dwarf short functions. Leave it out of
            # the caller's solid bar without changing wall-clock timestamps.
            clock = self.execution
            task = asyncio.current_task() if clock.executing else None
            caller = clock.executing.get(task)
            if caller is not None:
                clock.switch(task, None)
            started = self.now()
            try:
                return self.save(event_state(self.event))
            except Exception:
                self.limited = True
            finally:
                self.snapshot_us += self.now() - started
                if caller is not None:
                    clock.switch(task, caller)
        return None

    def begin(self, parent, kind, name, *, start=None, args=None, **attrs):
        if self.finished or len(self.spans) >= 600:
            self.limited = True
            return None
        span = {
            "id": len(self.spans),
            "parent": parent,
            "name": clean(name, 200),
            "kind": kind,
            "start": start,
            "end": None,
            "state": "running",
            **attrs,
            "active": [],
            "waits": [],
            "pauses": [],
            "outputs": [],
            "before": self.snapshot(),
            "after": None,
        }
        if args and self.mode != "basic":
            span["args"] = self.save(freeze(args))
        if start is None:
            span["start"] = self.now()
        if parent is not None:
            self.execution.attach(span, parent)
        if name == "Context.llm_generate":
            self.counts["llm"] += 1
        if name == "AgentRequestSubStage.process":
            request = self.event.get_extra("provider_request")
            trigger = self.requests.pop(id(request), None)
            if trigger is not None:
                span["trigger"] = trigger
                self.execution.link(
                    self.spans[trigger],
                    span,
                    "request",
                    self.spans[trigger].get("requestAt"),
                )
            span["route"] = "Handler" if trigger is not None else "默认请求"
        self.spans.append(span)
        return span

    def output(self, span, value, kind):
        if self.finished:
            return
        if (
            isinstance(value, ProviderRequest)
            and span["kind"] == "handler"
            and not span.get("hook")
        ):
            self.requests[id(value)] = span["id"]
            span["requestAt"] = span["end"] or self.now()
        if self.mode == "basic":
            return
        if len(span["outputs"]) >= 100:
            self.limited = True
            return
        span["outputs"].append(
            {
                "at": span["end"] if kind == "return" else self.now(),
                "op": kind,
                "type": type(value).__name__,
                "value": self.save(freeze(value)),
            }
        )

    def pause(self, span, value):
        if self.finished:
            return
        span["yields"] = span.get("yields", 0) + 1
        light = span["kind"] in ("runner", "step", "helper", "producer", "llm", "tool")
        if not self.execution.remaining or len(span["pauses"]) >= (
            4096 if light else 100
        ):
            self.limited = True
            return
        if not light and (span["kind"] == "handler" or value is not None):
            self.output(span, value, "yield")
        point = {"start": self.now(), "end": None}
        if not light:
            point["before"] = self.snapshot()
        span["pauses"].append(point)
        return point

    def resume(self, point):
        if point and point["end"] is None and not self.finished:
            point.update(end=self.now())
            if "before" in point:
                point["after"] = self.snapshot()

    def checkpoint(self, runner_span, runner, label):
        if self.mode != "full" or self.finished:
            return
        messages = runner.run_context.messages
        if len(messages) > 512:
            self.limited = True
        runner_span.setdefault("checkpoints", []).append(
            {
                "label": label,
                "at": self.now(),
                "messages": [
                    self.save(freeze(m)) for m in islice(reversed(messages), 512)
                ][::-1],
                "omitted": max(0, len(messages) - 512),
            }
        )

    def payload(self, step, value):
        """Correlate runtime events by invocation ID, including retries."""
        if self.finished:
            return
        if isinstance(value, (RequestStarted, RequestFinished)):
            key = (step["id"], value.request_id)
            kind = "llm"
        elif isinstance(value, (ToolStarted, ToolFinished, ToolRejected)):
            key = (
                (step["id"], value.execution_id)
                if not isinstance(value, ToolRejected)
                else None
            )
            kind = "tool"
        else:
            return
        if isinstance(value, (RequestStarted, ToolStarted, ToolRejected)):
            label = value.model if kind == "llm" else value.name
            if sum(self.counts.values()) >= 600:
                self.limited = True
                return
            self.counts[kind] += 1
            at = self.now()
            rejected = isinstance(value, ToolRejected)
            operation = {
                "name": clean(str(label), 200),
                "kind": kind,
                "start": at,
                "args": self.save(freeze(value)) if self.mode != "basic" else None,
                "outputs": [],
                "end": at if rejected else None,
                "state": "rejected" if rejected else "running",
            }
            step.setdefault("operations", []).append(operation)
            if not rejected:
                self.operations[key] = operation
        elif operation := self.operations.pop(key, None):
            self.output(operation, value, "result")
            status = getattr(value.status, "value", value.status)
            operation.update(
                end=self.now(),
                state={"failed": "error", "cancelled": "cancelled"}.get(status, "ok"),
            )

    def end(self, span, exc=None, state="ok"):
        if self.finished or span is None or span["end"] is not None:
            return
        # An async-for consumer can return without another anext (notably
        # present_turn on TurnFinished). End observation at that boundary.
        # The application still owns aclose and cleanup of the real iterator.
        suspended = self.execution.suspended.pop(span["id"], None)
        if suspended is not None:
            self.end(self.spans[suspended], state="closed")
        span["end"] = self.now()
        for intervals in (span["active"], span["waits"]):
            if intervals and intervals[-1][1] is None:
                intervals[-1][1] = span["end"]
        if span["pauses"] and span["pauses"][-1]["end"] is None:
            span["pauses"][-1]["end"] = span["end"]
        for operation in span.get("operations", ()):
            if operation["end"] is None:
                operation.update(end=span["end"], state="closed")
        if isinstance(exc, (asyncio.CancelledError, GeneratorExit)):
            state = "cancelled" if isinstance(exc, asyncio.CancelledError) else "closed"
        elif exc is not None:
            state = "error"
            span["error"] = clean(
                "".join(traceback.format_exception(exc, limit=8)), 4000
            )
        elif (
            state == "ok"
            and self.event.is_stopped()
            and span["kind"] in ("stage", "pipeline", "event")
        ):
            state = "stopped"
        span.update(state=state, after=self.snapshot())
        if span["kind"] == "stage" and span["name"] == "ProcessStage.process":
            span["decision"] = {
                "is_at_or_wake_command": self.event.is_at_or_wake_command,
                "_has_send_oper": self.event._has_send_oper,
                "call_llm": self.event.call_llm,
                "is_stopped": self.event.is_stopped(),
            }

    def finish(self, exc=None, state="ok"):
        for span in reversed(self.spans[1:]):
            if span["end"] is None:
                self.end(span, state="closed" if state == "ok" else state)
        self.end(self.root, exc, state)
        self.finished = True
        self.event = None
        self.hashes.clear()
        self.execution.published.clear()
        self.execution.latest_message.clear()
        self.execution.executing.clear()
        self.execution.delivering.clear()

    def summary(self):
        state = self.root["state"]
        if self.finished and any(s["state"] == "error" for s in self.spans):
            state = "error"
        handlers = list(
            dict.fromkeys(s["name"] for s in self.spans if s["kind"] == "handler")
        )
        return {
            **self.info,
            "duration": self.root["end"] if self.finished else self.now(),
            "state": state,
            "limited": self.limited,
            "snapshotUs": self.snapshot_us,
            "handlers": handlers[:30],
            "plugins": list(
                dict.fromkeys(s["plugin"] for s in self.spans if s.get("plugin"))
            )[:30],
            "hooks": list(
                dict.fromkeys(
                    s["hook"]
                    for s in self.spans
                    if s.get("hook") and s["kind"] == "handler"
                )
            ),
            "llm": self.counts["llm"],
            "tools": self.counts["tool"],
        }

    def export(self):
        return {
            "info": self.summary(),
            "spans": self.spans,
            "pool": self.pool,
            "links": self.execution.links,
        }
