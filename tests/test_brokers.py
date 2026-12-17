"""Simulator fills and paper-only guards for every adapter. No network, no keys."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from brokers import LiveTradingRefused, get_broker  # noqa: E402
from brokers.sim import SimBroker  # noqa: E402
from test_risk import CFG  # noqa: E402


class FakePrices:
    def __init__(self, last, bars):
        self._last, self._bars = last, bars  # bars: {sym: [(date, o, h, l, c)]}

    def last(self, symbols):
        return {s: self._last[s] for s in symbols if s in self._last}

    def bars(self, symbol, after):
        return [b for b in self._bars.get(symbol, []) if b[0] > after]


def sim(prices, today, path):
    cfg = copy.deepcopy(CFG); cfg["broker"] = {"name": "sim", "paper": True, "sim": {"starting_cash": 100_000}}
    return SimBroker(cfg, prices=prices, today=today, path=path)


class TestSim(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "sim.json"

    def test_marketable_buy_fills_now_and_stop_fires_later(self):
        p = FakePrices({"AAPL": 100.0}, {"AAPL": [("2026-12-02", 99, 101, 98, 100), ("2026-12-03", 97, 97, 90, 91)]})
        b = sim(p, "2026-12-01", self.path)
        r = b.submit_entry("AAPL", 10, 101.0, 95.0, 110.0, "c1")
        self.assertEqual(r["status"], "filled")
        self.assertEqual(b.positions()["AAPL"]["qty"], 10)
        self.assertAlmostEqual(b.account()["cash"], 99_000)
        p._last["AAPL"] = 91.0
        b2 = sim(p, "2026-12-04", self.path)      # next run replays bars: 12-03 low 90 hits the 95 stop
        self.assertNotIn("AAPL", b2.positions())
        self.assertAlmostEqual(b2.account()["cash"], 99_000 + 10 * 95.0)
        self.assertEqual([o for o in b2.open_orders()], [])  # take-profit cancelled

    def test_gap_down_fills_stop_at_open(self):
        p = FakePrices({"AAPL": 100.0}, {"AAPL": [("2026-12-02", 90, 92, 88, 91)]})
        b = sim(p, "2026-12-01", self.path)
        b.submit_entry("AAPL", 10, 100.0, 95.0, None, "c1")
        b2 = sim(p, "2026-12-03", self.path)
        self.assertAlmostEqual(b2.account()["cash"], 100_000 - 1000 + 900)

    def test_resting_limit_then_take_profit(self):
        p = FakePrices({"AAPL": 100.0}, {"AAPL": [("2026-12-02", 99, 99, 96, 97), ("2026-12-03", 104, 112, 103, 111)]})
        b = sim(p, "2026-12-01", self.path)
        self.assertEqual(b.submit_entry("AAPL", 10, 97.0, 92.0, 110.0, "c1")["status"], "open")
        self.assertAlmostEqual(b.open_buy_value(), 970.0)
        b2 = sim(p, "2026-12-04", self.path)
        self.assertNotIn("AAPL", b2.positions())
        self.assertAlmostEqual(b2.account()["cash"], 100_000 - 970 + 1100)

    def test_exit_cancels_legs_and_sells(self):
        p = FakePrices({"AAPL": 100.0}, {})
        b = sim(p, "2026-12-01", self.path)
        b.submit_entry("AAPL", 10, 100.0, 95.0, 110.0, "c1")
        r = b.submit_exit("AAPL", 10, None, "c2")
        self.assertEqual(r["status"], "filled")
        self.assertEqual(b.open_orders(), [])
        self.assertAlmostEqual(b.account()["cash"], 100_000)

    def test_last_equity_is_prior_day(self):
        p = FakePrices({"AAPL": 100.0}, {})
        b = sim(p, "2026-12-01", self.path)
        b.submit_entry("AAPL", 10, 100.0, 95.0, None, "c1")
        b.account()
        p._last["AAPL"] = 90.0
        a = sim(p, "2026-12-02", self.path).account()
        self.assertAlmostEqual(a["last_equity"], 100_000)
        self.assertAlmostEqual(a["equity"], 99_900)


class TestPaperOnly(unittest.TestCase):
    def cfg(self, name, paper=False, **extra):
        c = copy.deepcopy(CFG); c["broker"] = {"name": name, "paper": paper, **extra}
        return c

    def test_every_adapter_refuses_live(self):
        for name in ("sim", "alpaca", "tradier", "ibkr"):
            with self.assertRaises(LiveTradingRefused, msg=name):
                get_broker(self.cfg(name))

    def test_ibkr_refuses_live_ports(self):
        try:
            import ib_async  # noqa: F401
        except ImportError:
            self.skipTest("ib_async not installed")
        with self.assertRaises(LiveTradingRefused):
            get_broker(self.cfg("ibkr", paper=True, ibkr={"port": 7496}))

    def test_tradier_uses_sandbox(self):
        from brokers import tradier_broker
        self.assertTrue(tradier_broker.SANDBOX.startswith("https://sandbox.tradier.com"))

    def test_unknown_broker(self):
        with self.assertRaises(ValueError):
            get_broker(self.cfg("robinhood", paper=True))


if __name__ == "__main__":
    unittest.main()
