import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook
from backend.modules.e_business import app as e

BIZ = "/api/v1/business/"


class Business(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = patch.multiple(e, DB=Path(tmp.name)/"test.sqlite", API="")
        cfg.start()
        self.addCleanup(cfg.stop)
        self.client = TestClient(e.app)
        self.addCleanup(self.client.close)

    def post(self, path, data):
        response = self.client.post(path, json=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def prepared(self):
        data = self.post("/local/sample", {})
        data["task_id"] = "T01"
        return self.post(BIZ+"validate", self.post(BIZ+"copy", data))

    def test_course(self):
        rows = self.prepared()["rows"]
        self.assertEqual([x["row"] for x in rows], list(range(2, 32)))
        self.assertEqual(len({x["original"] for x in rows}), 26)
        self.assertEqual(rows[0]["status"], "needs_info")
        self.assertEqual(rows[10]["copy_text"], rows[11]["copy_text"])
        for row in rows[1:]:
            self.assertEqual(row["status"], "valid")
            self.assertTrue(50 <= len(row["copy_text"]) == row["count"] <= 65)

    def test_upload(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "Sheet1"
        for values in [("编号", "面料特点"), (1, "棉"), (2, None), (3, "棉")]:
            sheet.append(values)
        buf = BytesIO()
        book.save(buf)
        resp = self.client.post("/local/upload", files={"file": ("test.xlsx", buf.getvalue())})
        data = self.post(BIZ+"excel", dict(batch_id="B", **resp.json()))
        self.assertEqual([v["original"] for v in data["rows"]], ["棉", "", "棉"])

    def test_reject(self):
        data = self.prepared()
        for bad in ("最", "防水", "999", "抢购"):
            row = data["rows"][1]
            row["copy_text"] = bad + row["copy_text"][len(bad):]
            self.assertEqual(self.post(BIZ+"validate", data)["rows"][1]["status"], "invalid")
        self.assertEqual(self.client.post(BIZ+"copy", json={"rows":[]}).status_code, 422)

    def test_authorization_and_retry(self):
        data = self.prepared()
        payload = dict(batch=data, authorized=False)
        self.assertEqual(self.client.post("/local/submit", json=payload).status_code, 403)
        payload["authorized"] = True
        real = e.sandbox
        def failing(p):
            if p["row"] == 4:
                raise e.Problem(503, "模拟中断")
            return real(p)
        with patch.object(e, "sandbox", side_effect=failing):
            result = self.post("/local/submit", payload)
        self.assertEqual(result["rows"][2]["status"], "failed")
        payload.update(batch=result, retry=True)
        with patch.object(e, "sandbox", wraps=real) as send:
            final = self.post("/local/submit", payload)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(final, self.post("/local/submit", payload))
            self.assertEqual(send.call_count, 1)
        self.assertEqual(sum("receipt_id" in r for r in final["rows"]), 29)

    def test_changed_text(self):
        data = self.prepared()
        data["rows"][1]["copy_text"] = "伪造成功"
        self.post("/local/submit", dict(batch=data, authorized=True))
        self.assertIsNone(e.store("sent", e.key(data, data["rows"][1])))

    def test_seven_and_repeat(self):
        batch = self.post("/local/demo", {})
        original = {r["file_id"]:e.read_file(r["file_id"]) for r in batch["images"]}
        plan = self.post(BIZ+"images/preview", batch)
        self.assertEqual(plan["missing"], [])
        groups = {}
        for m in plan["mapping"]:
            groups.setdefault(m["category"],set()).add(m["file_id"])
        self.assertEqual({k:len(v) for k,v in groups.items()},
                         dict(yz=5, yc=1, ya=3, yo=3, yk=1, yb=2, o=3))
        self.assertFalse(groups["yc"] & groups["yz"] or groups["yo"] & groups["ya"])
        payload = dict(preview_id=plan["preview_id"],confirmed=False)
        route = BIZ+"images/rename"
        self.assertEqual(self.client.post(route,json=payload).status_code,403)
        payload["confirmed"] = True
        out = self.post(route,payload)
        self.assertEqual(len(out["created_ids"]),18)
        again = self.post(route,payload)
        self.assertEqual(again["created_ids"],[])
        self.assertEqual(len(again["skipped"]),18)
        for f,m in zip(out["created_ids"],plan["mapping"]):
            self.assertEqual(e.read_file(f),original[m["file_id"]])
            self.assertEqual(e.read_file(m["file_id"]),original[m["file_id"]])

    def test_existing_and_path(self):
        data = e.demo()
        data["images"][0]["relative_path"] = "A/sub/ya(1).png"
        plan = e.preview(data)
        self.assertFalse(any(m["category"]=="ya" for m in plan["mapping"]))
        for path in ["../x.png","C:/x.png",r"a\..\x.png","/etc/x.png"]:
            data["images"][0]["relative_path"] = path
            self.assertEqual(self.client.post(BIZ+"images/preview",json=data).status_code,422)

    def test_d_trace(self):
        obj = self.post("/local/regression",dict(task_id="T01",version="v1",test_id="TC01"))
        self.assertEqual([r["verdict"] for r in obj["results"]],["passed","passed"])
        self.assertIn("F02", obj["results"][0]["actual"])
        self.assertIn("缺图", obj["results"][1]["actual"])

    def test_gateway(self):
        data = e.sample()
        data["task_id"] = "T01"
        with patch.object(e,"API","http://team/api/v1"), patch.object(e,"remote") as gateway:
            gateway.return_value = dict(request_id="R",model="test",mode="live",elapsed_ms=1,
                                        content="测试响应")
            e.copy(data)
            self.assertEqual(gateway.call_count,25)
            self.assertEqual(gateway.call_args.args[0],"/model/invoke")
            gateway.return_value["content"] = '["person","front"]'
            self.assertEqual(e.recognize(dict(file_id="F1"),"T01"),["person","front"])
            self.assertEqual(gateway.call_args.kwargs["json"]["file_ids"],["F1"])


if __name__ == "__main__":
    unittest.main()
