"""Only log operational summaries. Free text, file contents and credentials stay out."""

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic

from .ports import EventSink
from .schemas import Event, Step

_TOOLS = {
    "ingest": "agent.ingest",
    "index": "knowledge.index",
    "retrieve": "knowledge.search",
    "extract": "requirements.extract",
    "analyze": "requirements.analyze",
    "plan": "requirements.plan",
    "review": "tasks.review",
    "verify": "agent.verify",
}
_parent: ContextVar["Trace | None"] = ContextVar("rag_parent", default=None)

_SENSITIVE = re.compile(
    r"api[-_ ]?key|token|password|passwd|secret|authorization|bearer\s|(?<![a-z0-9])sk-|"
    r"[\w.+-]+@[\w.-]+|1[3-9](?:[ -]?\d){9}",
    re.IGNORECASE,
)


def _safe(value: str) -> str:
    return "[REDACTED]" if _SENSITIVE.search(value) else value


@dataclass
class Trace:
    task_id: str
    request_id: str
    step: Step
    started: float = field(default_factory=monotonic)
    inputs: dict = field(default_factory=dict)
    outputs: dict = field(default_factory=dict)
    evidence_ids: list[str] = field(default_factory=list)
    branch: str = "offline"
    model: str | None = None
    tool: str | None = None
    paused: bool = False

    @contextmanager
    def capture_knowledge(self) -> Iterator[None]:
        """Fold a nested RAG call into the step event without swapping shared sinks."""
        token = _parent.set(self)
        try:
            yield
        finally:
            _parent.reset(token)

    def emit(self, sink: EventSink, event_id: str) -> None:
        parent = _parent.get()
        if (
            parent is not None
            and parent is not self
            and self.step in ("index", "retrieve")
            and (parent.task_id, parent.request_id, parent.step)
            == (self.task_id, self.request_id, self.step)
        ):
            parent.inputs.update(self.inputs)
            parent.outputs.update(self.outputs)
            parent.evidence_ids = self.evidence_ids
            parent.branch, parent.model = self.branch, self.model
            return
        try:
            sink.append_event(
                Event(
                    event_id=_safe(event_id),
                    task_id=_safe(self.task_id),
                    request_id=_safe(self.request_id),
                    step=self.step,
                    tool=self.tool or _TOOLS[self.step],
                    at=datetime.now(UTC).isoformat(),
                    elapsed_ms=int((monotonic() - self.started) * 1000),
                    status="error"
                    if "error" in self.outputs
                    else ("paused" if self.paused else "ok"),
                    input=self.inputs,
                    output=self.outputs,
                    evidence_ids=[_safe(value) for value in self.evidence_ids],
                    branch=self.branch,
                    agent="A",
                    **({"model": _safe(self.model)} if self.model else {}),
                )
            )
        except Exception:
            # The index transaction may already be committed. Never signal a failed write here.
            logging.getLogger(__name__).warning("A 模块事件写入失败")
