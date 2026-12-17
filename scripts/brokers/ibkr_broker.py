"""Interactive Brokers through TWS or IB Gateway, paper account only (pip install ib_async).

Run TWS / Gateway logged in to your PAPER account with the API enabled. Defaults: 127.0.0.1:7497
(TWS paper; Gateway paper is 4002). The adapter refuses any account whose id doesn't start with "DU"
(IBKR paper accounts) and the live ports 7496 / 4001.
"""
from __future__ import annotations

from .base import Broker, LiveTradingRefused

LIVE_PORTS = {7496, 4001}


class IBKRBroker(Broker):
    name = "ibkr"

    def __init__(self, cfg):
        super().__init__(cfg)
        from ib_async import IB

        s = self.settings()
        host, port, cid = s.get("host", "127.0.0.1"), int(s.get("port", 7497)), int(s.get("client_id", 17))
        if port in LIVE_PORTS:
            raise LiveTradingRefused(f"Port {port} is an IBKR live port. Use 7497 (TWS paper) or 4002 (Gateway paper).")
        self.ib = IB()
        self.ib.connect(host, port, clientId=cid, timeout=15)
        accts = self.ib.managedAccounts()
        if not accts or not all(a.startswith("DU") for a in accts):
            self.ib.disconnect()
            raise LiveTradingRefused(f"Connected accounts {accts} are not IBKR paper accounts (DU...).")
        self.acct = s.get("account") or accts[0]

    def __del__(self):
        try:
            self.ib.disconnect()
        except Exception:
            pass

    def _summary(self):
        return {v.tag: v.value for v in self.ib.accountSummary(self.acct) if v.currency in ("USD", "BASE", "")}

    def account(self):
        s = self._summary()
        prev = s.get("PreviousDayEquityWithLoanValue")
        return {"equity": float(s["NetLiquidation"]), "last_equity": float(prev) if prev else None,
                "cash": float(s.get("TotalCashValue", 0)), "buying_power": float(s.get("BuyingPower", 0)),
                "trading_blocked": False}

    def positions(self):
        out = {}
        for p in self.ib.portfolio(self.acct):
            if p.contract.secType != "STK" or not p.position:
                continue
            cost = p.averageCost * p.position
            out[p.contract.symbol] = {"qty": float(p.position), "market_value": float(p.marketValue),
                                      "avg_entry": float(p.averageCost),
                                      "unrealized_pl_pct": round(p.unrealizedPNL / cost * 100, 2) if cost else 0}
        return out

    def _open_trades(self, symbol=None):
        return [t for t in self.ib.openTrades()
                if t.contract.secType == "STK" and (symbol is None or t.contract.symbol == symbol)]

    def open_orders(self):
        out = []
        for t in self._open_trades():
            o = t.order
            out.append({"id": str(o.orderId), "symbol": t.contract.symbol, "side": o.action.lower(),
                        "qty": float(o.totalQuantity), "type": o.orderType,
                        "limit": o.lmtPrice if o.orderType == "LMT" else None,
                        "stop": o.auxPrice if o.orderType == "STP" else None,
                        "filled_qty": float(t.orderStatus.filled or 0)})
        return out

    def _contract(self, symbol):
        from ib_async import Stock

        c = Stock(symbol, "SMART", "USD")
        self.ib.qualifyContracts(c)
        return c

    def submit_entry(self, symbol, qty, limit, stop, take_profit, client_id):
        from ib_async import LimitOrder, StopOrder

        c = self._contract(symbol)
        if take_profit:
            legs = list(self.ib.bracketOrder("BUY", qty, round(limit, 2), round(take_profit, 2), round(stop, 2)))
        else:
            parent = LimitOrder("BUY", qty, round(limit, 2), orderId=self.ib.client.getReqId(), transmit=False)
            sl = StopOrder("SELL", qty, round(stop, 2), parentId=parent.orderId, transmit=True)
            legs = [parent, sl]
        for o in legs:
            o.tif, o.orderRef, o.account = "GTC", client_id, self.acct
        trades = [self.ib.placeOrder(c, o) for o in legs]
        self.ib.sleep(1)
        return {"id": str(legs[0].orderId), "status": trades[0].orderStatus.status}

    def submit_exit(self, symbol, qty, limit, client_id):
        from ib_async import LimitOrder, MarketOrder

        for t in self._open_trades(symbol):
            self.ib.cancelOrder(t.order)
        o = LimitOrder("SELL", qty, round(limit, 2)) if limit else MarketOrder("SELL", qty)
        o.tif, o.orderRef, o.account = "DAY", client_id, self.acct
        t = self.ib.placeOrder(self._contract(symbol), o)
        self.ib.sleep(1)
        return {"id": str(o.orderId), "status": t.orderStatus.status}
