"""只使用临时库、仿真上游与 B 原始入口，避免接触真实模型或用户记录。"""
import io
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from backend.modules.e_business import app as e

BIZ = "/api/v1/business/"
LOCAL = BIZ + "local/"


@unittest.skipUnless((e.ROOT/"backend/main.py").exists(), "需在包含 B 平台的工作树运行")
class Integrated(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 单独启动该文件，B 在导入时读取路由清单。
        import sys
        if "backend.main" in sys.modules:
            raise unittest.SkipTest("请单独执行 test_platform_e.py，避免复用其他用例的 B 单例")
        cls.env = patch.dict(os.environ, REQ_ROUTERS="backend.modules.e_business.app",
                             REQ_DEMO="0", MODEL_MODE="mock", INTERNAL_TOKEN=secrets.token_hex())
        cls.env.start()
        cls.addClassCleanup(cls.env.stop)
        from backend import main
        cls.platform = main

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, REQ_DB=str(Path(tmp.name)/"b.sqlite"))
        env.start()
        self.addCleanup(env.stop)
        cfg = patch.multiple(e, DB=Path(tmp.name)/"e.sqlite", API="")
        cfg.start()
        self.addCleanup(cfg.stop)
        self.c = TestClient(self.platform.app)
        self.c.__enter__()
        self.addCleanup(self.c.__exit__, None, None, None)
        self.c.get("/")
        self.info = self.c.get("/api/v1/platform").json()
        self.task = self.c.post("/api/v1/tasks",json=self.info["sample"]).json()["state"]["task_id"]

    def post(self, path, body):
        r = self.c.post(path,json=body)
        self.assertEqual(r.status_code,200,r.text[:250])
        return r.json()

    def test_routes_and_errors(self):
        self.assertIn("e_business",self.info["modules"])
        self.assertEqual(self.c.get("/ui/modules/e_business/entry.js").status_code,200)
        paths = self.c.get("/openapi.json").json()["paths"]
        self.assertFalse(any("/api/v1/api/v1" in k for k in paths))
        for path, desc in e.SPEC["paths"].items():
            if not path.startswith("/business/"):
                continue
            url = "/api/v1" + path
            op = paths[url]["post"]
            self.assertEqual(op["operationId"],desc["post"]["operationId"])
            self.assertIn("properties",op["responses"]["200"]["content"]["application/json"]["schema"])
            res = self.c.post(url,json={})
            self.assertEqual(res.status_code,422)
            e.check("Error",res.json())
        self.c.cookies.clear()
        self.assertEqual(self.c.post(LOCAL+"sample").status_code,403)
        payload = dict(task_id=self.task, batch_id="X", rows=[dict(row=2, original="棉", status="pending")])
        with patch("backend.modules.b_platform.gateway.invoke") as invoke:
            self.assertEqual(self.post(BIZ+"copy",payload)["rows"][0]["status"],"failed")
            invoke.assert_not_called()

    def test_mock_copy_and_real_receipts(self):
        batch = self.post(LOCAL+"sample",{})
        batch["task_id"] = self.task
        draft = self.post(BIZ+"copy", batch)
        checked = self.post(BIZ+"validate",draft)
        self.assertEqual(len(checked["rows"]),30)
        self.assertEqual(checked["rows"][0]["status"],"needs_info")
        logs = self.c.get("/api/v1/tasks/"+self.task+"/events").json()
        self.assertEqual(len([l for l in logs if l["agent"]=="E" and l["output"]["mode"]=="mock"]),25)
        data = dict(batch=checked, authorized=True)
        sent = self.post(LOCAL+"submit",data)
        self.assertEqual(sent,self.post(LOCAL+"submit",data))
        from backend.shared.platform import db
        with db() as conn:
            ids = dict(conn.execute("SELECT rownum,id FROM receipts WHERE batch=?",(batch["batch_id"],)))
        self.assertEqual(len(ids),29)
        self.assertEqual(ids,{r["row"]:r["receipt_id"] for r in sent["rows"][1:]})
        payload = dict(batch_id=batch["batch_id"], row=3, authorized=True,copy_text=sent["rows"][1]["copy_text"])
        self.assertTrue(self.post("/api/v1/sandbox/submissions",payload)["duplicate"])
        payload["copy_text"]="另"*52
        self.assertEqual(self.c.post("/api/v1/sandbox/submissions",json=payload).status_code,409)

    def test_real_files(self):
        demo = self.post(LOCAL+"demo",{})
        demo["task_id"]=self.task
        plan = self.post(BIZ+"images/preview", demo)
        body = dict(preview_id=plan["preview_id"],confirmed=True)
        result = self.post(BIZ+"images/rename",body)
        self.assertEqual(len(result["created_ids"]),18)
        self.assertEqual(len(self.post(BIZ+"images/rename",body)["skipped"]),18)
        for m,fid in zip(plan["mapping"], result["created_ids"]):
            source=self.c.get("/api/v1/files/"+m["file_id"])
            copy=self.c.get(LOCAL+"files/"+fid)
            self.assertEqual((source.status_code,copy.status_code),(200,200))
            self.assertEqual(source.content,copy.content)

    def test_upstream_stub(self):
        # B 负责实际组装多模态请求，只有最后的外部 HTTPS 请求被替代。
        buf=io.BytesIO()
        Image.new("RGB",(3,3),"green").save(buf,"PNG")
        ref=self.c.post(LOCAL+"upload",files={"file":("a.png",buf.getvalue(),"image/png")},
                        data={"source":"测试色块","authorized":"true"}).json()
        with patch.dict(os.environ,MODEL_MODE="live",MODEL_NAME="stub",
                        MODEL_URL="https://example.invalid",MODEL_KEY="test-only"), \
                patch("backend.modules.b_platform.gateway.requests.post") as send:
            send.return_value.status_code=200
            send.return_value.json.return_value={"choices":[{"message":{"content":'["fabric"]'}}]}
            img=dict(task_id=self.task,batch_id="X",images=[dict(**ref,relative_path="sub/a.png")])
            plan=self.post(BIZ+"images/preview",img)
            self.assertEqual(plan["mapping"][0]["target"],"yk.png")
            parts=send.call_args.kwargs["json"]["messages"][0]["content"]
            self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/png;base64,"))
            send.return_value.json.return_value={"choices":[{"message":{"content":"上游模拟文案"}}]}
            data=dict(task_id=self.task,batch_id="B",rows=[dict(row=2,original="棉",status="pending")])
            self.assertEqual(self.post(BIZ+"copy",data)["rows"][0]["copy_text"],"上游模拟文案")

    def test_http_token(self):
        def bridge(method,url,headers,**kwargs):
            kwargs.pop("timeout")
            return self.c.request(method,url,headers=headers,**kwargs)
        self.c.cookies.clear()
        with patch.object(e,"API","https://testserver/api/v1"), \
                patch("backend.modules.e_business.platform_link.httpx.request",side_effect=bridge):
            # 使用 HTTPS 的测试域名，让实际鉴权由 B 处理。
            self.assertEqual(len(e.sample()["rows"]),30)
            with self.assertRaisesRegex(e.Problem,"mock"):
                e.model(self.task,"模型测试")
            with patch.dict(os.environ,INTERNAL_TOKEN=""):
                with self.assertRaises(e.Problem) as err:
                    e.sample()
                self.assertEqual(err.exception.status,403)
