"""Local paper broker. No account or keys: fills are simulated from daily prices (yfinance).

Rules (deliberately conservative):
- A buy limit at or above the last price fills at once at the last price; otherwise it fills on the
  first later daily bar whose low reaches the limit, at min(open, limit).
- Stop / take-profit legs activate after the entry fills and are checked from the next bar on.
  Stop fills at min(open, stop); take-profit at max(open, target). Both in one bar: the stop wins.
- Sells: market fills at once at the last price; a limit at or below the last price fills at once,
  otherwise on the first later bar whose high reaches it.
No commissions; no partial fills; daily bars only, so intraday order is unknown.
State lives in state/sim.json. Delete it to reset the account.
"""
from __future__ import annotations

import json
import uuid
from datetime import date

from common import STATE

from .base import Broker

SIM_FILE = STATE / "sim.json"


class YFinancePrices:
    def last(self, symbols):
        import yfinance as yf

        if not symbols:
            return {}
        c = yf.download(sorted(set(symbols)), period="5d", interval="1d", auto_adjust=False,
                        progress=False)["Close"]
        if hasattr(c, "columns"):
            return {s: float(c[s].dropna().iloc[-1]) for s in c.columns if c[s].notna().any()}
        return {symbols[0]: float(c.dropna().iloc[-1])}

    def bars(self, symbol, after):
        """Daily bars strictly after `after` (YYYY-MM-DD): [(date, open, high, low, close)]."""
        import yfinance as yf

        h = yf.Ticker(symbol).history(start=after, interval="1d", auto_adjust=False)
        return [(i.date().isoformat(), float(r.Open), float(r.High), float(r.Low), float(r.Close))
                for i, r in h.iterrows() if i.date().isoformat() > after]


class SimBroker(Broker):
    name = "sim"

    def __init__(self, cfg, prices=None, today=None, path=None):
        super().__init__(cfg)
        self.prices = prices or YFinancePrices()
        self.today = today or date.today().isoformat()
        self.path = path or SIM_FILE
        if self.path.exists():
            self.s = json.loads(self.path.read_text())
        else:
            cash = float(self.settings().get("starting_cash", 100_000))
            self.s = {"starting_cash": cash, "cash": cash, "positions": {}, "orders": [], "equity": {}}
        self._last = None
        self._sync()

    # ---------- persistence ----------
    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.s, indent=2))

    def _last_prices(self):
        if self._last is None:
            syms = set(self.s["positions"]) | {o["symbol"] for o in self.s["orders"] if o["status"] == "open"}
            self._last = self.prices.last(sorted(syms)) if syms else {}
        return self._last

    # ---------- fills ----------
    def _fill(self, o, px, when):
        o.update(status="filled", fill_price=round(px, 4), filled_on=when)
        sym, qty = o["symbol"], o["qty"]
        pos = self.s["positions"].get(sym, {"qty": 0, "avg": 0.0})
        if o["side"] == "buy":
            self.s["cash"] -= qty * px
            new_qty = pos["qty"] + qty
            pos = {"qty": new_qty, "avg": (pos["qty"] * pos["avg"] + qty * px) / new_qty}
        else:
            qty = min(qty, pos["qty"])
            o["qty"] = qty
            self.s["cash"] += qty * px
            pos = {"qty": pos["qty"] - qty, "avg": pos["avg"]}
        if pos["qty"] > 0:
            self.s["positions"][sym] = pos
        else:
            self.s["positions"].pop(sym, None)
        for x in self.s["orders"]:
            if x["status"] == "waiting" and x.get("parent") == o["id"]:
                x.update(status="open", placed=when)            # activate legs after entry fills
            if x["status"] == "open" and o.get("oco") and x.get("oco") == o["oco"] and x is not o:
                x["status"] = "cancelled"                       # one leg filled: cancel the other

    def _try_bars(self, o):
        for d, op, hi, lo, _ in self.prices.bars(o["symbol"], o["placed"]):
            if o["status"] != "open":
                return
            if o["role"] == "entry" and lo <= o["limit"]:
                self._fill(o, min(op, o["limit"]), d)
            elif o["role"] in ("stop", "tp"):
                legs = [x for x in self.s["orders"] if x.get("oco") == o["oco"] and x["status"] == "open"]
                stop = next((x for x in legs if x["role"] == "stop"), None)
                tp = next((x for x in legs if x["role"] == "tp"), None)
                if stop and lo <= stop["stop"]:
                    self._fill(stop, min(op, stop["stop"]), d)
                elif tp and hi >= tp["limit"]:
                    self._fill(tp, max(op, tp["limit"]), d)
            elif o["role"] == "exit" and o.get("limit") and hi >= o["limit"]:
                self._fill(o, max(op, o["limit"]), d)

    def _sync(self):
        for o in list(self.s["orders"]):
            if o["status"] == "open" and o["placed"] < self.today:
                self._try_bars(o)
        self._save()

    # ---------- interface ----------
    def account(self):
        last = self._last_prices()
        equity = self.s["cash"] + sum(p["qty"] * last.get(s, p["avg"]) for s, p in self.s["positions"].items())
        prior = [v for d, v in sorted(self.s["equity"].items()) if d < self.today]
        self.s["equity"][self.today] = round(equity, 2)
        self._save()
        return {"equity": equity, "last_equity": prior[-1] if prior else self.s["starting_cash"],
                "cash": self.s["cash"], "buying_power": self.s["cash"], "trading_blocked": False}

    def positions(self):
        last = self._last_prices()
        out = {}
        for s, p in self.s["positions"].items():
            px = last.get(s, p["avg"])
            out[s] = {"qty": p["qty"], "market_value": p["qty"] * px, "avg_entry": p["avg"],
                      "unrealized_pl_pct": round((px / p["avg"] - 1) * 100, 2)}
        return out

    def open_orders(self):
        return [{"id": o["id"], "symbol": o["symbol"], "side": o["side"], "qty": o["qty"],
                 "type": "stop" if o["role"] == "stop" else ("market" if not o.get("limit") else "limit"),
                 "limit": o.get("limit"), "stop": o.get("stop"), "filled_qty": 0, "role": o["role"],
                 "status": o["status"]}
                for o in self.s["orders"] if o["status"] in ("open", "waiting")]

    def _new(self, **kw):
        o = {"id": uuid.uuid4().hex[:10], "placed": self.today, "status": "open", **kw}
        self.s["orders"].append(o)
        return o

    def submit_entry(self, symbol, qty, limit, stop, take_profit, client_id):
        oco = uuid.uuid4().hex[:8]
        e = self._new(client_id=client_id, symbol=symbol, side="buy", qty=qty, limit=limit, role="entry")
        self._new(symbol=symbol, side="sell", qty=qty, stop=stop, role="stop", parent=e["id"], oco=oco,
                  status="waiting")
        if take_profit:
            self._new(symbol=symbol, side="sell", qty=qty, limit=take_profit, role="tp", parent=e["id"],
                      oco=oco, status="waiting")
        self._last = None
        px = self._last_prices().get(symbol)
        if px is not None and limit >= px:
            self._fill(e, px, self.today)
        self._save()
        return {"id": e["id"], "status": e["status"]}

    def submit_exit(self, symbol, qty, limit, client_id):
        for o in self.s["orders"]:
            if o["symbol"] == symbol and o["status"] in ("open", "waiting"):
                o["status"] = "cancelled"
        x = self._new(client_id=client_id, symbol=symbol, side="sell", qty=qty, limit=limit, role="exit")
        px = self._last_prices().get(symbol)
        if px is not None and (not limit or limit <= px):
            self._fill(x, px, self.today)
        self._save()
        return {"id": x["id"], "status": x["status"]}
