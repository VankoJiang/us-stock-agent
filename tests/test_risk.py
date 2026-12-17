"""Offline tests for the hard risk limits, regime and emotion guard. No network, no keys."""
import copy
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from common import classify_regime, load_config  # noqa: E402
from risk_check import check_order, guard_decide  # noqa: E402

CFG = load_config()


def ctx(**kw):
    base = {"equity": 100_000, "last_equity": 100_000, "cash": 100_000, "buying_power": 200_000,
            "trading_blocked": False, "positions": {}, "price": 190.0, "avg_dollar_volume": 5e9,
            "regime": "neutral", "orders_today": 0, "peak_equity": 100_000, "open_buy_value": 0.0,
            "kill_switch": False}
    base.update(kw)
    return base


def buy(**kw):
    o = {"symbol": "AAPL", "side": "buy", "qty": 50, "limit_price": 190.0, "stop_price": 178.0,
         "take_profit": 214.0}
    o.update(kw)
    return o


def violations(order, c, cfg=CFG):
    r = check_order(order, c, cfg)
    return r["ok"], " | ".join(r["violations"])


class TestBuys(unittest.TestCase):
    def test_valid_buy_passes(self):
        ok, why = violations(buy(), ctx())
        self.assertTrue(ok, why)

    def test_not_on_watchlist(self):
        self.assertIn("not on the watchlist", violations(buy(symbol="GME"), ctx())[1])

    def test_stop_required(self):
        self.assertIn("needs a stop_price", violations(buy(stop_price=None), ctx())[1])

    def test_no_market_orders(self):
        self.assertIn("limit_price", violations(buy(limit_price=None), ctx())[1])

    def test_fractional_qty_refused(self):
        self.assertIn("whole number", violations(buy(qty=2.5), ctx())[1])

    def test_too_big(self):
        ok, why = violations(buy(qty=100), ctx())
        self.assertFalse(ok)
        self.assertIn("% of equity; max 10", why)
        self.assertIn("Risk $1,200 exceeds 1.0%", why)

    def test_stop_too_far(self):
        self.assertIn("max_stop_distance_pct", violations(buy(qty=10, stop_price=170.0), ctx())[1])

    def test_limit_far_from_price(self):
        self.assertIn("more than 5% away", violations(buy(limit_price=210.0, stop_price=200.0, take_profit=230.0), ctx())[1])

    def test_regime_caps_exposure(self):
        pos = {"MSFT": {"qty": 100, "market_value": 65_000}}
        self.assertTrue(violations(buy(), ctx(positions=pos, regime="risk_on", cash=35_000))[0])
        self.assertIn("neutral cap is 70", violations(buy(), ctx(positions=pos, cash=35_000))[1])
        small = {"MSFT": {"qty": 50, "market_value": 35_000}}
        self.assertIn("risk_off cap is 40", violations(buy(), ctx(positions=small, regime="risk_off"))[1])

    def test_unknown_regime_treated_as_risk_off(self):
        small = {"MSFT": {"qty": 50, "market_value": 35_000}}
        self.assertFalse(violations(buy(), ctx(positions=small, regime=None))[0])

    def test_cash(self):
        self.assertIn("exceeds available cash", violations(buy(), ctx(cash=5_000))[1])

    def test_open_buys_count_toward_cash_and_exposure(self):
        self.assertIn("open buys", violations(buy(), ctx(cash=12_000, open_buy_value=5_000))[1])

    def test_daily_loss_halts_buys(self):
        self.assertIn("daily loss limit", violations(buy(), ctx(last_equity=103_000))[1])

    def test_drawdown_halts_buys(self):
        self.assertIn("Drawdown", violations(buy(), ctx(peak_equity=115_000))[1])

    def test_orders_per_day(self):
        self.assertIn("max 5", violations(buy(), ctx(orders_today=5))[1])

    def test_max_open_positions(self):
        pos = {s: {"qty": 1, "market_value": 1_000} for s in ["MSFT", "NVDA", "AMZN", "GOOGL", "META", "JPM", "XOM", "COST"]}
        self.assertIn("max_open_positions", violations(buy(), ctx(positions=pos))[1])

    def test_illiquid_or_cheap(self):
        self.assertIn("avg dollar volume", violations(buy(), ctx(avg_dollar_volume=1e6))[1])
        self.assertIn("min_price", violations(buy(qty=1, limit_price=4.0, stop_price=3.8, take_profit=5.0), ctx(price=4.0))[1])

    def test_kill_switch(self):
        self.assertIn("Kill switch", violations(buy(), ctx(kill_switch=True))[1])

    def test_day_mode_refused(self):
        cfg = copy.deepcopy(CFG); cfg["mode"] = "day"
        self.assertIn("Only swing", violations(buy(), ctx(), cfg)[1])


class TestSells(unittest.TestCase):
    pos = {"AAPL": {"qty": 50, "market_value": 9_500}}

    def test_sell_allowed_during_loss_halt(self):
        sell = {"symbol": "AAPL", "side": "sell", "qty": 50, "limit_price": 189.0}
        ok, why = violations(sell, ctx(positions=self.pos, last_equity=110_000, peak_equity=130_000))
        self.assertTrue(ok, why)

    def test_no_shorting(self):
        sell = {"symbol": "AAPL", "side": "sell", "qty": 60, "limit_price": 189.0}
        self.assertIn("exceeds position", violations(sell, ctx(positions=self.pos))[1])
        self.assertIn("No AAPL position", violations(sell, ctx())[1])

    def test_kill_switch_blocks_sells_too(self):
        sell = {"symbol": "AAPL", "side": "sell", "qty": 10, "limit_price": 189.0}
        self.assertFalse(violations(sell, ctx(positions=self.pos, kill_switch=True))[0])


class TestRegime(unittest.TestCase):
    def test_high_vix_is_risk_off(self):
        self.assertEqual(classify_regime(35, 30, True, 80)["regime"], "risk_off")

    def test_backwardation_is_risk_off(self):
        self.assertEqual(classify_regime(22, 21, True, 60)["regime"], "risk_off")

    def test_calm_uptrend_is_risk_on(self):
        self.assertEqual(classify_regime(14, 17, True, 70)["regime"], "risk_on")

    def test_mixed_is_neutral(self):
        self.assertEqual(classify_regime(19, 21, True, 60)["regime"], "neutral")


class TestEmotionGuard(unittest.TestCase):
    t0 = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)

    def looser(self, **risk):
        cfg = copy.deepcopy(CFG); cfg["risk"].update(risk); return cfg

    def test_first_run_stores_limits(self):
        eff, state, note = guard_decide(CFG, None, -500, self.t0)
        self.assertIsNone(note)
        self.assertEqual(state["limits"]["risk"]["max_position_pct"], 10)

    def test_loosening_after_loss_is_held_then_released(self):
        _, state, _ = guard_decide(CFG, None, -500, self.t0)
        loose = self.looser(max_position_pct=25)
        eff, state, note = guard_decide(loose, state, 0, self.t0 + timedelta(hours=2))
        self.assertIn("Emotion guard", note)
        self.assertEqual(eff["risk"]["max_position_pct"], 10)
        self.assertFalse(check_order(buy(qty=100, stop_price=185.0, take_profit=200.0), ctx(), eff)["ok"])
        eff, state, note = guard_decide(loose, state, 0, self.t0 + timedelta(hours=25))
        self.assertIsNone(note)
        self.assertEqual(eff["risk"]["max_position_pct"], 25)

    def test_switch_to_auto_after_loss_is_held(self):
        _, state, _ = guard_decide(CFG, None, -500, self.t0)
        auto = copy.deepcopy(CFG); auto["approval"] = "auto"
        eff, _, note = guard_decide(auto, state, 0, self.t0 + timedelta(hours=1))
        self.assertEqual(eff["approval"], "manual")
        self.assertIn("manual -> auto", note)

    def test_tightening_is_immediate(self):
        _, state, _ = guard_decide(CFG, None, -500, self.t0)
        tight = self.looser(max_position_pct=5)
        eff, _, note = guard_decide(tight, state, -100, self.t0 + timedelta(hours=1))
        self.assertIsNone(note)
        self.assertEqual(eff["risk"]["max_position_pct"], 5)

    def test_loosening_without_loss_is_fine(self):
        _, state, _ = guard_decide(CFG, None, 300, self.t0)
        eff, _, note = guard_decide(self.looser(max_position_pct=15), state, 200, self.t0 + timedelta(hours=1))
        self.assertIsNone(note)
        self.assertEqual(eff["risk"]["max_position_pct"], 15)


if __name__ == "__main__":
    unittest.main()
