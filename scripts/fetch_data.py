#!/usr/bin/env python3
"""Market data for the agent, as JSON.

  python scripts/fetch_data.py market            # VIX, VIX3M, SPY trend, breadth -> regime
  python scripts/fetch_data.py account           # equity, cash, positions, open orders (Alpaca paper)
  python scripts/fetch_data.py scan              # one-line technicals for every watchlist ticker
  python scripts/fetch_data.py ticker AAPL       # technicals, fundamentals, earnings date, news
"""
from __future__ import annotations

import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from common import KILL_FILE, account_snapshot, emit, load_config, market_regime, trading_client  # noqa: E402


def rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)


def atr(h, n=14):
    import pandas as pd

    prev = h["Close"].shift()
    tr = pd.concat([h["High"] - h["Low"], (h["High"] - prev).abs(), (h["Low"] - prev).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def technicals(h) -> dict:
    c = h["Close"]
    last = float(c.iloc[-1])

    def pct(a, b):
        return round((a / b - 1) * 100, 2) if b else None

    sma = {n: float(c.rolling(n).mean().iloc[-1]) for n in (20, 50, 200) if len(c) >= n}
    a = float(atr(h).iloc[-1])
    tail20 = h.tail(20)
    return {
        "price": round(last, 2),
        "chg_1d_pct": pct(last, float(c.iloc[-2])),
        "chg_5d_pct": pct(last, float(c.iloc[-6])) if len(c) > 6 else None,
        "chg_20d_pct": pct(last, float(c.iloc[-21])) if len(c) > 21 else None,
        "vs_sma20_pct": pct(last, sma.get(20)), "vs_sma50_pct": pct(last, sma.get(50)),
        "vs_sma200_pct": pct(last, sma.get(200)),
        "rsi14": round(float(rsi(c).iloc[-1]), 1),
        "atr14": round(a, 2), "atr14_pct": round(a / last * 100, 2),
        "high_52w": round(float(c.tail(252).max()), 2), "low_52w": round(float(c.tail(252).min()), 2),
        "avg_dollar_volume_20d": round(float((tail20["Close"] * tail20["Volume"]).mean())),
        "vol_vs_20d_avg": round(float(h["Volume"].iloc[-1] / tail20["Volume"].mean()), 2),
    }


def cmd_market(cfg):
    emit(market_regime(cfg["watchlist"]))


def cmd_account(cfg):
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest

    client = trading_client()
    snap = account_snapshot(client)
    orders = client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN, nested=True))
    snap["open_orders"] = [
        {"id": str(o.id), "symbol": o.symbol, "side": str(o.side.value), "qty": o.qty, "type": str(o.type.value),
         "limit": o.limit_price, "stop": o.stop_price, "class": str(o.order_class.value),
         "submitted_at": o.submitted_at,
         "legs": [{"side": str(l.side.value), "type": str(l.type.value), "limit": l.limit_price,
                   "stop": l.stop_price} for l in (o.legs or [])]}
        for o in orders
    ]
    snap["day_pl_pct"] = round((snap["equity"] / snap["last_equity"] - 1) * 100, 2) if snap["last_equity"] else 0
    snap["kill_switch"] = KILL_FILE.exists()
    snap["approval_mode"] = cfg.get("approval")
    emit(snap)


def cmd_scan(cfg):
    import yfinance as yf

    data = yf.download(cfg["watchlist"], period="1y", interval="1d", auto_adjust=True,
                       progress=False, group_by="ticker")
    out = {}
    for s in cfg["watchlist"]:
        try:
            h = data[s].dropna()
            t = technicals(h)
            out[s] = {k: t[k] for k in ("price", "chg_1d_pct", "chg_20d_pct", "vs_sma50_pct",
                                        "vs_sma200_pct", "rsi14", "atr14_pct", "vol_vs_20d_avg")}
        except Exception as e:  # keep the scan going
            out[s] = {"error": str(e)}
    emit(out)


def cmd_ticker(cfg, symbol):
    import yfinance as yf

    t = yf.Ticker(symbol)
    h = t.history(period="1y", interval="1d", auto_adjust=True)
    if h.empty:
        emit({"symbol": symbol, "error": "no price data"})
        return
    info = {}
    try:
        info = t.info or {}
    except Exception:
        pass
    keys = ("shortName", "sector", "industry", "marketCap", "trailingPE", "forwardPE", "pegRatio",
            "priceToBook", "profitMargins", "revenueGrowth", "earningsGrowth", "debtToEquity",
            "freeCashflow", "recommendationKey", "targetMeanPrice", "shortPercentOfFloat")
    fundamentals = {k: info.get(k) for k in keys if info.get(k) is not None}
    earnings = None
    try:
        cal = t.calendar
        if isinstance(cal, dict) and cal.get("Earnings Date"):
            earnings = [str(d) for d in cal["Earnings Date"]]
    except Exception:
        pass
    news = []
    try:
        for n in (t.news or [])[:10]:
            c = n.get("content", n)
            news.append({
                "title": c.get("title"),
                "publisher": (c.get("provider") or {}).get("displayName") or c.get("publisher"),
                "published": c.get("pubDate") or c.get("providerPublishTime"),
                "summary": (c.get("summary") or "")[:300],
            })
    except Exception:
        pass
    emit({"symbol": symbol, "technicals": technicals(h), "fundamentals": fundamentals,
          "next_earnings": earnings, "news": news,
          "on_watchlist": symbol in cfg["watchlist"]})


def main():
    cfg = load_config()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "market"
    if cmd == "market":
        cmd_market(cfg)
    elif cmd == "account":
        cmd_account(cfg)
    elif cmd == "scan":
        cmd_scan(cfg)
    elif cmd == "ticker" and len(sys.argv) > 2:
        cmd_ticker(cfg, sys.argv[2].upper())
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
