"""Tradier, sandbox (paper) endpoint only. Needs TRADIER_TOKEN and TRADIER_ACCOUNT_ID (sandbox) in .env.
Uses the REST API directly; no extra package needed."""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

from common import load_env

from .base import Broker

SANDBOX = "https://sandbox.tradier.com/v1"  # hard-coded: never the live api.tradier.com
OPEN = {"open", "partially_filled", "pending"}


def _list(x):
    if not x or x == "null":
        return []
    return x if isinstance(x, list) else [x]


class TradierBroker(Broker):
    name = "tradier"

    def __init__(self, cfg):
        super().__init__(cfg)
        load_env()
        self.token, self.acct = os.environ.get("TRADIER_TOKEN"), os.environ.get("TRADIER_ACCOUNT_ID")
        if not self.token or not self.acct:
            raise RuntimeError("Missing TRADIER_TOKEN / TRADIER_ACCOUNT_ID in .env (sandbox).")

    def _req(self, method, path, params=None):
        url = f"{SANDBOX}{path}"
        data = None
        if params and method == "GET":
            url += "?" + urllib.parse.urlencode(params)
        elif params:
            data = urllib.parse.urlencode(params).encode()
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read().decode()
        return json.loads(body) if body else {}

    def _quotes(self, symbols):
        if not symbols:
            return {}
        q = self._req("GET", "/markets/quotes", {"symbols": ",".join(symbols)})
        return {x["symbol"]: float(x.get("last") or x.get("prevclose") or 0)
                for x in _list((q.get("quotes") or {}).get("quote"))}

    def account(self):
        b = self._req("GET", f"/accounts/{self.acct}/balances")["balances"]
        cash = float(b.get("total_cash") or 0)
        if b.get("account_type") == "margin":
            bp = float((b.get("margin") or {}).get("stock_buying_power") or cash)
        else:
            bp = float((b.get("cash") or {}).get("cash_available") or cash)
        return {"equity": float(b["total_equity"]), "last_equity": None,  # filled from local history
                "cash": min(cash, bp) if b.get("account_type") != "margin" else cash,
                "buying_power": bp, "trading_blocked": False}

    def positions(self):
        raw = _list((self._req("GET", f"/accounts/{self.acct}/positions").get("positions") or {}).get("position"))
        px = self._quotes([p["symbol"] for p in raw])
        out = {}
        for p in raw:
            qty, cost = float(p["quantity"]), float(p["cost_basis"])
            mv = qty * px.get(p["symbol"], 0)
            avg = cost / qty if qty else 0
            out[p["symbol"]] = {"qty": qty, "market_value": mv, "avg_entry": avg,
                                "unrealized_pl_pct": round((mv / cost - 1) * 100, 2) if cost else 0}
        return out

    def _open_raw(self):
        orders = _list((self._req("GET", f"/accounts/{self.acct}/orders").get("orders") or {}).get("order"))
        flat = []
        for o in orders:
            legs = _list(o.get("leg"))
            for x in (legs or [o]):
                if x.get("status") in OPEN:
                    flat.append(x)
        return flat

    def open_orders(self):
        return [{"id": str(o["id"]), "symbol": o["symbol"], "side": "buy" if o["side"].startswith("buy") else "sell",
                 "qty": float(o["quantity"]), "type": o["type"], "limit": o.get("price"),
                 "stop": o.get("stop_price"), "filled_qty": float(o.get("exec_quantity") or 0)}
                for o in self._open_raw()]

    def submit_entry(self, symbol, qty, limit, stop, take_profit, client_id):
        p = {"duration": "gtc", "tag": client_id[:255]}
        legs = [{"type": "limit", "side": "buy", "price": f"{limit:.2f}"}]
        if take_profit:
            p["class"] = "otoco"
            legs += [{"type": "limit", "side": "sell", "price": f"{take_profit:.2f}"},
                     {"type": "stop", "side": "sell", "stop": f"{stop:.2f}"}]
        else:
            p["class"] = "oto"
            legs += [{"type": "stop", "side": "sell", "stop": f"{stop:.2f}"}]
        for i, leg in enumerate(legs):
            p[f"symbol[{i}]"], p[f"quantity[{i}]"] = symbol, str(int(qty))
            for k, v in leg.items():
                p[f"{k}[{i}]"] = v
        r = self._req("POST", f"/accounts/{self.acct}/orders", p)["order"]
        return {"id": str(r["id"]), "status": r.get("status", "ok")}

    def submit_exit(self, symbol, qty, limit, client_id):
        for o in self._open_raw():
            if o["symbol"] == symbol:
                self._req("DELETE", f"/accounts/{self.acct}/orders/{o['id']}")
        p = {"class": "equity", "symbol": symbol, "side": "sell", "quantity": str(int(qty)),
             "duration": "day", "tag": client_id[:255]}
        p.update({"type": "limit", "price": f"{limit:.2f}"} if limit else {"type": "market"})
        r = self._req("POST", f"/accounts/{self.acct}/orders", p)["order"]
        return {"id": str(r["id"]), "status": r.get("status", "ok")}
