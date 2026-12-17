"""Order flow tests with the broker and live data mocked out. No network, no keys."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import common  # noqa: E402
import place_order  # noqa: E402
from test_risk import CFG, buy, ctx  # noqa: E402


class FlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.patches = [
            mock.patch.object(common, "STATE", self.tmp),
            mock.patch.object(common, "DB_PATH", self.tmp / "agent.db"),
            mock.patch.object(place_order, "PENDING_DIR", self.tmp / "pending"),
            mock.patch.object(place_order, "KILL_FILE", self.tmp / "KILL"),
            mock.patch.object(place_order, "live_context", side_effect=self.fake_live),
            mock.patch.object(place_order, "submit", side_effect=self.fake_submit),
        ]
        for p in self.patches:
            p.start()
        self.con = common.db()
        self.ctx = ctx()
        self.submitted = []
        self.broker_fails = False

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def fake_live(self, symbol, cfg):
        return copy.deepcopy(self.ctx), cfg

    def fake_submit(self, order, coid):
        if self.broker_fails:
            raise RuntimeError("broker down")
        self.submitted.append(coid)
        return SimpleNamespace(id="broker-1", status="accepted")

    def send(self, cfg=CFG, **kw):
        return place_order.checked_send(buy(), cfg, cfg["approval"], "usa-test-1", self.con, **kw)

    def statuses(self):
        return [r[0] for r in self.con.execute("SELECT status FROM orders ORDER BY id")]

    def test_manual_saves_pending_and_sends_nothing(self):
        code, out = self.send()
        self.assertEqual((code, out["status"]), (0, "pending_approval"))
        self.assertTrue((self.tmp / "pending" / "usa-test-1.json").exists())
        self.assertEqual(self.submitted, [])

    def test_approved_sends(self):
        code, out = self.send(approved=True)
        self.assertEqual((code, out["status"], out["sent"]), (0, "submitted", True))
        self.assertEqual(self.submitted, ["usa-test-1"])

    def test_approval_still_rechecks_risk(self):
        self.ctx["last_equity"] = 110_000  # big loss since the proposal
        code, out = self.send(approved=True)
        self.assertEqual((code, out["status"]), (1, "rejected_by_risk"))
        self.assertEqual(self.submitted, [])

    def test_context_file_cannot_send(self):
        f = self.tmp / "ctx.json"; f.write_text(json.dumps(self.ctx))
        code, out = self.send(ctx_file=str(f), approved=True)
        self.assertEqual(code, 2)
        self.assertEqual(self.submitted, [])

    def test_kill_file_beats_context(self):
        (self.tmp / "KILL").write_text("x")
        code, out = self.send(approved=True)
        self.assertEqual(code, 1)
        self.assertIn("Kill switch", " ".join(out["violations"]))

    def test_auto_needs_ack(self):
        auto = copy.deepcopy(CFG); auto["approval"] = "auto"
        code, out = self.send(cfg=auto)
        self.assertEqual(code, 2)
        self.assertEqual(self.submitted, [])
        self.ctx["risk_ack"] = True
        code, out = self.send(cfg=auto)
        self.assertEqual((code, out["status"]), (0, "submitted"))

    def test_broker_error_is_reported_not_raised(self):
        self.broker_fails = True
        code, out = self.send(approved=True)
        self.assertEqual((code, out["status"]), (3, "broker_error"))
        self.assertEqual(self.statuses(), ["broker_error"])


if __name__ == "__main__":
    unittest.main()
