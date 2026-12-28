"""Local launcher for the C demonstration only."""
import argparse
import json
import webbrowser
from threading import Thread
from socketserver import ThreadingMixIn
from urllib.request import ProxyHandler, Request, build_opener
from wsgiref.simple_server import WSGIServer, make_server

from .server import app, Quiet, PREFIX


class DemoServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def check(url):
    client = build_opener(ProxyHandler({}))
    for path in ("/", "/panel.js", "/cases.json", "/sample.json"):
        with client.open(url + path, timeout=5) as response:
            data = response.read()
            if not data:
                raise RuntimeError("资源为空 " + path)
    for step in ("extract", "analyze", "plan"):
        request = Request(url + PREFIX + step, data, {"Content-Type": "application/json"})
        with client.open(request, timeout=5) as response:
            data = response.read()
            if not json.loads(data)["requirements"]:
                raise RuntimeError("样例未生成需求 " + step)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    opts = parser.parse_args()
    server = make_server("127.0.0.1", 0, app, DemoServer, Quiet)
    with server:
        url = f"http://127.0.0.1:{server.server_port}"
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            check(url)
            print("首页、脚本、样例及三个接口自检通过", url, flush=True)
            if not opts.check:
                print("请保持此窗口打开。若未自动打开，请复制上方地址到浏览器。按 Ctrl+C 退出。", flush=True)
                webbrowser.open_new_tab(url + "/")
                while worker.is_alive():
                    worker.join(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
