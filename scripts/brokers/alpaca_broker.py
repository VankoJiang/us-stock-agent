"""Alpaca, paper endpoint only. Needs ALPACA_API_KEY / ALPACA_SECRET_KEY (paper keys) in .env."""
from __future__ import annotations

import os

from common import load_env

from .base import Broker


def _v(x):
    return getattr(x, "value", x)


class AlpacaBroker(Broker):
    name = "alpaca"

    def __init__(self, cfg):
        super().__init__(cfg)
        load_env()
        key, secret = os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY")
        if not key or not secret:
            raise RuntimeError("Missing ALPACA_API_KEY / ALPACA_SECRET_KEY in .env (paper keys).")
        from alpaca.trading.client import TradingClient

        self.client = TradingClient(key, secret, paper=True)  # hard-coded paper endpoint

    def account(self):
        a = self.client.get_account()
        return {"equity": float(a.equity), "last_equity": float(a.last_equity), "cash": float(a.cash),
                "buying_power": float(a.buying_power), "trading_blocked": bool(a.trading_blocked)}

    def positions(self):
        return {p.symbol: {"qty": float(p.qty), "market_value": float(p.market_value),
                           "avg_entry": float(p.avg_entry_price),
                           "unrealized_pl_pct": round(float(p.unrealized_plpc) * 100, 2)}
                for p in self.client.get_all_positions()}

    def _open(self, symbol=None):
        from alpaca.trading.enums import QueryOrderStatus
        from alpaca.trading.requests import GetOrdersRequest

        req = GetOrdersRequest(status=QueryOrderStatus.OPEN, nested=False,
                               symbols=[symbol] if symbol else None)
        return self.client.get_orders(req)

    def open_orders(self):
        return [{"id": str(o.id), "symbol": o.symbol, "side": str(_v(o.side)), "qty": float(o.qty or 0),
                 "type": str(_v(o.type)), "limit": o.limit_price and float(o.limit_price),
                 "stop": o.stop_price and float(o.stop_price), "filled_qty": float(o.filled_qty or 0)}
                for o in self._open()]

    def submit_entry(self, symbol, qty, limit, stop, take_profit, client_id):
        from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce
        from alpaca.trading.requests import LimitOrderRequest, StopLossRequest, TakeProfitRequest

        kw = dict(symbol=symbol, qty=qty, side=OrderSide.BUY, time_in_force=TimeInForce.GTC,
                  limit_price=round(limit, 2), client_order_id=client_id,
                  stop_loss=StopLossRequest(stop_price=round(stop, 2)))
        if take_profit:
            kw.update(order_class=OrderClass.BRACKET,
                      take_profit=TakeProfitRequest(limit_price=round(take_profit, 2)))
        else:
            kw.update(order_class=OrderClass.OTO)
        o = self.client.submit_order(LimitOrderRequest(**kw))
        return {"id": str(o.id), "status": str(_v(o.status))}

    def submit_exit(self, symbol, qty, limit, client_id):
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import LimitOrderRequest, MarketOrderRequest

        for o in self._open(symbol):
            self.client.cancel_order_by_id(o.id)
        if limit:
            req = LimitOrderRequest(symbol=symbol, qty=qty, side=OrderSide.SELL, time_in_force=TimeInForce.DAY,
                                    limit_price=round(limit, 2), client_order_id=client_id)
        else:
            req = MarketOrderRequest(symbol=symbol, qty=qty, side=OrderSide.SELL,
                                     time_in_force=TimeInForce.DAY, client_order_id=client_id)
        o = self.client.submit_order(req)
        return {"id": str(o.id), "status": str(_v(o.status))}
