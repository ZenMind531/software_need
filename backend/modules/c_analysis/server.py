"""C-only development server and optional registration for B."""
import json
from pathlib import Path
from wsgiref.simple_server import WSGIRequestHandler
from http import HTTPStatus
from . import TOOLS, Invalid, extract

ROOT = Path(__file__).resolve().parents[3]
WEB = ROOT / "frontend/modules/c_analysis"
PREFIX = "/api/v1/requirements/"
STATIC = {
    "/": WEB / "index.html",
    "/panel.js": WEB / "panel.js",
    "/cases.json": ROOT / "tests/c_analysis/cases.json",
    "/sample.json": ROOT / "contracts/examples/ExtractIn.json",
}


def call(name, data, invoke=None, extractor=None):
    try:
        if name not in TOOLS:
            raise Invalid("path", "未知工具", 404)
        if name == "extract":
            result = extractor(data) if extractor else extract(data, invoke)
        else:
            result = TOOLS[name](data)
        return 200, result
    except Invalid as e:
        return e.status, e.body


def register(app, invoke=None, prefix=PREFIX, *, extractor=None):
    """Register once on B's FastAPI app; no global exception handlers."""
    from fastapi import Request
    from fastapi.responses import JSONResponse
    from starlette.concurrency import run_in_threadpool

    def endpoint(tool):
        async def handle(request: Request):
            try:
                body = await request.json()
            except (ValueError, UnicodeError):
                return JSONResponse(Invalid("body", "JSON 格式错误", 400).body, status_code=400)
            code, result = await run_in_threadpool(call, tool, body, invoke, extractor)
            return JSONResponse(result, status_code=code)
        return handle

    for name in TOOLS:
        app.add_api_route(prefix + name, endpoint(name), methods=["POST"],
                          name="post_requirements_" + name)


def app(env, start):
    path, method = env["PATH_INFO"], env["REQUEST_METHOD"]
    mime = "application/json"
    if method == "GET" and path in STATIC:
        file = STATIC[path]
        mime = {".html": "text/html", ".js": "text/javascript"}.get(file.suffix, mime)
        status, body = 200, file.read_bytes()
    else:
        try:
            if method != "POST" or not path.startswith(PREFIX):
                raise Invalid("path", "未找到接口", 404)
            size = int(env.get("CONTENT_LENGTH") or 0)
            if not 0 < size <= 2_000_000:
                raise Invalid("body", "请求为空或过大", 400)
            data = json.loads(env["wsgi.input"].read(size))
            status, result = call(path[len(PREFIX):], data)
        except Invalid as e:
            status, result = e.status, e.body
        except (ValueError, RecursionError):
            status, result = 400, Invalid("body", "JSON 格式错误", 400).body
        body = json.dumps(result, ensure_ascii=False).encode()
    start(f"{status} {HTTPStatus(status).phrase}", [
        ("Content-Type", mime + "; charset=utf-8"), ("Cache-Control", "no-store")])
    return [body]


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass  # 不记录原始请求、个人信息或 URL 参数。


if __name__ == "__main__":
    from .launch import main
    main()
