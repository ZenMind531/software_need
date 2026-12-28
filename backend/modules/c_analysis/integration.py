"""Adapters for A's in-process ports and B's task and model services."""
from pathlib import Path

from backend.modules.a_agent import AgentService, KnowledgeService
from backend.modules.a_agent.errors import KnowledgeError
from backend.modules.a_agent.ports import FileContent
from backend.modules.a_agent.schemas import Draft, Task
from backend.modules.b_platform import gateway
from backend.shared import platform
from . import Invalid, analyze, extract, plan


def platform_call(fn, *args):
    try:
        return fn(*args)
    except platform.Problem as e:
        raise KnowledgeError(e.status, "PLATFORM_ERROR", str(e), e.request_id) from e


class Platform:
    def load(self, task_id):
        return Task.model_validate(platform_call(platform.load, task_id))

    def save(self, task, expected_revision):
        return Task.model_validate(platform_call(platform.save, task.to_dict(), expected_revision))

    def append_event(self, event):
        platform_call(platform.append_event, event.to_dict())

    def read(self, file_id):
        _, mime, content = platform_call(platform.read_file, file_id)
        return FileContent(content, mime)


def extract_with_gateway(data):
    def invoke(body):
        result = gateway.invoke(body)
        # B 的模拟响应仅确认收到请求，不包含候选需求。
        if result["mode"] == "mock":
            import json
            from . import rule
            candidates = []
            for evidence in body["evidence"]:
                row = rule(evidence["quote"], data["question"])
                if row:
                    row.pop("interpretation", None)
                    candidates.append(dict(row, evidence_id=evidence["evidence_id"]))
            return dict(result, content=json.dumps(candidates, ensure_ascii=False))
        return result

    draft = extract(data, invoke)
    for row in draft["requirements"]:
        row["interpretation"] = row["interpretation"].replace(
            "模型建议（mock）", "本地规则（B 网关 mock）"
        )
    return draft


class AnalysisClient:
    @staticmethod
    def _run(fn, payload):
        try:
            return Draft.model_validate(fn(payload.to_dict()))
        except Invalid as exc:
            raise KnowledgeError(exc.status, **exc.body) from exc

    def extract(self, payload):
        return self._run(extract_with_gateway, payload)

    def analyze(self, payload):
        return self._run(analyze, payload)

    def plan(self, payload):
        return self._run(plan, payload)


class PendingReview:
    def review(self, task_id, payload):
        raise KnowledgeError(503, "REVIEW_OFFLINE", "D 尚未接入，已保留待审核草稿",
                             platform.uid("Q"), retryable=False)


def build_agent(path: Path, review_client=None):
    store = Platform()
    knowledge = KnowledgeService(path, file_reader=store, event_sink=store)
    return AgentService(store, knowledge, AnalysisClient(), review_client or PendingReview())
