"""Only log operational summaries. Free text, file contents and credentials stay out."""

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import Literal

from .ports import EventSink
from .schemas import Event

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
    step: Literal["index", "retrieve"]
    started: float = field(default_factory=monotonic)
    inputs: dict = field(default_factory=dict)
    outputs: dict = field(default_factory=dict)
    evidence_ids: list[str] = field(default_factory=list)
    branch: str = "offline"
    model: str | None = None

    def emit(self, sink: EventSink, event_id: str) -> None:
        try:
            sink.append_event(
                Event(
                    event_id=_safe(event_id),
                    task_id=_safe(self.task_id),
                    request_id=_safe(self.request_id),
                    step=self.step,
                    tool="knowledge.index" if self.step == "index" else "knowledge.search",
                    at=datetime.now(UTC).isoformat(),
                    elapsed_ms=int((monotonic() - self.started) * 1000),
                    status="error" if "error" in self.outputs else "ok",
                    input=self.inputs,
                    output=self.outputs,
                    evidence_ids=self.evidence_ids,
                    branch=self.branch,
                    agent="A",
                    **({"model": _safe(self.model)} if self.model else {}),
                )
            )
        except Exception:
            # The index transaction may already be committed. Never signal a failed write here.
            logging.getLogger(__name__).warning("A 模块事件写入失败")
