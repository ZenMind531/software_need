"""Opt-in local B workbench running A with the C analysis client."""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from threading import Thread
from time import monotonic, sleep
import webbrowser


def create_app(root):
    os.environ.update(REQ_DEMO="0", REQ_DB=str(root / "tasks.sqlite"),
                      REQ_ROUTERS="backend.modules.c_analysis.routes")
    os.environ.setdefault("MODEL_MODE", "mock")
    from backend.main import app, API, authorized
    from fastapi import Depends
    from fastapi.responses import JSONResponse
    from backend.modules.a_agent.errors import KnowledgeError
    from .integration import build_agent

    path = API + "/tasks/{task_id}/commands"
    if any(getattr(route, "path", None) == path for route in app.routes):
        raise RuntimeError("已有命令路由，请在独立进程启动联调")
    agent = build_agent(root / "knowledge.sqlite")

    @app.post(path, dependencies=[Depends(authorized)])
    def command(task_id: str, payload: dict):
        try:
            return agent.handle_command(task_id, payload).to_dict()
        except KnowledgeError as exc:
            return JSONResponse(exc.to_error().to_dict(), status_code=exc.status_code)

    return app, agent


def check(url):
    import requests
    with requests.Session() as session:
        session.trust_env = False
        def request(path, body=None):
            result = session.request("GET" if body is None else "POST",
                                     url + path, json=body, timeout=10)
            result.raise_for_status()
            return result

        request("/")
        request("/ui/modules/c_analysis/entry.js")
        config = request("/api/v1/platform").json()
        assert not config["demo"] and "c_analysis" in config["modules"]
        task = request("/api/v1/tasks", config["sample"]).json()
        path = "/api/v1/tasks/" + task["state"]["task_id"] + "/commands"
        first = request(path, dict(action="run", revision=0)).json()
        assert first["state"]["status"] == "needs_answer"
        request(path, dict(action="answer", revision=1,
                           issue_id=first["state"]["issue_id"], text="优先侧面图"))
        final = request(path, dict(action="run", revision=2)).json()
        assert final["state"]["status"] == "needs_review"
        assert final["draft"]["requirements"][0]["priority"] == "must"
        print(json.dumps(final["state"], ensure_ascii=False))


def run(root, checking):
    import uvicorn
    app, agent = create_app(root)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, loop="asyncio"))
        worker = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 15
            while not server.started:
                if not worker.is_alive() or monotonic() > deadline:
                    raise RuntimeError("工作台未启动，请检查上方日志")
                sleep(0.1)
            if checking:
                check(url)
                return
            print("A/B/C 联调", url, "MODEL_MODE =", os.environ["MODEL_MODE"], flush=True)
            webbrowser.open_new_tab(url + "/")
            while worker.is_alive():
                worker.join(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.should_exit = True
            worker.join()
            agent.knowledge.close()


if __name__ == "__main__":
    if "--check" in sys.argv:
        os.environ["MODEL_MODE"] = "mock"
        with tempfile.TemporaryDirectory() as tmp:
            run(Path(tmp), True)
    else:
        run(Path(__file__).parent / "var", False)
