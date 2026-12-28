from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from .schemas import Event, ModelIn, ModelOut


@dataclass(frozen=True)
class FileContent:
    content: bytes | str
    media_type: str


class FileReader(Protocol):
    def read(self, file_id: str) -> FileContent: ...


@dataclass
class MemoryFileReader:
    files: dict[str, FileContent] = field(default_factory=dict)

    def read(self, file_id: str) -> FileContent:
        return self.files[file_id]


class ModelGateway(Protocol):
    def invoke(self, request: ModelIn) -> ModelOut: ...


class MockModelGateway:
    def invoke(self, request: ModelIn) -> ModelOut:
        return ModelOut(
            request_id="mock-local",
            model="extractive",
            mode="mock",
            content=request.evidence[0].quote if request.evidence else "",
            elapsed_ms=0,
        )


class EventSink(Protocol):
    def append_event(self, event: Event) -> None: ...


@dataclass
class MemoryEventSink:
    events: list[Event] = field(default_factory=list)

    def append_event(self, event: Event) -> None:
        self.events.append(event)


Vector = Mapping[str | int, float]


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> Sequence[Vector]:
        """One vector per text, in order. The last text is the query."""
        ...
