import re
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Self, TypeVar
from uuid import uuid4

from pydantic import ValidationError

from .chunker import split
from .errors import KnowledgeError, unavailable
from .events import Trace
from .parser import Decoder, parse
from .ports import Embedder, EventSink, FileReader, MemoryEventSink, MemoryFileReader, ModelGateway
from .retriever import DEFAULT_THRESHOLD, TfidfEmbedder, retrieve
from .schemas import Evidence, IndexRequest, IndexResult, ModelIn, ModelOut, Query, SearchResult
from .store import DEFAULT_PATH, Material, SQLiteStore

Request = TypeVar("Request", IndexRequest, Query)


def _local_id() -> str:
    return uuid4().hex


def _valid_id(value: object) -> bool:
    return isinstance(value, str) and 1 <= len(value) <= 128


def _validate(schema: type[Request], payload: Request | dict, request_id: str) -> Request:
    try:
        # In-process callers can mutate a previously validated model or its lists.
        if isinstance(payload, schema):
            payload = payload.to_dict()
        return schema.model_validate(payload)
    except ValidationError as exc:
        issue = exc.errors(include_input=False)[0]
        field = ".".join(map(str, issue["loc"])) or "body"
        raise KnowledgeError(
            422, "INVALID_FIELD", "请求字段不符合契约", request_id, field
        ) from None


def _check_sources(request: IndexRequest, request_id: str) -> None:
    seen = set()
    withdrawn = set(request.withdraw_ids or [])
    for source in request.sources:
        if source.source_id in seen:
            raise KnowledgeError(400, "DUPLICATE_SOURCE", "资料编号重复", request_id, "sources")
        if source.source_id in withdrawn:
            raise KnowledgeError(
                400, "SOURCE_CONFLICT", "不能同时更新和撤回同一资料", request_id, "withdraw_ids"
            )
        seen.add(source.source_id)


class KnowledgeService:
    def __init__(
        self,
        db_path: str | Path = DEFAULT_PATH,
        *,
        file_reader: FileReader | None = None,
        decoders: Mapping[str, Decoder] | None = None,
        model_gateway: ModelGateway | None = None,
        embedder: Embedder | None = None,
        event_sink: EventSink | None = None,
        task_exists: Callable[[str], bool] | None = None,
        threshold: float = DEFAULT_THRESHOLD,
    ):
        if not 0 < threshold <= 1:
            raise ValueError("threshold 必须在 (0, 1] 内")
        self.threshold = threshold
        self.reader = file_reader if file_reader is not None else MemoryFileReader()
        self.decoders = dict(decoders or {})
        self.gateway = model_gateway
        self.embedder = embedder if embedder is not None else TfidfEmbedder()
        self.event_sink = event_sink if event_sink is not None else MemoryEventSink()
        self.task_exists = task_exists
        try:
            self.store = SQLiteStore(db_path)
        except (sqlite3.Error, OSError):
            raise unavailable(_local_id(), "知识库") from None

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args) -> None:
        self.close()

    @contextmanager
    def _operation(
        self,
        schema: type[Request],
        payload: Request | dict,
        request_id: str | None,
        event_id: str | None,
    ) -> Iterator[tuple[Request, Trace]]:
        step = "index" if schema is IndexRequest else "retrieve"
        if request_id is not None and not _valid_id(request_id):
            raise KnowledgeError(422, "INVALID_FIELD", "请求编号不合法", _local_id(), "request_id")
        request_id = request_id or _local_id()
        if event_id is not None and not _valid_id(event_id):
            raise KnowledgeError(422, "INVALID_FIELD", "事件编号不合法", request_id, "event_id")
        try:
            request = _validate(schema, payload, request_id)
        except KnowledgeError as exc:
            task_id = (
                payload.get("task_id")
                if isinstance(payload, dict)
                else getattr(payload, "task_id", None)
            )
            if _valid_id(task_id):
                trace = Trace(task_id, request_id, step, outputs={"error": exc.error.code})
                trace.emit(self.event_sink, event_id or _local_id())
            raise
        task_id = request.task_id
        trace = Trace(task_id, request_id, step)
        try:
            if self.task_exists is not None:
                try:
                    exists = self.task_exists(task_id)
                except Exception:
                    raise unavailable(request_id, "任务服务") from None
                if not exists:
                    raise KnowledgeError(404, "TASK_NOT_FOUND", "任务不存在", request_id, "task_id")
            yield request, trace
        except sqlite3.Error:
            trace.outputs = {"error": "UNAVAILABLE"}
            raise unavailable(request_id, "知识库") from None
        except KnowledgeError as exc:
            trace.outputs = {"error": exc.error.code}
            raise
        except Exception:
            trace.outputs = {"error": "INTERNAL_ERROR"}
            raise
        finally:
            trace.emit(self.event_sink, event_id or _local_id())

    def index(
        self,
        payload: IndexRequest | dict,
        *,
        request_id: str | None = None,
        event_id: str | None = None,
    ) -> IndexResult:
        with self._operation(IndexRequest, payload, request_id, event_id) as (request, trace):
            withdraw = request.withdraw_ids or []
            trace.inputs = {"sources": len(request.sources), "withdraw_ids": len(withdraw)}
            _check_sources(request, trace.request_id)
            materials, failed = [], []
            for source in request.sources:
                document = parse(source, self.reader, self.decoders, request_id=trace.request_id)
                if document is None:
                    failed.append(source.source_id)
                    continue
                materials.append(
                    Material(
                        source.source_id,
                        source.version,
                        document.text,
                        split(document, source.locator),
                    )
                )
            index_id, trace.evidence_ids = self.store.update(request.task_id, materials, withdraw)
            result = IndexResult(index_id=index_id, indexed=len(materials), failed_ids=failed)
            trace.outputs = {"index_id": index_id, "indexed": result.indexed, "failed": len(failed)}
            trace.branch = "partial" if failed else "indexed"
            return result

    def search(
        self,
        payload: Query | dict,
        *,
        request_id: str | None = None,
        event_id: str | None = None,
    ) -> SearchResult:
        with self._operation(Query, payload, request_id, event_id) as (query, trace):
            trace.inputs = {"top_k": query.top_k, "question_length": len(query.question)}
            records = self.store.snapshot(query.task_id, query.index_id, trace.request_id)
            try:
                hits = retrieve(records, query, self.embedder, self.threshold)
            except Exception:
                raise unavailable(trace.request_id, "检索向量服务") from None
            trace.evidence_ids = [hit.evidence_id for hit in hits]
            trace.outputs = {"missing": not hits, "matches": len(hits)}
            if not hits:
                trace.branch = "missing"
                subject = query.question.strip()[:80] or "待确认的业务规则"
                return SearchResult(
                    missing=True,
                    evidence=[],
                    follow_up=f"缺少能回答「{subject}」的依据，请补充注明版本和原文位置的业务规则、访谈纪要或样表。",
                )
            if self.gateway is None:
                return SearchResult(missing=False, evidence=hits)
            answer = self._answer(query, hits, trace)
            return SearchResult(missing=False, evidence=hits, answer=answer)

    def _answer(self, query: Query, hits: list[Evidence], trace: Trace) -> str:
        request = ModelIn(
            task_id=query.task_id,
            agent="A",
            prompt="仅从证据中逐字摘录可回答问题的完整原句，不添加推论。问题：" + query.question,
            evidence=[hit.model_copy() for hit in hits],
        )
        try:
            response = ModelOut.model_validate(self.gateway.invoke(request))
        except Exception:
            raise unavailable(trace.request_id, "模型网关") from None
        trace.model = response.model
        trace.branch = response.mode
        trace.outputs["model_elapsed_ms"] = response.elapsed_ms
        # A free-form model response is untrusted. Fall back to the best original passage.
        answer = response.content.strip()
        for hit in hits:
            # Substrings alone are unsafe: “可复用” is also part of “不可复用”.
            sentences = re.split(r"(?<=[。！？!?；;])|\r?\n", hit.quote)
            if answer and (
                answer == hit.quote.strip()
                or any(answer == sentence.strip() for sentence in sentences)
            ):
                return answer
        trace.outputs["extractive_fallback"] = True
        return hits[0].quote
