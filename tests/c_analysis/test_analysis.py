import json
import unittest
from copy import deepcopy
from pathlib import Path
from threading import Thread
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
from wsgiref.simple_server import make_server

from backend.modules.c_analysis import analyze, extract, plan, clarify, Invalid
from backend.modules.c_analysis.server import app, Quiet, call

HERE = Path(__file__).parent


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


EXAMPLES = HERE.parents[1] / "contracts/examples"
SAMPLE = read(EXAMPLES / "ExtractIn.json")
COMMAND = read(EXAMPLES / "Command.answer.json")
ANSWER = {k: COMMAND[k] for k in ("issue_id", "text")}
COPY, CONFLICT, QUALITY = read(HERE / "cases.json")


class AnalysisTests(unittest.TestCase):
    def test_roundtrip(self):
        before = deepcopy(SAMPLE)
        draft = extract(SAMPLE)
        self.assertEqual(draft["issues"][0]["issue_id"], "I01")
        self.assertEqual(plan(draft)["requirements"][0]["priority"], "wont")
        solved = extract(dict(SAMPLE, answers=[ANSWER]))
        self.assertEqual(solved, clarify(draft, [ANSWER]))
        self.assertEqual(solved, analyze(solved))
        self.assertEqual(solved, clarify(solved, [ANSWER]))
        self.assertEqual(solved["issues"][0]["status"], "resolved")
        row = plan(solved)["requirements"][0]
        self.assertEqual(row["priority"], "must")
        self.assertFalse(row["confirmed"])
        self.assertIn(ANSWER["text"], row["acceptance"])
        self.assertEqual(row["constraints"], [SAMPLE["evidence"][0]["quote"]])
        self.assertEqual(before, SAMPLE)
        self.assertEqual(draft["issues"][0]["status"], "open")

    def test_contract_draft(self):
        d = read(EXAMPLES / "Draft.json")
        self.assertEqual(len(analyze(d)["issues"]), 1)
        self.assertEqual(plan(d), plan(plan(d)))

    def test_boundaries(self):
        r = extract(COPY)["requirements"][0]
        self.assertEqual(r["type"], "BR")
        for n in (49,50,65,66):
            self.assertIn(str(n), r["acceptance"])

    def test_conflict(self):
        d = extract(CONFLICT)
        self.assertEqual(d["issues"][0]["kind"], "conflict")
        self.assertEqual(len(d["issues"][0]["evidence_ids"]), 2)
        self.assertEqual(extract(dict(CONFLICT,evidence=CONFLICT["evidence"][::-1])), d)
        self.assertTrue(all(r["priority"] == "wont" for r in plan(d)["requirements"]))

    def test_duplicate(self):
        data = deepcopy(CONFLICT)
        data["evidence"][1]["quote"] = data["evidence"][0]["quote"]
        self.assertEqual(extract(data)["issues"][0]["kind"], "duplicate")

    def test_missing_and_risk(self):
        d = deepcopy(SAMPLE)
        d["evidence"][0]["quote"] = "系统必须自动填报"
        self.assertEqual({i["kind"] for i in extract(d)["issues"]}, {"risk","missing"})
        d["evidence"][0]["quote"] = "响应时间应尽快"
        result = extract(d)
        self.assertEqual(result["requirements"], [])
        self.assertEqual(result["issues"][0]["kind"], "missing")

    def test_nfr(self):
        d = extract(QUALITY)
        nfr = d["requirements"][1]
        self.assertEqual(nfr["quality"]["threshold"], "0 个")
        for key in nfr["quality"]:
            broken = deepcopy(d)
            del broken["requirements"][1]["quality"][key]
            self.assertEqual(call("analyze",broken)[0],422)

    def test_capacity_dependency(self):
        d = extract(QUALITY)
        first, second = d["requirements"]
        first["dependencies"] = [second["requirement_id"]]
        both = plan(dict(d,resource_limit="2 条"))
        self.assertEqual([r["priority"] for r in both["requirements"]], ["must","must"])
        one = plan(dict(d,resource_limit="1"))
        self.assertEqual([r["priority"] for r in one["requirements"]], ["should","wont"])
        second["dependencies"] = [first["requirement_id"]]
        cycle = plan(d)
        self.assertEqual(len(cycle["issues"]), 1)
        self.assertEqual(cycle["issues"][0]["kind"], "dependency")
        self.assertTrue(all(r["priority"]=="wont" for r in cycle["requirements"]))

    def test_missing_dependency_and_zero(self):
        d = extract(COPY)
        self.assertEqual(plan(dict(d,resource_limit="0"))["requirements"][0]["priority"], "wont")
        d["requirements"][0]["dependencies"] = ["FR-999"]
        self.assertEqual(analyze(d)["issues"][0]["kind"], "dependency")

    def test_bad_input(self):
        for data in (None,dict(SAMPLE,evidence=[]),dict(SAMPLE,revision=2),
                     dict(SAMPLE,question=" "),dict(SAMPLE,answers=None),
                     dict(SAMPLE,evidence=[dict(SAMPLE["evidence"][0],score=True)])):
            code, error = call("extract",data)
            self.assertEqual(code,422)
            self.assertTrue(error["request_id"])
        self.assertEqual(call("extract",dict(SAMPLE,answers=[dict(ANSWER,issue_id="I00")]))[0],404)
        with self.assertRaises(Invalid):
            clarify(extract(dict(SAMPLE,answers=[ANSWER])), [dict(ANSWER,text="变化")])
        draft = extract(SAMPLE)
        draft["requirements"][0]["confirmed"] = True
        self.assertEqual(call("plan", draft)[0],409)

    def test_model_gateway(self):
        candidate = dict(type="FR",description="颜色图不得复用主图",evidence_id="EV01",
                         role="运营",acceptance="已作主图的图片应被排除")
        def gateway(body):
            self.assertEqual(body["agent"],"C")
            self.assertIn(SAMPLE["question"],body["prompt"])
            self.assertEqual(body["evidence"], SAMPLE["evidence"])
            return dict(mode="mock",content=json.dumps([candidate]),model="test",
                        request_id="R01",elapsed_ms=0)
        self.assertEqual(extract(SAMPLE, gateway)["issues"][0]["issue_id"],"I01")
        candidate["evidence_id"]="unknown"
        self.assertEqual(call("extract",SAMPLE,gateway)[0],503)
        self.assertEqual(call("extract",SAMPLE,lambda x: None)[0],503)

    def test_handoff_and_irrelevant_quotes(self):
        examples = read(HERE / "handoff.json")
        for case in examples:
            self.assertEqual(extract(case["input"]), case["draft"])
        first = examples[0]
        self.assertEqual(plan(clarify(first["draft"], first["answers"])), first["planned"])
        unrelated = dict(SAMPLE, evidence=COPY["evidence"])
        self.assertEqual(extract(unrelated)["requirements"], [])
        question = dict(SAMPLE["evidence"][0], quote="颜色图可以复用主图吗？")
        self.assertEqual(extract(dict(SAMPLE, evidence=[question]))["requirements"], [])

    def test_http(self):
        urlopen = build_opener(ProxyHandler({})).open
        with make_server("127.0.0.1",0,app,handler_class=Quiet) as server:
            thread = Thread(target=server.serve_forever,daemon=True)
            thread.start()
            host = f"http://127.0.0.1:{server.server_port}"
            try:
                for path in ["/", "/sample.json", "/panel.js","/cases.json"]:
                    with urlopen(host+path, timeout=3) as response:
                        self.assertEqual(response.status,200)
                body = SAMPLE
                for step in ("extract","analyze","plan"):
                    req = Request(host+"/api/v1/requirements/"+step, json.dumps(body).encode(),
                                  {"Content-Type":"application/json"})
                    with urlopen(req,timeout=3) as response:
                        body = json.load(response)
                self.assertEqual(body,plan(extract(SAMPLE)))
                with self.assertRaises(HTTPError) as caught:
                    urlopen(host+"/api/v1/requirements/extract",b"{",timeout=3)
                self.assertEqual(caught.exception.code,400)
                caught.exception.close()
            finally:
                server.shutdown()
                thread.join()
