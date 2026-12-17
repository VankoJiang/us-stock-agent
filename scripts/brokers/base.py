"""Broker interface. Every adapter returns plain dicts in these shapes, and must refuse live trading.

account()        -> {"equity", "last_equity" (or None), "cash", "buying_power", "trading_blocked"}
positions()      -> {SYMBOL: {"qty", "market_value", "avg_entry", "unrealized_pl_pct"}}
open_orders()    -> [{"id", "symbol", "side": "buy"/"sell", "qty", "type", "limit", "stop", "filled_qty"}]
submit_entry(symbol, qty, limit, stop, take_profit, client_id) -> {"id", "status"}
    A limit buy with a protective stop (and optional take-profit) held at the broker.
submit_exit(symbol, qty, limit, client_id) -> {"id", "status"}
    Cancels the symbol's open orders (to free shares held by stop legs), then sells.
"""
from __future__ import annotations


class LiveTradingRefused(RuntimeError):
    pass


class Broker:
    name = "base"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        if (cfg.get("broker") or {}).get("paper") is not True:
            raise LiveTradingRefused("Live trading is not supported. Set broker.paper: true.")

    def settings(self) -> dict:
        return (self.cfg.get("broker") or {}).get(self.name) or {}

    # --- required ---
    def account(self) -> dict: raise NotImplementedError
    def positions(self) -> dict: raise NotImplementedError
    def open_orders(self) -> list: raise NotImplementedError
    def submit_entry(self, symbol, qty, limit, stop, take_profit, client_id) -> dict: raise NotImplementedError
    def submit_exit(self, symbol, qty, limit, client_id) -> dict: raise NotImplementedError

    # --- shared ---
    def open_buy_value(self) -> float:
        total = 0.0
        for o in self.open_orders():
            if o["side"] == "buy" and o.get("limit") and not float(o.get("filled_qty") or 0):
                total += float(o["qty"]) * float(o["limit"])
        return total
