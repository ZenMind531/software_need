"""Synchronous A workflow. Only the command boundary commits a task snapshot."""

from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock
from uuid import uuid4

from pydantic import ValidationError

from .errors import KnowledgeError, stale, unavailable
from .events import Trace as StepEvent
from .local_clients import MockAnalysisClient, MockReviewClient
from .ports import AnalysisClient, EventSink, ReviewClient, TaskStore
from .rag_service import KnowledgeService, _valid_id
from .schemas import (
    Answer,
    Command,
    Draft,
    ExtractIn,
    IndexRequest,
    IndexResult,
    Query,
    Review,
    SearchResult,
    Step,
    Task,
)

_ALLOWED = {
    "ready": {"run", "step"},
    "needs_evidence": {"supplement"},
    "needs_answer": {"answer"},
    "needs_review": {"approve", "reject"},
    "failed": {"retry"},
}
_RECOVERABLE = {"index", "retrieve", "extract", "analyze", "plan"}


@dataclass
class _History:
    answers: dict[str, str] = field(default_factory=dict)
    retry_at: tuple[int, Step] | None = None


def _transition(task: Task, status: str, step: Step | None, pending: str | None = None) -> None:
    task.state.status = status
    task.state.next_step = step
    task.state.pending = pending
    task.state.issue_id = None


def _guard(task: Task, command: Command, rid: str) -> None:
    state = task.state
    if state.revision != command.revision:
        raise stale(rid)
    if state.status == "running":
        raise KnowledgeError(409, "TASK_RUNNING", "任务执行中，请读取最新快照", rid)
    if state.status == "complete":
        raise KnowledgeError(
            409, "TASK_COMPLETE", "任务已结束，请通过 /tasks/{task_id}/changes 发起变更", rid
        )
    if command.action not in _ALLOWED[state.status]:
        raise KnowledgeError(409, "INVALID_STATE", "当前状态不允许该命令", rid)
    if state.status == "ready":
        if state.next_step in (None, "review"):
            raise KnowledgeError(
                409, "INVALID_STATE", "没有可自动执行的步骤，审核须由人工提交", rid
            )
        if command.action == "step" and command.step != state.next_step:
            raise KnowledgeError(400, "STEP_MISMATCH", "请求步骤与任务下一步不一致", rid, "step")


def _evidence_ids(task: Task) -> list[str]:
    return [e.evidence_id for e in task.search.evidence] if task.search else []


def _checked_draft(raw: Draft | dict, task: Task) -> Draft:
    # Re-validate even a model returned by an in-process tool: its lists may have mutated.
    draft = Draft.model_validate(raw.to_dict() if isinstance(raw, Draft) else raw)
    ids = set(_evidence_ids(task))
    if draft.task_id != task.state.task_id:
        raise ValueError("任务编号不一致")
    if any(r.confirmed or not set(r.evidence_ids) <= ids for r in draft.requirements):
        raise ValueError("需求已被提前批准或包含无效证据")
    if any(not set(i.evidence_ids) <= ids for i in draft.issues):
        raise ValueError("问题包含无效证据")
    if len({i.issue_id for i in draft.issues}) != len(draft.issues):
        raise ValueError("问题编号重复")
    return draft


class AgentService:
    def __init__(
        self,
        task_store: TaskStore,
        knowledge_service: KnowledgeService,
        analysis_client: AnalysisClient | None = None,
        review_client: ReviewClient | None = None,
        *,
        event_sink: EventSink | None = None,
        event_id_factory: Callable[[], str] | None = None,
    ):
        self.task_store = task_store
        self.knowledge = knowledge_service
        self.analysis = analysis_client if analysis_client is not None else MockAnalysisClient()
        self.review_client = (
            review_client if review_client is not None else MockReviewClient(task_store)
        )
        self.event_sink = event_sink if event_sink is not None else knowledge_service.event_sink
        self._event_id = event_id_factory or (lambda: uuid4().hex)
        self._history: dict[str, _History] = {}
        self._active: set[str] = set()
        self._lock = Lock()

    @staticmethod
    def _snapshot(
        call: Callable[[], Task],
        task_id: str,
        rid: str,
        dependency: str,
        revision: int | None = None,
    ) -> Task:
        try:
            raw = call()
            task = Task.model_validate(raw.to_dict() if isinstance(raw, Task) else raw)
            if task.state.task_id != task_id or (
                revision is not None and task.state.revision != revision
            ):
                raise ValueError("快照编号或修订号不一致")
            if task.release and task.release.task_id != task_id:
                raise ValueError("版本不属于此任务")
            return task
        except KnowledgeError as exc:
            if exc.status_code != 503:
                err = exc.error
                raise KnowledgeError(
                    exc.status_code, err.code, err.message, rid, err.field
                ) from None
        except Exception:
            pass
        raise unavailable(rid, dependency)

    def handle_command(
        self,
        task_id: str,
        payload: Command | dict,
        *,
        request_id: str | None = None,
        event_id: str | None = None,
    ) -> Task:
        rid = uuid4().hex if request_id is None else request_id
        if not _valid_id(rid):
            raise KnowledgeError(422, "INVALID_FIELD", "请求编号不合法", uuid4().hex, "request_id")
        if not _valid_id(task_id):
            raise KnowledgeError(422, "INVALID_FIELD", "任务编号不合法", rid, "task_id")
        if event_id is not None and not _valid_id(event_id):
            raise KnowledgeError(422, "INVALID_FIELD", "事件编号不合法", rid, "event_id")
        # Avoid duplicate tool calls before the final compare-and-save. Other tasks
        # proceed independently. The store's revision check still guards other workers.
        with self._lock:
            if task_id in self._active:
                raise KnowledgeError(409, "TASK_RUNNING", "任务执行中，请读取最新快照", rid)
            self._active.add(task_id)
        try:
            return self._execute(task_id, payload, rid, event_id)
        finally:
            with self._lock:
                self._active.remove(task_id)

    def _execute(
        self, task_id: str, payload: Command | dict, rid: str, event_id: str | None
    ) -> Task:
        task = self._snapshot(lambda: self.task_store.load(task_id), task_id, rid, "任务服务")
        try:
            command = Command.model_validate(
                payload.to_dict() if isinstance(payload, Command) else payload
            )
        except ValidationError as exc:
            loc = exc.errors(include_input=False)[0]["loc"]
            raise KnowledgeError(
                422, "INVALID_FIELD", "命令字段不符合契约", rid, ".".join(map(str, loc)) or "body"
            ) from None
        _guard(task, command, rid)
        previous = self._history.get(task_id, _History())
        history = _History(previous.answers.copy(), previous.retry_at)
        if task.draft:
            for issue in task.draft.issues:
                if issue.answer:
                    history.answers.setdefault(issue.issue_id, issue.answer)
        action = command.action
        if action == "retry" and (
            task.state.next_step not in _RECOVERABLE
            or history.retry_at != (command.revision, task.state.next_step)
        ):
            raise KnowledgeError(409, "NOT_RETRYABLE", "该失败点不可重试", rid)

        while True:
            step = {
                "approve": "review",
                "reject": "review",
                "supplement": "index",
                "answer": "analyze",
            }.get(action, task.state.next_step)
            if not step or (step == "review" and action not in ("approve", "reject")):
                raise KnowledgeError(409, "INVALID_STATE", "步骤不可自动执行", rid)
            trace = StepEvent(
                task_id,
                rid,
                step,
                inputs={"action": action, "revision": command.revision},
                evidence_ids=_evidence_ids(task),
                branch=action,
            )
            eid = event_id or self._event_id()
            event_id = None
            try:
                if action in ("approve", "reject"):
                    result = self._review(task_id, command, trace)
                else:
                    if action in ("step", "run"):
                        self._advance(task, trace, history)
                    else:
                        self._resume(task, command, trace, history)
                    trace.outputs["status"] = task.state.status
                    if action == "run" and task.state.status == "ready" and step != "verify":
                        continue
                    result = self._snapshot(
                        lambda: self.task_store.save(task, expected_revision=command.revision),
                        task_id,
                        rid,
                        "任务服务",
                        command.revision + 1,
                    )
                trace.outputs.update(status=result.state.status, revision=result.state.revision)
                if result.state.status == "complete":
                    self._history.pop(task_id, None)
                else:
                    self._history[task_id] = history
                return result
            except KnowledgeError as exc:
                trace.outputs = {
                    "error": "UNAVAILABLE" if exc.status_code == 503 else "COMMAND_ERROR",
                    "status_code": exc.status_code,
                }
                raise
            finally:
                trace.emit(self.event_sink, eid)

    def _review(self, task_id: str, command: Command, trace: StepEvent) -> Task:
        payload = Review(
            revision=command.revision,
            reviewer=command.reviewer,
            decision=command.action,
            **({"reason": command.text} if command.action == "reject" else {}),
        )
        if isinstance(self.review_client, MockReviewClient):
            trace.outputs["mode"] = "mock"
        return self._snapshot(
            lambda: self.review_client.review(task_id, payload),
            task_id,
            trace.request_id,
            "审核服务",
            command.revision + 1,
        )

    @staticmethod
    def _resume(task: Task, cmd: Command, trace: StepEvent, history: _History) -> None:
        trace.tool = f"agent.{cmd.action}"
        rid = trace.request_id
        if cmd.action == "retry":
            history.retry_at = None
            _transition(task, "ready", task.state.next_step)
        elif cmd.action == "supplement":
            new = cmd.source
            for pos, old in enumerate(task.input.sources):
                if old.source_id != new.source_id:
                    continue
                if (old.version, old.text, old.file_id) == (new.version, new.text, new.file_id):
                    raise KnowledgeError(
                        400, "DUPLICATE_SOURCE", "资料版本和内容未变化", rid, "source"
                    )
                task.input.sources[pos] = new
                break
            else:
                task.input.sources.append(new)
            task.search = task.draft = None
            _transition(task, "ready", "index")
        else:
            if task.state.issue_id and task.state.issue_id != cmd.issue_id:
                raise KnowledgeError(400, "ISSUE_MISMATCH", "请回答当前待澄清问题", rid, "issue_id")
            issues = task.draft.issues if task.draft else []
            issue = next(
                (i for i in issues if i.issue_id == cmd.issue_id and i.status == "open"), None
            )
            if issue is None:
                raise KnowledgeError(404, "ISSUE_NOT_FOUND", "未找到待回答的问题", rid, "issue_id")
            issue.answer = cmd.text
            history.answers[issue.issue_id] = cmd.text
            _transition(task, "ready", "extract")

    def _advance(self, task: Task, trace: StepEvent, history: _History) -> None:
        step = trace.step
        if step == "ingest":
            ids = [s.source_id for s in task.input.sources]
            trace.inputs["sources"] = len(ids)
            if not ids or len(ids) != len(set(ids)):
                raise KnowledgeError(
                    400,
                    "DUPLICATE_SOURCE",
                    "资料不能为空且编号必须唯一",
                    trace.request_id,
                    "sources",
                )
            _transition(task, "ready", "index")
            return
        if step == "verify":
            self._verify(task, trace)
            return
        try:
            if step in ("index", "retrieve"):
                with trace.capture_knowledge():
                    self._rag(task, trace)
            else:
                self._analyze(task, trace, history.answers)
        except KnowledgeError as exc:
            if exc.status_code != 503:
                raise
            self._fail(task, trace, history, exc.error.retryable is True)
        except (TimeoutError, ConnectionError):
            self._fail(task, trace, history, True)
        except Exception:
            self._fail(task, trace, history, False)
        if task.state.status.startswith("needs_"):
            trace.paused = True
            trace.branch = task.state.status

    @staticmethod
    def _fail(task: Task, trace: StepEvent, history: _History, retryable: bool) -> None:
        history.retry_at = (task.state.revision + 1, trace.step) if retryable else None
        trace.branch = "retryable" if retryable else "not_retryable"
        trace.outputs = {
            "error": "UNAVAILABLE" if retryable else "INVALID_TOOL_RESULT",
            "retryable": retryable,
        }
        pending = (
            "依赖暂不可用，可重试当前步骤"
            if retryable
            else "工具执行失败或返回无效数据，请检查后人工处理"
        )
        _transition(task, "failed", trace.step, pending)

    def _rag(self, task: Task, trace: StepEvent) -> None:
        tid = task.state.task_id
        if trace.step == "index":
            raw = self.knowledge.index(
                IndexRequest(task_id=tid, sources=task.input.sources).model_copy(deep=True),
                request_id=trace.request_id,
            )
            result = IndexResult.model_validate(
                raw.to_dict() if isinstance(raw, IndexResult) else raw
            )
            task.index_id = result.index_id
            task.search = task.draft = None
            if not result.indexed:
                _transition(task, "needs_evidence", "index", "资料未能解析入库，请补充有效资料")
            else:
                _transition(task, "ready", "retrieve")
        else:
            if not task.index_id:
                raise KnowledgeError(409, "INVALID_STATE", "任务尚未建库", trace.request_id)
            raw = self.knowledge.search(
                Query(task_id=tid, index_id=task.index_id, question=task.input.question),
                request_id=trace.request_id,
            )
            result = SearchResult.model_validate(
                raw.to_dict() if isinstance(raw, SearchResult) else raw
            )
            if result.missing or not result.evidence:
                result = SearchResult(
                    missing=True, evidence=[], follow_up=result.follow_up or "请补充相关原文证据"
                )
                _transition(task, "needs_evidence", "retrieve", result.follow_up)
            else:
                _transition(task, "ready", "extract")
            task.search = result
            trace.evidence_ids = _evidence_ids(task)

    def _analyze(self, task: Task, trace: StepEvent, answers: dict[str, str]) -> None:
        if not task.search or task.search.missing or not task.search.evidence:
            _transition(task, "needs_evidence", "retrieve", "请补充相关原文证据")
            return
        if isinstance(self.analysis, MockAnalysisClient):
            trace.outputs["mode"] = "mock"
        if trace.step == "extract":
            payload = ExtractIn(
                task_id=task.state.task_id,
                question=task.input.question,
                evidence=task.search.evidence,
            )
            if answers:
                payload.answers = [Answer(issue_id=k, text=v) for k, v in answers.items()]
            trace.inputs["answers"] = len(answers)
            raw = self.analysis.extract(payload.model_copy(deep=True))
        else:
            if not task.draft:
                raise KnowledgeError(409, "INVALID_STATE", "尚未生成草稿", trace.request_id)
            tool = self.analysis.analyze if trace.step == "analyze" else self.analysis.plan
            raw = tool(task.draft.model_copy(deep=True))
        draft = _checked_draft(raw, task)
        task.draft = draft
        trace.outputs.update(requirements=len(draft.requirements), issues=len(draft.issues))
        first = next((i for i in draft.issues if i.status == "open"), None)
        if trace.step == "extract":
            _transition(task, "ready", "analyze")
        elif first:
            _transition(task, "needs_answer", "analyze", first.question)
            task.state.issue_id = first.issue_id
        elif trace.step == "analyze":
            _transition(task, "ready", "plan")
        else:
            _transition(task, "needs_review", "review", "规划完成，等待人工审核批准")

    @staticmethod
    def _verify(task: Task, trace: StepEvent) -> None:
        if task.release is None:
            raise KnowledgeError(409, "INVALID_STATE", "尚未生成批准版本", trace.request_id)
        verdicts = [t.verdict for t in task.release.traces]
        trace.outputs.update({v: verdicts.count(v) for v in ("passed", "failed", "pending")})
        task.state.version = task.release.version
        if "pending" in verdicts:
            trace.paused, trace.branch = True, "pending_tests"
            _transition(task, "ready", "verify", "存在待执行的测试用例，等待测试结果回填")
        else:
            trace.branch = "complete"
            pending = "存在失败用例，请通过变更流程处理" if "failed" in verdicts else None
            _transition(task, "complete", None, pending)
