"""Offline B/C/D adapters. No production task or release tables are touched."""

from datetime import UTC, datetime
from threading import RLock
from uuid import uuid4

from .errors import KnowledgeError, stale
from .ports import TaskStore
from .schemas import (
    Draft,
    ExtractIn,
    Issue,
    Release,
    Requirement,
    Review,
    Task,
    TaskCreate,
    TaskState,
    Trace,
)


class MemoryTaskStore:
    def __init__(self):
        self._tasks: dict[str, Task] = {}
        self._lock = RLock()

    def create(self, task: Task | dict) -> Task:
        snapshot = Task.model_validate(task.to_dict() if isinstance(task, Task) else task)
        key = snapshot.state.task_id
        with self._lock:
            if key in self._tasks:
                raise KnowledgeError(409, "TASK_EXISTS", "任务已存在", uuid4().hex)
            self._tasks[key] = snapshot.model_copy(deep=True)
        return snapshot

    def create_task(self, task_id: str, payload: TaskCreate | dict) -> Task:
        return self.create(
            Task(
                state=TaskState(task_id=task_id, revision=0, status="ready", next_step="ingest"),
                input=TaskCreate.model_validate(payload),
            )
        )

    def load(self, task_id: str) -> Task:
        with self._lock:
            if task_id not in self._tasks:
                raise KnowledgeError(404, "TASK_NOT_FOUND", "任务不存在", uuid4().hex, "task_id")
            return self._tasks[task_id].model_copy(deep=True)

    def save(self, task: Task, expected_revision: int) -> Task:
        with self._lock:
            key = task.state.task_id
            if self.load(key).state.revision != expected_revision:
                raise stale(uuid4().hex)
            updated = Task.model_validate(task.to_dict())
            updated.state.revision = expected_revision + 1
            self._tasks[key] = updated
            return updated.model_copy(deep=True)


class MockAnalysisClient:
    """Deterministic teaching scenario. Other inputs use literal evidence only."""

    def extract(self, payload: ExtractIn) -> Draft:
        evidence = payload.evidence[0]
        quote = evidence.quote
        example = (
            "颜色图" in quote
            and "主图" in quote
            and any(neg in quote for neg in ("不得", "不能", "不可", "禁止"))
        )
        item = Requirement(
            requirement_id="FR-01",
            type="FR",
            role="商品运营",
            description="排除已用作主图的候选图" if example else quote,
            evidence_ids=[evidence.evidence_id],
            acceptance="图甲已作主图，只有图乙可用时选图乙。移除乙后提示缺图。"
            if example
            else quote,
            confirmed=False,
        )
        issues = []
        for answer in payload.answers or []:
            if answer.issue_id == "I01":
                item.interpretation = answer.text
                issues.append(self._issue(item, answer.text))
        return Draft(task_id=payload.task_id, requirements=[item], issues=issues)

    @staticmethod
    def _issue(item: Requirement, answer: str | None = None) -> Issue:
        return Issue(
            issue_id="I01",
            kind="ambiguity",
            question="“下面”指什么？",
            evidence_ids=item.evidence_ids,
            requirement_ids=[item.requirement_id],
            status="resolved" if answer else "open",
            **({"answer": answer} if answer else {}),
        )

    def analyze(self, payload: Draft) -> Draft:
        draft = payload.model_copy(deep=True)
        if not draft.issues and draft.requirements:
            item = draft.requirements[0]
            if item.description == "排除已用作主图的候选图":
                draft.issues.append(self._issue(item))
        return draft

    def plan(self, payload: Draft) -> Draft:
        draft = payload.model_copy(deep=True)
        for item in draft.requirements:
            item.priority = "must"
            item.rationale = (
                "明确排重规则" if "主图" in item.description else "落实原文中的验收要求"
            )
        return draft


class MockReviewClient:
    """D owns the only write for approve and reject."""

    def __init__(self, task_store: TaskStore):
        self.store = task_store

    def review(self, task_id: str, payload: Review) -> Task:
        task = self.store.load(task_id).model_copy(deep=True)
        state = task.state
        if state.revision != payload.revision:
            raise stale(uuid4().hex)
        if state.status != "needs_review":
            raise KnowledgeError(409, "INVALID_STATE", "任务未进入审核", uuid4().hex)
        if payload.decision == "reject":
            state.status, state.next_step = "ready", "plan"
            state.pending = payload.reason
        else:
            self._approve(task, payload)
        return self.store.save(task, expected_revision=payload.revision)

    @staticmethod
    def _approve(task: Task, payload: Review) -> None:
        draft = task.draft
        evidence = (
            {e.evidence_id for e in task.search.evidence}
            if task.search and not task.search.missing
            else set()
        )
        if (
            not draft
            or draft.task_id != task.state.task_id
            or not draft.requirements
            or any(issue.status == "open" for issue in draft.issues)
            or any(
                not req.evidence_ids or not set(req.evidence_ids) <= evidence
                for req in draft.requirements
            )
        ):
            raise KnowledgeError(409, "INVALID_STATE", "需求缺少来源或仍有未决问题", uuid4().hex)
        traces = []
        for number, item in enumerate(draft.requirements, 1):
            test_id = f"TC{number:02d}"
            item.confirmed = True
            item.test_ids = [test_id]
            traces.append(
                Trace(
                    requirement_id=item.requirement_id,
                    evidence_ids=item.evidence_ids,
                    test_id=test_id,
                    expected=item.acceptance,
                    verdict="pending",
                )
            )
        task.release = Release(
            task_id=draft.task_id,
            version="v1",
            reviewer=payload.reviewer,
            approved_at=datetime.now(UTC).isoformat(),
            requirements=[r.model_copy(deep=True) for r in draft.requirements],
            traces=traces,
        )
        task.state = TaskState(
            task_id=draft.task_id,
            revision=payload.revision,
            status="ready",
            next_step="verify",
            version="v1",
        )
