"""Per-event task timing and relationships. No global task factory or profiler."""

import asyncio
import types
from weakref import WeakKeyDictionary

from astrbot_mini.core.agent.events import MessageCompleted, TextDelta, TurnFinished


class Execution:
    def __init__(self, trace):
        self.trace = trace
        self.tasks = WeakKeyDictionary()
        self.created = WeakKeyDictionary()
        self.next_task = 0
        self.executing = {}
        self.suspended = {}
        self.links = []
        self.published = {}
        self.latest_message = {}
        self.delivering = {}
        self.remaining = 24000

    def attach(self, span, caller):
        """Attach an entered function to its task or the event root.

        Args:
            span: Newly allocated function span.
            caller: Inherited context, possibly from the creating task.
        """
        task = asyncio.current_task()
        if task not in self.tasks:
            self.next_task += 1
            self.tasks[task] = self.next_task
        span["task"] = self.tasks[task]
        if task not in self.executing:
            span.update(parent=0, taskRoot=True)
            if caller:
                creator = self.trace.spans[caller]
                span["creator"] = caller
                created = self.created.get(task)
                if created is not None:
                    span["created"] = created
                self.link(creator, span, "task", created)
            return

        # While iterating a generator, only a downstream dispatch inherits
        # the paused yield chain. Ordinary calls keep their actual caller.
        if span["name"] in (
            "PipelineScheduler._process_stages",
            "AgentRequestSubStage.process",
        ):
            while caller in self.suspended:
                caller = self.suspended[caller]
                owner = self.trace.spans[caller]
                if owner["kind"] == "handler" or owner["name"] in (
                    "ProcessStage.process",
                    "StarRequestSubStage.process",
                    "InternalAgentSubStage.process",
                    "ThirdPartyAgentSubStage.process",
                ):
                    span["yieldIndex"] = owner.get("yields")
                    span["yieldOwner"] = owner["id"]
            span["parent"] = caller
        if span["name"] in ("ResultDecorateStage.process", "RespondStage.process"):
            parent = self.trace.spans[span["parent"]]
            if parent.get("yieldIndex"):
                span["yieldIndex"] = parent["yieldIndex"]
                span["yieldOwner"] = parent["yieldOwner"]
            if not self.trace.event.get_result():
                span["empty"] = True
            if span["name"] == "RespondStage.process":
                while parent["id"]:
                    if output := self.delivering.get(parent["id"]):
                        source, at, label = output
                        self.link(source, span, "output", at, label)
                        break
                    parent = self.trace.spans[parent["parent"]]

    def link(self, source, target, kind, at=None, label=None, received=None):
        if len(self.links) >= 1200:
            self.trace.limited = True
            return
        self.links.append(
            {
                "source": source["id"],
                "target": target["id"],
                "kind": kind,
                "at": at if at is not None else source["end"] or target["start"],
                "received": received or max(target["start"], at or 0),
                **({"label": label} if label else {}),
            }
        )

    def publish(self, source, turn, payload):
        """Follow a runner output through the per-turn replay journal.

        Args:
            source: Function which published the event.
            turn: Current AgentTurn.
            payload: The payload before the journal's defensive copy.
        """
        if not isinstance(payload, (MessageCompleted, TextDelta, TurnFinished)):
            return
        if len(self.published) >= 4096:
            self.trace.limited = True
            return
        if isinstance(payload, TurnFinished):
            # Buffered presentation releases the accumulated text at TurnFinished.
            # Its publisher has already left execute_turn, so the inherited scope
            # would incorrectly point back to the task creator.
            if output := self.latest_message.pop(turn.id, None):
                self.published[turn._events[-1].event_id] = output
            return
        while source["id"] in self.suspended:
            source = self.trace.spans[self.suspended[source["id"]]]
        output = (source, self.trace.now(), type(payload).__name__)
        self.published[turn._events[-1].event_id] = output
        if isinstance(payload, MessageCompleted):
            self.latest_message[turn.id] = output

    def consume(self, span, event):
        output = self.published.get(event.event_id)
        if not output:
            return
        self.delivering[span["id"]] = output
        parent = self.trace.spans[span["parent"]]
        while parent["id"]:
            if parent["name"] == "RespondStage.process":
                # Streaming delivery starts before the first model token.
                source, at, label = output
                if not any(
                    link["kind"] == "output"
                    and link["source"] == source["id"]
                    and link["target"] == parent["id"]
                    for link in self.links
                ):
                    self.link(source, parent, "output", at, label, self.trace.now())
                break
            parent = self.trace.spans[parent["parent"]]

    def switch(self, task, span):
        """Charge time only to the innermost executing function of this task.

        Args:
            task: Current asyncio task.
            span: Function being entered or resumed, or None on exit.
        """
        now = self.trace.now()
        previous = self.executing.pop(task, None)
        if self.trace.finished:
            return
        if previous is not None:
            active = previous["active"]
            if active and active[-1][1] is None:
                active[-1][1] = now
        if span is not None:
            self.executing[task] = span
            if self.remaining > 0:
                self.remaining -= 1
                span["active"].append([now, None])
            else:
                self.trace.limited = True

    @types.coroutine
    def drive(self, awaitable, task):
        """Forward the outer await protocol, including cancellation, unchanged.

        Only the outermost observed frame in a task needs this adapter. A yield
        here is an actual suspension to the event loop, unlike a generator
        value delivered synchronously to its consumer.

        Args:
            awaitable: Root coroutine or next iteration of an async generator.
            task: Task driving the awaitable.

        Returns:
            Original return value.
        """
        iterator = awaitable.__await__()
        try:
            pending = next(iterator)
            while True:
                span = self.executing.get(task)
                point = None
                if span is not None and self.remaining > 0 and not self.trace.finished:
                    self.switch(task, None)
                    point = [self.trace.now(), None]
                    span["waits"].append(point)
                try:
                    try:
                        value = yield pending
                    finally:
                        if point is not None and not self.trace.finished:
                            point[1] = self.trace.now()
                            self.switch(task, span)
                except GeneratorExit:
                    iterator.close()
                    raise
                except BaseException as exc:
                    pending = iterator.throw(exc)
                else:
                    pending = iterator.send(value)
        except StopIteration as result:
            return result.value
