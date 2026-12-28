"""Public API for ReqMind's in-process knowledge tools."""

from .errors import KnowledgeError
from .ports import (
    Embedder,
    EventSink,
    FileContent,
    FileReader,
    MemoryEventSink,
    MemoryFileReader,
    MockModelGateway,
    ModelGateway,
)
from .rag_service import KnowledgeService
from .retriever import TfidfEmbedder
from .schemas import (
    Answer,
    Error,
    Event,
    Evidence,
    ExtractIn,
    IndexRequest,
    IndexResult,
    ModelIn,
    ModelOut,
    Query,
    SearchResult,
    Source,
)


def handlers(service: KnowledgeService) -> dict:
    """POST handlers relative to B's /api/v1 prefix."""
    return {"/knowledge/index": service.index, "/knowledge/search": service.search}


__all__ = [
    "Answer",
    "Embedder",
    "Error",
    "Event",
    "EventSink",
    "Evidence",
    "ExtractIn",
    "FileContent",
    "FileReader",
    "IndexRequest",
    "IndexResult",
    "KnowledgeError",
    "KnowledgeService",
    "MemoryEventSink",
    "MemoryFileReader",
    "MockModelGateway",
    "ModelGateway",
    "ModelIn",
    "ModelOut",
    "Query",
    "SearchResult",
    "Source",
    "TfidfEmbedder",
    "handlers",
]
