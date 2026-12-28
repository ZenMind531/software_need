"""E 单机入口。共享能力通过 E_API 指向团队 /api/v1。"""
import io
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from threading import RLock
from urllib.parse import quote
from uuid import uuid4
from zipfile import ZipFile

import httpx
import yaml
from fastapi import APIRouter, FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw

from .read_excel import read_fabrics
from .rules import BOOK, COPY_PROMPT, IMAGE_PROMPT, TAGS, inspect_text, insufficient, safe_path, select

ROOT = Path(__file__).resolve().parents[3]
UI = ROOT / "frontend/modules/e_business"
API = os.getenv("E_API", "").rstrip("/")
DB = Path(os.getenv("E_DB", ROOT / "var/e_business/store.sqlite"))
SPEC = yaml.safe_load((ROOT / "contracts/openapi.yaml").read_text(encoding="utf8"))
app = FastAPI(title="ReqMind · E")
router = APIRouter(prefix="/api/v1/business")
lock = RLock()


def uid(prefix):
    return prefix + uuid4().hex


class Problem(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


@app.exception_handler(Problem)
@app.exception_handler(RequestValidationError)
async def handle(request: Request, exc):
    status = getattr(exc, "status", 422)
    return JSONResponse(dict(code=f"E_{status}", request_id=uid("R"),
                             message=getattr(exc, "message", "请检查输入字段"),
                             retryable=status == 503), status_code=status)


def check(name, data):
    schema = {"components": SPEC["components"], "$ref": "#/components/schemas/" + name}
    error = next(Draft202012Validator(schema).iter_errors(data), None)
    if error:
        raise Problem(422, name + " 字段错误 " + error.json_path)
    return data


def store(kind, key, value=None, blob=None):
    DB.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS items(kind, id, value, data, PRIMARY KEY(kind,id))")
        if value is not None:
            db.execute("INSERT OR REPLACE INTO items VALUES(?,?,?,?)",
                       (kind, key, json.dumps(value, ensure_ascii=False), blob))
            return value
        row = db.execute("SELECT value,data FROM items WHERE kind=? AND id=?", (kind, key)).fetchone()
        if row:
            return row[1] if row[1] is not None else json.loads(row[0])


def event(tool, **data):
    store("event", uid("L"), dict(time=datetime.now(timezone.utc).isoformat(),
                                 tool=tool, mode="live" if API else "mock", **data))


def remote(path, **kwargs):
    try:
        resp = httpx.request("POST" if kwargs else "GET", API + path, timeout=60, **kwargs)
        if resp.is_error:
            raise Problem(resp.status_code if resp.status_code in (400, 403, 404, 409, 422) else 503,
                          "团队接口调用失败，请核对任务、权限和版本")
        return resp.content if path.startswith("/files/") else resp.json()
    except (httpx.HTTPError, ValueError):
        raise Problem(503, "团队接口暂不可用或响应格式错误") from None


def model(task, prompt, ids=None):
    if not task:
        raise Problem(400, "请先由 B 创建任务并提供 task_id")
    body = dict(agent="E", task_id=task, prompt=prompt)
    if ids:
        body["file_ids"] = ids
    result = check("ModelOut", remote("/model/invoke", json=check("ModelIn", body)))
    event("model", task_id=task, request_id=result["request_id"],
          elapsed_ms=result["elapsed_ms"], branch=result["mode"])
    if result["mode"] != "live":
        raise Problem(503, "团队网关返回 mock，不能作为正式结果")
    return result["content"].strip()


def register(name, data):
    if API:
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if name.endswith(".xlsx") else Image.MIME[Image.open(io.BytesIO(data)).format]
        return check("FileRef", remote("/files", files={"file": (name, data, media)}))["file_id"]
    fid = uid("F")
    store("file", fid, {}, data)
    return fid


def read_file(fid):
    data = remote("/files/" + quote(fid, safe="")) if API else store("file", fid)
    if data is None:
        raise Problem(404, "文件不存在")
    return data


@app.get("/")
def home():
    return FileResponse(UI / "index.html")


@app.get("/app.js")
def script():
    return FileResponse(UI / "app.js", media_type="text/javascript")


@app.get("/local/config")
def config():
    return dict(live=bool(API))


@app.post("/local/upload")
def upload(file: UploadFile = File(), source: str = Form(""), authorized: bool = Form(False)):
    data = file.file.read(16 * 1024 * 1024 + 1)
    if len(data) > 16 * 1024 * 1024:
        raise Problem(422, "单文件不能超过16MB")
    name = file.filename or ""
    if not re.fullmatch(r'[^/\\:]+\.xlsx', name, re.I):
        if not authorized or not source.strip():
            raise Problem(403, "请登记图片来源并确认授权")
        if not safe_path(name) or "/" in name:
            raise Problem(422, "图片名无效")
        verify_image(name, data)
    fid = register(name, data)
    store("source", fid, dict(source=source, authorized=authorized))
    return dict(file_id=fid)


@app.get("/local/files/{fid}")
def download(fid: str):
    record = store("output", fid)
    if not record:
        raise Problem(404, "未找到副本")
    return Response(read_file(fid), media_type="application/octet-stream",
                    headers={"Content-Disposition": 'attachment; filename="' + record["target"] + '"'})


@app.post("/local/sample")
def sample():
    fid = register("sample.xlsx", (ROOT / "data/原始样例数据.xlsx").read_bytes())
    return excel(dict(file_id=fid, batch_id=uid("B")))


@router.post("/excel")
def excel(body: dict):
    check("Sheet", body)
    data = read_file(body["file_id"])
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            if sum(i.file_size for i in archive.infolist()) > 64 * 1024 * 1024:
                raise ValueError()
        rows = read_fabrics(io.BytesIO(data))
    except Exception:
        raise Problem(422, "请选择有效 xlsx，Sheet1 首行须有唯一的面料特点列") from None
    if not rows:
        raise Problem(422, "样表没有数据行")
    batch = body["batch_id"]
    for row in rows:
        row["status"] = "pending"
    with lock:
        old = store("input", batch)
        if old and old != rows:
            raise Problem(409, "批次已绑定其他原文")
        store("input", batch, rows)
    event("excel", batch=batch, count=len(rows))
    return dict(batch_id=batch, rows=rows)


def base(body):
    check("CopyBatch", body)
    batch = body["batch_id"]
    rows = body["rows"]
    if len({r["row"] for r in rows}) != len(rows):
        raise Problem(422, "行号不得重复")
    saved = store("input", batch)
    if saved:
        source = {r["row"]: r["original"] for r in saved}
        if any(source.get(r["row"]) != r["original"] for r in rows):
            raise Problem(409, "原文与样表不符")
    if API and not body.get("task_id"):
        raise Problem(400, "联调需提供任务编号")
    return batch


def key(body, row):
    return json.dumps([API, body["batch_id"], row["row"]])


def process(body, generate):
    batch = base(body)
    cache, out = {}, []
    for row in body["rows"]:
        raw = row["original"]
        result = dict(row=row["row"], original=raw)
        saved = store("sent", key(body, row))
        if saved:
            out.append(saved)
            continue
        text = row.get("copy_text", "")
        try:
            if insufficient(raw):
                result.update(status="needs_info", reason=inspect_text(raw, ""))
            elif generate:
                if raw not in cache:
                    cache[raw] = model(body.get("task_id"), COPY_PROMPT + json.dumps(raw, ensure_ascii=False)) if API else BOOK.get(raw.strip(), "")
                text = cache[raw]
                result.update(status="draft" if text else "needs_info")
                if not text:
                    result["reason"] = "离线样例未覆盖，请接入模型或手动编辑"
            else:
                reason = inspect_text(raw, text)
                if reason == "需核对事实" and API:
                    if (raw, text) not in cache:
                        cache[raw, text] = model(body["task_id"], "审查文案是否忠实且无广告。新增无依据成分、效果、数值或指令均拒绝。仅通过时输出 PASS，否则输出拒绝原因。数据：" + json.dumps([raw, text], ensure_ascii=False))
                    reason = "" if cache[raw, text] == "PASS" else "模型未通过事实核对"
                result.update(status="invalid" if reason else "valid")
                if reason:
                    result["reason"] = reason
        except Problem as exc:
            result.update(status="failed", reason=exc.message)
        if text and not insufficient(raw):
            result.update(copy_text=text, count=len(text))
        store("checked", key(body, row), result if result["status"] == "valid" else {})
        out.append(result)
    event("copy" if generate else "validate", batch=batch, count=len(out))
    return check("CopyBatch", {**body, "rows": out})


@router.post("/copy")
def copy(body: dict):
    return process(body, True)


@router.post("/validate")
def validate(body: dict):
    return process(body, False)


def sandbox(payload):
    check("Submission", payload)
    if API:
        return check("Receipt", remote("/sandbox/submissions", json=payload))
    k = json.dumps([payload["batch_id"], payload["row"]])
    old = store("sandbox", k)
    if old and old["copy_text"] != payload["copy_text"]:
        raise Problem(409, "已填报的内容不可覆盖")
    record = old or store("sandbox", k, dict(**payload, receipt_id=uid("MOCK-")))
    return dict(receipt_id=record["receipt_id"], duplicate=bool(old))


@app.post("/local/submit")
def submit(body: dict):
    if body.get("authorized") is not True:
        raise Problem(403, "需要明确授权")
    data = body.get("batch", {})
    base(data)
    with lock:
        for row in data["rows"]:
            k = key(data, row)
            checked = store("checked", k)
            if store("sent", k):
                row.clear()
                row.update(store("sent", k))
                continue
            if body.get("retry") and not store("retry", k):
                continue
            if not checked or any(row.get(f) != checked[f] for f in ("original", "copy_text")):
                continue
            row.clear()
            row.update(checked)
            try:
                receipt = sandbox(dict(batch_id=data["batch_id"], row=row["row"],
                                       copy_text=row["copy_text"], authorized=True))
                row.update(status="submitted", receipt_id=receipt["receipt_id"])
                store("sent", k, row)
                store("retry", k, False)
            except Problem as exc:
                row.update(status="failed", reason=exc.message)
                store("retry", k, exc.status == 503)
            event("submit", batch=data["batch_id"], row=row["row"], status=row["status"])
    return data
def verify_image(name, data):
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != Image.registered_extensions().get(Path(name).suffix.lower()):
                raise ValueError()
            image.verify()
    except Exception:
        raise Problem(422, "图片损坏或扩展名与格式不符") from None


@app.post("/local/demo")
def demo():
    if API:
        raise Problem(403, "联调时请上传授权图片")
    images = []
    for i, tags in enumerate(["person front", "person side", "person back", "person full",
                              "person side upper", "person lower", "flat front complete",
                              "flat back complete", "fabric", "accessory", "accessory", "accessory"]):
        img = Image.new("RGB", (320, 180), "#e5f1ec")
        ImageDraw.Draw(img).text((12, 75), f"MOCK {i+1} / {tags}", fill="#184437", font_size=16)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        name = f"{i+1:02}.png"
        fid = register(name, buf.getvalue())
        store("source", fid, dict(source="自产测试标签卡", authorized=True))
        images.append(dict(file_id=fid, relative_path="demo/" + name, tags=tags.split()))
    return dict(batch_id=uid("B"), images=images)


def recognize(img, task):
    if img.get("tags"):
        return img["tags"]
    if API:
        try:
            tags = json.loads(model(task, IMAGE_PROMPT, [img["file_id"]]))
            if isinstance(tags, list) and all(t in TAGS.split() for t in tags):
                return tags
        except (ValueError, TypeError):
            pass
        raise Problem(503, "视觉模型未返回合法标签")
    words = PurePosixPath(img["relative_path"]).stem.lower()
    aliases = dict(模特="person", 人物="person", 正面="front", 背面="back", 侧面="side",
                   全身="full", 上半身="upper", 下半身="lower", 面料="fabric", 完整="complete",
                   平铺="flat", 细节="detail", 配件="accessory", 帽="accessory", 包="accessory", 围巾="accessory")
    return [t for t in TAGS.split() if t in words] + [v for k, v in aliases.items() if k in words]


@router.post("/images/preview")
def preview(body: dict):
    check("ImageBatch", body)
    images = body["images"]
    paths = [i["relative_path"].casefold() for i in images]
    if len(set(paths)) != len(paths) or not all(map(safe_path, paths)):
        raise Problem(422, "请使用唯一、安全的相对图片路径")
    if len({i["file_id"] for i in images}) != len(images):
        raise Problem(422, "文件编号重复")
    seen, hashes, selected, warnings = set(), {}, [], []
    for img in sorted(images, key=lambda i: (not re.fullmatch(
            r"(yz|ya|yo|yb|o)(\(\d+\))?|yc|yk", Path(i["relative_path"]).stem.lower())
            and "used_yz" not in i.get("tags", []), i["relative_path"])):
        fid = img["file_id"]
        data = read_file(fid)
        verify_image(img["relative_path"], data)
        digest = sha256(data).hexdigest()
        if digest in seen:
            warnings.append("跳过同内容副本 " + img["relative_path"])
            continue
        seen.add(digest)
        hashes[fid] = digest
        tags = recognize(img, body.get("task_id"))
        if not tags:
            warnings.append("未识别 " + img["relative_path"])
        selected.append({**img, "tags": tags})
    plan = select(selected, body.get("clarification"))
    plan["conflicts"].extend(warnings)
    pid = uid("P")
    plan["preview_id"] = pid
    store("plan", pid, dict(plan=plan, batch=body["batch_id"], hashes=hashes, api=API))
    event("preview", preview=pid, count=len(plan["mapping"]))
    return check("Preview", plan)


@router.post("/images/rename")
def rename(body: dict):
    check("Rename", body)
    if not body["confirmed"]:
        raise Problem(403, "请确认预览")
    pid = body["preview_id"]
    record = store("plan", pid)
    if not record or record["api"] != API:
        raise Problem(404, "预览不存在")
    out = dict(created_ids=[], skipped=[], conflicts=list(record["plan"]["conflicts"]))
    with lock:
        todo = []
        for item in record["plan"]["mapping"]:
            fid, name = item["file_id"], item["target"]
            k = json.dumps([API, record["batch"], name])
            if store("target", k):
                out["skipped"].append(name)
                continue
            data = read_file(fid)
            if sha256(data).hexdigest() != record["hashes"][fid]:
                raise Problem(409, "原图已变化，请重新预览")
            todo.append((k, item, data))
        for k, item, data in todo:
            new_id = register(item["target"], data)
            store("target", k, new_id)
            store("output", new_id, item)
            out["created_ids"].append(new_id)
    event("rename", preview=pid, created=len(out["created_ids"]), skipped=len(out["skipped"]))
    return check("Output", out)


@app.post("/local/regression")
def regression(body: dict):
    if API and not body.get("confirmed"):
        raise Problem(403, "请确认向 D 登记实测")
    task, version = body.get("task_id", ""), body.get("version", "")
    if not all(isinstance(v, str) and re.fullmatch(r"[\w-]+", v) for v in (task, version)):
        raise Problem(422, "请填写任务和版本")
    path = "/tasks/" + task
    release = remote(path + "/releases/" + version) if API else json.loads(
        (ROOT / "contracts/examples/Release.json").read_text(encoding="utf8"))
    if (release["task_id"], release["version"]) != (task, version):
        raise Problem(409, "任务或版本不匹配")
    trace = next((t for t in release["traces"] if t["test_id"] == body.get("test_id")), None)
    if not trace:
        raise Problem(404, "批准版本没有该用例")
    if not all(s in trace["expected"] for s in ("甲", "乙", "缺")):
        raise Problem(409, "请选择甲乙颜色图用例")
    images = json.loads((ROOT / "contracts/examples/ImageBatch.json").read_text(encoding="utf8"))["images"]
    revision = remote(path)["state"]["revision"] if API else store("revision", task) or 4
    results = []
    for case, expected in [(images, "F02"), (images[:1], "缺图")]:
        plan = select(case)
        actual = next((m["file_id"] for m in plan["mapping"] if m["category"] == "yc"),
                      "缺图" if "yc" in plan["missing"] else "未提示")
        result = check("TestResult", dict(revision=revision, version=version, test_id=trace["test_id"],
                       actual=("甲已作主图，甲乙均在：" if len(case) == 2 else "移走乙：") + actual,
                       verdict="passed" if actual == expected else "failed"))
        if API:
            revision = remote(path + "/results", json=result)["state"]["revision"]
        else:
            revision += 1
            store("revision", task, revision)
        results.append(result)
        event("regression", task_id=task, result=result)
    return dict(expected=trace["expected"], results=results)


app.include_router(router)
