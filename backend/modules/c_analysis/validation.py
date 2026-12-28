"""C 的 v1 边界校验。保持入口独立，不依赖 B 的框架。"""
from uuid import uuid4


class Invalid(ValueError):
    def __init__(self, field, message="字段不符合接口规范", status=422):
        self.status = status
        self.body = dict(code=f"C_{status}", field=field, message=message,
                         request_id=uuid4().hex, retryable=status == 503)
        super().__init__(f"{field}: {message}")


def require(ok, field, message="字段不符合接口规范", status=422):
    if not ok:
        raise Invalid(field, message, status)


def string(value, field, identifier=False):
    require(isinstance(value, str) and value.strip()
            and (not identifier or len(value) <= 128), field)


def fields(obj, required, optional="", special=""):
    require(isinstance(obj, dict), "body")
    allowed = set((required + " " + optional).split())
    for name in required.split():
        require(name in obj, name, "缺少必填字段")
    for name, value in obj.items():
        require(name in allowed, name, "不允许附加字段")
        if name not in special.split():
            string(value, name, name.endswith("_id") or name == "source_version")


def unique(items, key):
    require(isinstance(items, list), key)
    seen = set()
    for item in items:
        require(isinstance(item, dict), key)
        name = item.get(key)
        string(name, key, True)
        require(name not in seen, key, "编号重复", 400)
        seen.add(name)
    return seen


def validate_input(data):
    fields(data, "task_id question evidence", "answers", "evidence answers")
    ids = unique(data["evidence"], "evidence_id")
    require(ids, "evidence", "缺少证据，请先补充材料")
    for e in data["evidence"]:
        fields(e, "evidence_id source_id source_version locator quote score", special="score")
        require(type(e["score"]) in (float, int) and 0 <= e["score"] <= 1, "score")
    answers = data.get("answers", [])
    unique(answers, "issue_id")
    for a in answers:
        fields(a, "issue_id text")


def strings(obj, keys):
    for key in keys.split():
        values = obj.get(key, [])
        require(isinstance(values, list), key)
        for v in values:
            string(v, key, key.endswith("_ids") or key == "dependencies")


def validate_draft(data):
    fields(data, "task_id requirements issues", "resource_limit", "requirements issues")
    ids = unique(data["requirements"], "requirement_id")
    unique(data["issues"], "issue_id")
    for r in data["requirements"]:
        fields(r, "requirement_id type role description evidence_ids acceptance confirmed",
               "quality constraints dependencies impact interpretation priority rationale test_ids",
               "evidence_ids confirmed quality constraints dependencies impact test_ids")
        strings(r, "evidence_ids constraints dependencies impact test_ids")
        require(r["evidence_ids"], "evidence_ids")
        require(r["type"] in ("FR", "BR", "NFR"), "type")
        require(type(r["confirmed"]) is bool, "confirmed")
        require(not r["confirmed"], "confirmed", "请用未批准的草稿处理", 409)
        if r["type"] == "NFR" or "quality" in r:
            fields(r.get("quality"), "condition metric threshold method basis")
        require(r.get("priority", "must") in ("must", "should", "could", "wont"), "priority")
    for i in data["issues"]:
        fields(i, "issue_id kind question evidence_ids requirement_ids status",
               "answer options reason", "evidence_ids requirement_ids options")
        strings(i, "evidence_ids requirement_ids options")
        require(i["kind"] in ("duplicate", "ambiguity", "missing", "conflict",
                              "dependency", "risk"), "kind")
        require(set(i["requirement_ids"]) <= ids, "requirement_ids", "引用未知需求", 400)
        require(i["status"] in ("open", "resolved"), "status")
        require((i["status"] == "resolved") == ("answer" in i), "answer", "答复与状态不一致")
