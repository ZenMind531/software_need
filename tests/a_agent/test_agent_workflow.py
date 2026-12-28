from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import Mock

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker

from backend.modules import a_agent as a


@pytest.fixture(scope="module")
def validate():
    api = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / "contracts/openapi.yaml").read_text(encoding="utf-8")
    )

    def check(model):
        name = type(model).__name__
        schema = {"components": api["components"], "$ref": f"#/components/schemas/{name}"}
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(model.to_dict())

    return check


class Store(a.MemoryTaskStore):
    def __init__(self):
        super().__init__()
        self.writes = []

    def save(self, task, expected_revision):
        result = super().save(task, expected_revision)
        self.writes.append(expected_revision)
        return result


class Analysis(a.MockAnalysisClient):
    def __init__(self):
        self.inputs = []

    def extract(self, payload):
        self.inputs.append(payload.model_copy(deep=True))
        return super().extract(payload)


@pytest.fixture
def agent(service, example):
    store = Store()
    store.create(example("Task"))
    return a.AgentService(store, service, Analysis(), a.MockReviewClient(store))


def send(agent, action="run", **fields):
    revision = agent.task_store.load("T01").state.revision
    return agent.handle_command("T01", dict(action=action, revision=revision, **fields))


def review_ready(agent, example):
    agent.handle_command("T01", example("Command"))
    agent.handle_command("T01", example("Command.answer"))
    return send(agent)


def error_of(status, code, func, *args, **kwargs):
    with pytest.raises(a.KnowledgeError) as failure:
        func(*args, **kwargs)
    assert (failure.value.status_code, failure.value.error.code) == (status, code)
    return failure.value.error


@pytest.mark.parametrize("verdict", ["passed", "failed"])
def test_teaching_workflow(agent, example, verdict, validate):
    routes = a.handlers(agent.knowledge, agent)
    assert set(routes) == {"/knowledge/index", "/knowledge/search", "/tasks/{task_id}/commands"}
    command = routes["/tasks/{task_id}/commands"]
    store = agent.task_store
    first = command("T01", example("Command"), request_id="R01", event_id="E01")
    assert first.state.to_dict() == dict(
        task_id="T01",
        revision=1,
        status="needs_answer",
        next_step="analyze",
        pending="“下面”指什么？",
        issue_id="I01",
    )
    assert store.writes == [0]
    (initial,) = agent.analysis.inputs
    assert initial.evidence == first.search.evidence and "answers" not in initial.to_dict()
    assert initial.evidence[0].evidence_id == "EV01"
    assert first.draft.to_dict() == example("Draft")
    events = agent.event_sink.events
    assert [e.tool for e in events] == [
        "agent.ingest",
        "knowledge.index",
        "knowledge.search",
        "requirements.extract",
        "requirements.analyze",
    ]
    assert events[0].event_id == "E01" and all(e.request_id == "R01" for e in events)
    assert events[-1].status == "paused" and events[-1].branch == "needs_answer"
    answer = example("Command.answer")
    second = command("T01", a.Command(**answer))
    assert second.state.to_dict() == dict(
        task_id="T01", revision=2, status="ready", next_step="extract"
    )
    assert second.draft.issues[0].answer == answer["text"]
    assert len(agent.analysis.inputs) == 1
    planned = send(agent)
    assert planned.state.status == "needs_review" and planned.state.next_step == "review"
    assert planned.state.issue_id is None and planned.state.revision == 3
    assert planned.draft.issues[0].status == "resolved"
    assert agent.analysis.inputs[1].answers == [a.Answer(issue_id="I01", text=answer["text"])]
    assert agent.analysis.inputs[1].evidence == first.search.evidence
    req = planned.draft.requirements[0]
    assert req.priority == "must" and req.rationale and not req.confirmed
    assert planned.release is None and events[-1].branch == "needs_review"
    agent.review_client.review = Mock(wraps=agent.review_client.review)
    reviewed = command("T01", example("Command.approve"))
    agent.review_client.review.assert_called_once_with("T01", a.Review(**example("Review")))
    assert store.writes == [0, 1, 2, 3]
    assert reviewed.state.next_step == "verify" and reviewed.state.revision == 4
    assert reviewed.release.requirements[0].confirmed and reviewed.draft.requirements[0].confirmed
    assert reviewed.release.traces[0].to_dict() == example("Release")["traces"][0]
    waiting = send(agent)
    assert waiting.state.revision == 5 and waiting.state.next_step == "verify"
    assert waiting.state.pending == "存在待执行的测试用例，等待测试结果回填"
    assert events[-1].branch == "pending_tests" and events[-1].status == "paused"
    filled = waiting.model_copy(deep=True)
    filled.release.traces[0].verdict = verdict
    filled.release.traces[0].actual = "测试页回填"
    store.save(filled, expected_revision=5)  # D owns this write.
    final = send(agent, "step", step="verify")
    assert final.state.status == "complete" and final.state.version == "v1"
    assert "next_step" not in final.state.to_dict()
    assert final.state.revision == 7 and store.writes == list(range(7))
    assert events[-1].output["passed"] == int(verdict == "passed")
    assert events[-1].output["failed"] == int(verdict == "failed")
    if verdict == "failed":
        assert "失败" in final.state.pending and "变更" in final.state.pending
    else:
        assert "pending" not in final.state.to_dict()
    assert len({e.event_id for e in events}) == len(events)
    for model in [
        first,
        second,
        planned,
        reviewed,
        waiting,
        final,
        *agent.analysis.inputs,
        *events,
    ]:
        validate(model)


def test_step_only_and_mismatch(agent, example):
    store = agent.task_store
    error_of(400, "STEP_MISMATCH", send, agent, "step", step="retrieve")
    assert store.writes == []
    first = agent.handle_command("T01", example("Command.step"))
    assert first.state.next_step == "index"
    for step, nxt in [
        ("index", "retrieve"),
        ("retrieve", "extract"),
        ("extract", "analyze"),
        ("analyze", "analyze"),
    ]:
        task = send(agent, "step", step=step)
        assert task.state.next_step == nxt
    assert task.state.status == "needs_answer"
    send(agent, "answer", issue_id="I01", text="侧面图")
    for step, nxt in [("extract", "analyze"), ("analyze", "plan"), ("plan", "review")]:
        task = send(agent, "step", step=step)
        assert task.state.next_step == nxt
    assert task.state.status == "needs_review"
    assert store.writes == list(range(9))


@pytest.mark.parametrize("bad", ["无关的面料要求", "   "])
@pytest.mark.parametrize("replacement", [False, True])
def test_missing_then_supplement(agent, source, bad, replacement):
    store = agent.task_store
    original = store.load("T01")
    original.input.sources[0].text = bad
    store.save(original, 0)
    paused = send(agent)
    assert paused.state.status == "needs_evidence" and not agent.analysis.inputs
    if bad.strip():
        assert (
            paused.state.next_step == "retrieve" and paused.state.pending == paused.search.follow_up
        )
    else:
        assert paused.state.next_step == "index" and paused.search is None
        assert paused.state.pending == "资料未能解析入库，请补充有效资料"
    event = agent.event_sink.events[-1]
    assert event.status == "paused" and event.branch == "needs_evidence"
    error_of(400, "DUPLICATE_SOURCE", send, agent, "supplement", source=source(text=bad))
    assert store.load("T01") == paused
    extra = source(version="v2") if replacement else source("S02")
    resumed = send(agent, "supplement", source=extra)
    assert len(resumed.input.sources) == (1 if replacement else 2)
    assert resumed.state.next_step == "index" and resumed.state.status == "ready"
    assert resumed.state.pending is None and resumed.search is None and not agent.analysis.inputs
    assert send(agent).state.status == "needs_answer"
    assert agent.analysis.inputs[0].evidence[0].source_id == extra["source_id"]


@pytest.mark.parametrize("missing,empty", [(True, False), (False, True)])
def test_both_evidence_guards(agent, example, missing, empty):
    result = example("SearchResult")
    if empty:
        result["evidence"] = []
    agent.knowledge.search = Mock(return_value=a.SearchResult(**dict(result, missing=missing)))
    task = send(agent)
    assert task.state.status == "needs_evidence" and not agent.analysis.inputs
    assert task.search.missing and task.search.evidence == [] and task.search.answer is None
    assert agent.event_sink.events[-1].branch == "needs_evidence"


def test_reject_once_and_replan(agent, example):
    review_ready(agent, example)
    agent.review_client.review = Mock(wraps=agent.review_client.review)
    returned = send(agent, "reject", reviewer="D", text="请修订验收标准")
    agent.review_client.review.assert_called_once_with(
        "T01", a.Review(revision=3, decision="reject", reviewer="D", reason="请修订验收标准")
    )
    assert returned.state.status == "ready" and returned.state.next_step == "plan"
    assert returned.state.pending == "请修订验收标准" and returned.release is None
    assert agent.task_store.writes == [0, 1, 2, 3]
    assert send(agent).state.status == "needs_review"


@pytest.mark.parametrize("state,code", [("running", "TASK_RUNNING"), ("complete", "TASK_COMPLETE")])
def test_locked_states_all_commands(agent, state, code, source):
    store = agent.task_store
    snapshot = store.load("T01")
    snapshot.state.status = state
    saved = store.save(snapshot, 0)
    for action in ["step", "run", "answer", "approve", "reject", "retry", "supplement"]:
        error_of(
            409,
            code,
            send,
            agent,
            action,
            source=source(),
            step="ingest",
            reviewer="D",
            text="x",
            issue_id="I01",
        )
    assert store.load("T01") == saved and not agent.event_sink.events


def test_state_matrix_and_input_errors(agent, example):
    error_of(404, "TASK_NOT_FOUND", agent.handle_command, "T404", example("Command"))
    for payload in [{}, {"action": "step", "revision": 0}, {"revision": True, "action": "run"}]:
        error_of(422, "INVALID_FIELD", agent.handle_command, "T01", payload)
    for action in ["approve", "reject", "answer", "retry"]:
        error_of(409, "INVALID_STATE", send, agent, action, reviewer="D", text="x", issue_id="I01")
    paused = send(agent)
    error_of(409, "STALE_REVISION", agent.handle_command, "T01", example("Command"))
    error_of(409, "INVALID_STATE", send, agent)
    error_of(400, "ISSUE_MISMATCH", send, agent, "answer", text="x", issue_id="I02")
    assert agent.task_store.load("T01") == paused
    agent.handle_command("T01", example("Command.answer"))
    planned = send(agent)
    for action in ["run", "step", "retry"]:
        error_of(409, "INVALID_STATE", send, agent, action, step="review")
    assert agent.task_store.load("T01") == planned
    assert agent.task_store.writes == [0, 1, 2]


def test_missing_issue_and_invalid_verify(agent):
    paused = send(agent)
    paused.draft.issues.clear()
    agent.task_store.save(paused, 1)
    error_of(404, "ISSUE_NOT_FOUND", send, agent, "answer", issue_id="I01", text="x")
    paused.state.status = "ready"
    for rev, step in enumerate(["verify", "review"], 2):
        paused.state.next_step = step
        agent.task_store.save(paused, rev)
        error_of(409, "INVALID_STATE", send, agent)


def test_duplicate_ingest(agent):
    task = agent.task_store.load("T01")
    task.input.sources *= 2
    saved = agent.task_store.save(task, 0)
    error_of(400, "DUPLICATE_SOURCE", send, agent)
    assert agent.task_store.load("T01") == saved
    assert agent.event_sink.events[-1].status == "error"


@pytest.mark.parametrize(
    "state,allowed",
    [
        ("ready", {"step", "run"}),
        ("needs_evidence", {"supplement"}),
        ("needs_answer", {"answer"}),
        ("needs_review", {"approve", "reject"}),
        ("failed", {"retry"}),
    ],
)
def test_forbidden_actions_do_not_dispatch(agent, source, state, allowed):
    store = agent.task_store
    task = store.load("T01")
    task.state.status = state
    saved = store.save(task, 0)
    for action in {"run", "step", "answer", "supplement", "retry", "approve", "reject"} - allowed:
        error_of(
            409,
            "INVALID_STATE",
            send,
            agent,
            action,
            step="ingest",
            source=source(),
            reviewer="D",
            text="x",
            issue_id="I01",
        )
    assert not agent.event_sink.events and not agent.analysis.inputs
    assert store.load("T01") == saved and store.writes == [0]


def test_mixed_verdicts_wait_for_last_result(agent, example, validate):
    review_ready(agent, example)
    approved = send(agent, "approve", reviewer="D")
    release = approved.release
    original = release.traces[0]
    release.traces.extend(
        [
            original.model_copy(update={"test_id": "TC02", "verdict": "failed", "actual": "不符"}),
            original.model_copy(update={"test_id": "TC03", "verdict": "passed", "actual": "通过"}),
        ]
    )
    release.requirements[0].test_ids.extend(["TC02", "TC03"])
    agent.task_store.save(approved, 4)
    waiting = send(agent)
    assert waiting.state.status == "ready" and waiting.state.next_step == "verify"
    summary = agent.event_sink.events[-1].output
    assert (summary["pending"], summary["failed"], summary["passed"]) == (1, 1, 1)
    waiting.release.traces[0].verdict = "passed"
    agent.task_store.save(waiting, 6)
    done = send(agent)
    assert done.state.status == "complete" and "失败" in done.state.pending
    summary = agent.event_sink.events[-1].output
    assert (summary["pending"], summary["failed"], summary["passed"]) == (0, 1, 2)
    validate(done)


def test_resume_hydrates_answers_from_task_snapshot(agent, example):
    send(agent)
    agent.handle_command("T01", example("Command.answer"))
    fresh = a.AgentService(agent.task_store, agent.knowledge, Analysis())
    assert send(fresh).state.status == "needs_review"
    assert fresh.analysis.inputs[0].answers[0].text == example("Command.answer")["text"]


def test_memory_store_snapshot_isolation_and_cas(example):
    store = a.MemoryTaskStore()
    original = store.create_task("T01", example("TaskCreate"))
    original.input.sources.clear()
    assert store.load("T01").to_dict() == example("Task")
    error_of(409, "TASK_EXISTS", store.create, example("Task"))
    barrier = Barrier(2)

    def attempt(_):
        task = store.load("T01")
        barrier.wait(timeout=5)
        try:
            return store.save(task, 0).state.revision
        except a.KnowledgeError as exc:
            return exc.error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert set(pool.map(attempt, range(2))) == {1, "STALE_REVISION"}
    assert store.load("T01").state.revision == 1


@pytest.mark.parametrize("stage", ["index", "retrieve", "extract", "analyze", "plan"])
def test_retry_only_failed_step(agent, stage, example, monkeypatch):
    if stage == "plan":
        send(agent)
        agent.handle_command("T01", example("Command.answer"))
    revision = agent.task_store.load("T01").state.revision
    tool = agent.knowledge if stage in ("index", "retrieve") else agent.analysis
    method = "search" if stage == "retrieve" else stage
    with monkeypatch.context() as m:
        error = TimeoutError("private") if stage == "extract" else ConnectionError("private")
        if stage in ("analyze", "index"):
            error = a.KnowledgeError(503, "UPSTREAM", "private", "other", retryable=True)
        m.setattr(tool, method, Mock(side_effect=error))
        failed = send(agent)
    assert failed.state.status == "failed" and failed.state.next_step == stage
    assert failed.state.revision == revision + 1
    assert (failed.index_id is not None) == (stage != "index")
    assert (failed.search is not None) == (stage not in ("index", "retrieve"))
    assert (failed.draft is not None) == (stage in ("analyze", "plan"))
    event = agent.event_sink.events[-1]
    assert event.status == "error" and event.output["retryable"] is True
    assert "private" not in event.model_dump_json() + failed.state.model_dump_json()
    error_of(409, "INVALID_STATE", send, agent)
    ready = send(agent, "retry")
    assert ready.state.status == "ready" and ready.state.next_step == stage
    assert ready.state.pending is None
    before = len(agent.event_sink.events)
    resumed = send(agent)
    assert agent.event_sink.events[before].step == stage
    assert resumed.state.status == ("needs_review" if stage == "plan" else "needs_answer")


@pytest.mark.parametrize("stage", ["extract", "analyze", "plan"])
@pytest.mark.parametrize("defect", ["evidence", "confirmed", "task", "shape", "invalid_issue"])
def test_bad_analysis_never_saved(agent, stage, defect, example, monkeypatch):
    if stage == "plan":
        send(agent)
        agent.handle_command("T01", example("Command.answer"))
    original = getattr(agent.analysis, stage)

    def corrupt(payload):
        draft = original(payload)
        if stage == "extract":
            payload.evidence[0].quote = "伪造原话"
        else:
            payload.requirements[0].description = "污染旧草稿"
        if defect == "evidence":
            draft.requirements[0].evidence_ids.append("EV999")
        elif defect == "confirmed":
            draft.requirements[0].confirmed = True
        elif defect == "task":
            draft.task_id = "T02"
        elif defect == "invalid_issue":
            draft.issues = [a.Issue(**dict(example("Draft")["issues"][0], evidence_ids=["EV999"]))]
        else:
            return {"requirements": [], "extra": True}
        return draft

    monkeypatch.setattr(agent.analysis, stage, corrupt)
    failed = send(agent)
    assert failed.state.status == "failed" and failed.state.next_step == stage
    assert agent.event_sink.events[-1].output["retryable"] is False
    assert "伪造" not in failed.search.evidence[0].quote
    if stage == "extract":
        assert failed.draft is None
    else:
        req = failed.draft.requirements[0]
        assert not req.confirmed and req.evidence_ids == ["EV01"]
        assert req.description == "排除已用作主图的候选图"
    error_of(409, "NOT_RETRYABLE", send, agent, "retry")
    assert agent.task_store.load("T01") == failed


@pytest.mark.parametrize("step", ["review", None, "verify", "extract"])
def test_retry_fails_closed_for_unknown_failure(agent, step):
    task = agent.task_store.load("T01")
    task.state.status = "failed"
    task.state.next_step = step
    agent.task_store.save(task, 0)
    error_of(409, "NOT_RETRYABLE", send, agent, "retry")


@pytest.mark.parametrize("target", ["load", "save", "review"])
@pytest.mark.parametrize(
    "failure", [TimeoutError("private"), a.KnowledgeError(503, "OTHER", "private", "U")]
)
def test_store_and_review_unavailable(agent, example, monkeypatch, target, failure):
    store = agent.task_store
    if target == "review":
        review_ready(agent, example)
    initial = store.load("T01")
    payload = example("Command.approve" if target == "review" else "Command")
    with monkeypatch.context() as m:
        m.setattr(
            agent.review_client if target == "review" else store, target, Mock(side_effect=failure)
        )
        err = error_of(503, "UNAVAILABLE", agent.handle_command, "T01", payload, request_id="R09")
    assert err.request_id == "R09" and err.retryable and "private" not in err.message
    assert store.load("T01") == initial
    if target != "load":
        assert agent.event_sink.events[-1].status == "error"


def test_review_wrong_response_is_not_saved(agent, example):
    initial = review_ready(agent, example)
    agent.review_client.review = Mock(return_value={"task_id": "T02"})
    error_of(503, "UNAVAILABLE", send, agent, "approve", reviewer="D")
    assert agent.task_store.load("T01") == initial


def test_multiple_answers_and_open_issue_from_plan(agent, example, monkeypatch):
    original = agent.analysis.plan

    def ask_again(draft):
        planned = original(draft)
        planned.issues = [
            a.Issue(
                **dict(example("Draft")["issues"][0], issue_id="I02", question="是否保留侧面图？")
            )
        ]
        return planned

    with monkeypatch.context() as m:
        m.setattr(agent.analysis, "plan", ask_again)
        waiting = review_ready(agent, example)
    assert waiting.state.status == "needs_answer" and waiting.state.issue_id == "I02"
    assert waiting.state.next_step == "analyze"
    send(agent, "answer", issue_id="I02", text="保留")
    send(agent, "step", step="extract")
    answers = agent.analysis.inputs[-1].answers
    assert len(answers) == 2
    assert {a.issue_id: a.text for a in answers} == {
        "I01": example("Command.answer")["text"],
        "I02": "保留",
    }


@pytest.mark.parametrize("defect", ["open", "no_source", "stale"])
def test_mock_review_defends_approval(agent, example, defect):
    task = review_ready(agent, example)
    if defect == "open":
        task.draft.issues[0].status = "open"
    elif defect == "no_source":
        task.draft.requirements[0].evidence_ids = ["EV99"]
    saved = agent.task_store.save(task, 3)
    revision = 3 if defect == "stale" else 4
    error_of(
        409,
        "STALE_REVISION" if defect == "stale" else "INVALID_STATE",
        agent.review_client.review,
        "T01",
        a.Review(revision=revision, decision="approve", reviewer="D"),
    )
    assert agent.task_store.load("T01") == saved


def test_sensitive_data_never_enters_event_log(agent, validate):
    private = "敏感原文 13800138000 demo@example.com api_key=p1 token=p2 password=p3"
    store = agent.task_store
    task = store.load("T01")
    task.input.sources[0].text += private
    task.input.sources[0].owner = private
    task.input.sources[0].locator = private
    task.input.title = private
    store.save(task, 0)
    agent.handle_command(
        "T01", dict(action="run", revision=1), request_id="13800138000", event_id="demo@example.com"
    )
    send(agent, "answer", issue_id="I01", text=private)
    send(agent)
    send(agent, "reject", reviewer=private, text=private)
    send(agent)
    send(agent, "approve", reviewer=private)
    send(agent)
    assert store.load("T01").state.revision == 8
    for event in agent.event_sink.events:
        validate(event)
        assert event.agent == "A" and event.branch and event.evidence_ids is not None
        assert event.elapsed_ms >= 0 and event.input and event.output
        for token in [*private.split(), "颜色图", "下面", "侧面", "p1", "p2", "p3"]:
            assert token not in event.model_dump_json()
    assert len(store.writes) == 8


def test_overlapping_review_does_not_invoke_d_twice(agent, example):
    review_ready(agent, example)
    entered, finish = Event(), Event()
    real_review = agent.review_client.review

    def blocking(*args):
        entered.set()
        assert finish.wait(5)
        return real_review(*args)

    agent.review_client.review = Mock(side_effect=blocking)
    payload = example("Command.approve")
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(agent.handle_command, "T01", payload)
        try:
            assert entered.wait(5)
            error_of(409, "TASK_RUNNING", agent.handle_command, "T01", payload)
        finally:
            finish.set()
        assert first.result().state.revision == 4
    assert agent.review_client.review.call_count == 1
    error_of(409, "STALE_REVISION", agent.handle_command, "T01", payload)


def test_real_file_timeout_through_rag(agent, source):
    store = agent.task_store
    task = store.load("T01")
    task.input.sources = [a.Source(**source(file_id="F01"))]
    store.save(task, 0)
    agent.knowledge.reader = Mock()
    agent.knowledge.reader.read.side_effect = [
        TimeoutError("private"),
        a.FileContent(source()["text"], "text/plain"),
    ]
    failed = send(agent)
    assert failed.state.status == "failed" and failed.state.next_step == "index"
    assert failed.index_id is None and failed.search is None
    assert [(e.step, e.status) for e in agent.event_sink.events] == [
        ("ingest", "ok"),
        ("index", "error"),
    ]
    send(agent, "retry")
    ok = send(agent)
    assert ok.state.status == "needs_answer" and ok.search.evidence[0].evidence_id == "EV01"
    assert agent.knowledge.reader.read.call_count == 2


def test_client_error_and_nonretryable_failure(agent, example):
    agent.analysis.extract = Mock(side_effect=a.KnowledgeError(400, "BAD_INPUT", "输入无效", "R1"))
    error_of(400, "BAD_INPUT", send, agent)
    assert agent.task_store.load("T01").to_dict() == example("Task")
    agent.analysis.extract.side_effect = a.KnowledgeError(
        503, "INVALID", "结果损坏", "R1", retryable=False
    )
    assert send(agent).state.status == "failed"
    error_of(409, "NOT_RETRYABLE", send, agent, "retry")


def test_after_answer_no_leak_to_another_task(agent, example):
    review_ready(agent, example)
    agent.task_store.create_task("T02", example("TaskCreate"))
    second = agent.handle_command("T02", example("Command"))
    assert second.state.status == "needs_answer" and agent.analysis.inputs[-1].answers is None


def test_concurrent_store_update_during_run(agent):
    store = agent.task_store

    def race(payload):
        newer = store.load("T01")
        newer.input.title = "其他操作已保存"
        store.save(newer, 0)
        return a.MockAnalysisClient().extract(payload)

    agent.analysis.extract = race
    error_of(409, "STALE_REVISION", send, agent)
    task = store.load("T01")
    assert task.input.title == "其他操作已保存" and task.state.revision == 1
    assert task.draft is None and task.index_id is None and store.writes == [0]
    assert agent.event_sink.events[-1].status == "error"
