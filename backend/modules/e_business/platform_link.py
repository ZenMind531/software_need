"""隔离 B 挂载请求和 E 独立服务，避免修改宿主全局状态。"""
import os
from contextvars import ContextVar
from urllib.parse import urlsplit

import httpx
from anyio import from_thread
from fastapi import Request
from fastapi.routing import APIRoute
from fastapi.responses import JSONResponse
from uuid import uuid4

host = ContextVar("reqmind_host", default=None)


class Problem(Exception):
    def __init__(self, status, message, request_id=None):
        super().__init__(message)
        self.status, self.message = status, message
        self.request_id = request_id or "R" + uuid4().hex


class BusinessRoute(APIRoute):
    """让 E 自己处理业务异常，不替换 B 或其他组员的异常处理器。"""
    def get_route_handler(self):
        run = super().get_route_handler()

        async def dispatch(request: Request):
            local = getattr(request.app.state, "e_standalone", False)
            token = host.set(None if local else request)
            try:
                return await run(request)
            except Problem as exc:
                return JSONResponse(dict(code=f"E_{exc.status}", message=exc.message,
                                         request_id=exc.request_id, retryable=exc.status == 503),
                                    status_code=exc.status)
            finally:
                host.reset(token)
        return dispatch


def mock_gateway():
    return host.get() is not None and os.getenv("MODEL_MODE", "mock") == "mock"


async def local_call(request, method, path, kwargs):
    # 用原请求的会话走 B 的文件鉴权，不从客户端读取服务器密钥。
    headers = {k: request.headers[k] for k in ("cookie", "authorization") if k in request.headers}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=request.app),
                                 base_url="http://localhost", headers=headers) as client:
        return await client.request(method, "/api/v1" + path, **kwargs)


def call(api, path, **kwargs):
    method = "POST" if kwargs else "GET"
    request = host.get()
    if request is not None and path == "/model/invoke":
        from backend.main import authorized
        from backend.modules.b_platform.gateway import invoke
        from backend.shared.platform import Problem as PlatformProblem
        try:
            authorized(request)
            return invoke(kwargs["json"])
        except PlatformProblem as exc:
            raise Problem(exc.status, str(exc), exc.request_id) from None

    try:
        if request is not None:
            # 路由是同步函数，回到宿主的事件循环执行，无需自连端口。
            resp = from_thread.run(local_call, request, method, path, kwargs)
        else:
            headers = {}
            if path == "/model/invoke" or path == "/files" or path.startswith("/files/"):
                secret = os.getenv("INTERNAL_TOKEN")
                if not secret:
                    raise Problem(403, "跨进程调用文件或模型需在后端配置 INTERNAL_TOKEN")
                url = urlsplit(api)
                if url.scheme != "https" and url.hostname not in ("127.0.0.1", "localhost", "::1"):
                    raise Problem(400, "远程团队接口必须使用 HTTPS")
                headers["Authorization"] = "Bearer " + secret
            resp = httpx.request(method, api + path, headers=headers, timeout=75,
                                 follow_redirects=False, **kwargs)
        if not resp.is_success:
            try:
                err = resp.json()
            except ValueError:
                err = {}
            status = resp.status_code if resp.status_code in (400, 403, 404, 409, 422) else 503
            raise Problem(status, err.get("message") or "团队接口调用失败", err.get("request_id"))
        return resp.content if path.startswith("/files/") else resp.json()
    except (httpx.HTTPError, ValueError):
        raise Problem(503, "团队接口暂不可用或响应格式错误") from None
