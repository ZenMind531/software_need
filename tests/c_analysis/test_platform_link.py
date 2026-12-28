import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(all(importlib.util.find_spec(x) for x in ("pydantic", "requests")),
                     "install backend/requirements.txt for A/B integration")
class PlatformTests(unittest.TestCase):
    def setUp(self):
        from backend.modules.c_analysis.integration import build_agent
        from backend.shared import platform
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        env = patch.dict(os.environ, REQ_DB=str(root/"tasks.sqlite"), MODEL_MODE="mock")
        env.start()
        self.addCleanup(env.stop)
        platform.init()
        self.platform = platform
        self.agent = build_agent(root/"knowledge.sqlite")
        self.addCleanup(self.agent.knowledge.close)
        sample = json.loads((platform.ROOT/"contracts/examples/Task.json").read_text("utf8"))
        with platform.db() as con:
            con.execute("INSERT INTO tasks VALUES(?,0,?)", ("T01", json.dumps(sample)))

    def send(self, revision, action="run", **extra):
        return self.agent.handle_command("T01", dict(revision=revision, action=action, **extra))

    def test_real_rag_and_platform(self):
        from backend.modules.a_agent.errors import KnowledgeError
        first = self.send(0)
        self.assertEqual(first.state.status, "needs_answer", first.state)
        self.assertEqual(first.draft.requirements[0].evidence_ids, [first.search.evidence[0].evidence_id])
        self.assertIn("mock", first.draft.requirements[0].interpretation)
        with self.assertRaises(KnowledgeError) as stale:
            self.send(0)
        self.assertEqual(stale.exception.status_code, 409)
        self.send(1, "answer", issue_id=first.state.issue_id, text="优先侧面图")
        final = self.send(2)
        self.assertEqual(final.state.status, "needs_review", final.state)
        self.assertEqual(final.state.revision, 3)
        self.assertEqual(final.draft.issues[0].answer, "优先侧面图")
        self.assertEqual(final.draft.requirements[0].priority, "must")
        self.assertFalse(final.draft.requirements[0].confirmed)
        with self.assertRaises(KnowledgeError):
            self.send(3, "approve", reviewer="D")
        self.assertEqual(self.platform.load("T01")["state"]["revision"], 3)
        with self.platform.db() as con:
            events = [json.loads(x[0]) for x in con.execute("SELECT body FROM events")]
        self.assertEqual(sum(e["tool"]=="model.invoke" and e["agent"]=="C" for e in events), 2)
        self.assertTrue({"index","retrieve","extract","analyze","plan"} <= {e["step"] for e in events})

    def test_model_failure_and_retry(self):
        with patch.dict(os.environ, MODEL_MODE="live", MODEL_KEY="", MODEL_URL=""):
            failed = self.send(0)
        self.assertEqual(failed.state.status, "failed")
        self.assertEqual(failed.state.next_step, "extract")
        self.assertIsNone(failed.draft)
        self.send(1, "retry")
        self.assertEqual(self.send(2).state.status, "needs_answer")

    def test_gateway_live_format_without_network(self):
        def response(url, **kwargs):
            from unittest.mock import Mock
            evidence = json.loads(kwargs["json"]["messages"][0]["content"][0]["text"].split("证据：")[-1])
            item = dict(type="FR", description="颜色图不得复用主图", role="运营",
                        acceptance="已作主图的图片应被排除", evidence_id=evidence[0]["evidence_id"])
            return Mock(status_code=200, json=lambda: {"choices":[{"message":{"content":json.dumps([item])}}]})

        with patch.dict(os.environ, MODEL_MODE="live", MODEL_NAME="fixture",
                        MODEL_KEY="fixture-only", MODEL_URL="https://example.invalid"), \
             patch("backend.modules.b_platform.gateway.requests.post", side_effect=response) as post:
            task = self.send(0)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(task.state.status, "needs_answer")
        self.assertIn("live", task.draft.requirements[0].interpretation)
