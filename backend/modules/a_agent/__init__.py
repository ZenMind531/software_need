"""Public API for ReqMind's in-process knowledge tools and workflow."""

from .agent_service import AgentService
from .errors import KnowledgeError
from .local_clients import MemoryTaskStore, MockAnalysisClient, MockReviewClient
from .ports import (
    AnalysisClient,
    Embedder,
    EventSink,
    FileContent,
    FileReader,
    MemoryEventSink,
    MemoryFileReader,
    MockModelGateway,
    ModelGateway,
    ReviewClient,
    TaskStore,
)
from .rag_service import KnowledgeService
from .retriever import TfidfEmbedder
from .schemas import (
    Answer,
    Command,
    Draft,
    Error,
    Event,
    Evidence,
    ExtractIn,
    IndexRequest,
    IndexResult,
    Issue,
    ModelIn,
    ModelOut,
    Quality,
    Query,
    Release,
    Requirement,
    Review,
    SearchResult,
    Source,
    Task,
    TaskCreate,
    TaskState,
    Trace,
)


def handlers(service: KnowledgeService, agent: AgentService | None = None) -> dict:
    """POST handlers relative to B's /api/v1 prefix."""
    routes = {"/knowledge/index": service.index, "/knowledge/search": service.search}
    if agent is not None:
        routes["/tasks/{task_id}/commands"] = agent.handle_command
    return routes


__all__ = [
    "AgentService",
    "AnalysisClient",
    "Command",
    "Draft",
    "Issue",
    "MemoryTaskStore",
    "MockAnalysisClient",
    "MockReviewClient",
    "Quality",
    "Release",
    "Requirement",
    "Review",
    "ReviewClient",
    "Task",
    "TaskCreate",
    "TaskState",
    "TaskStore",
    "Trace",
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
