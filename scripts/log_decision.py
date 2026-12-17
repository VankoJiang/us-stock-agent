#!/usr/bin/env python3
"""Decision log and memory.

  python scripts/log_decision.py log --symbol AAPL --action buy --conviction 0.7 \
      --thesis "..." --analysts '{"technical":"...","news":"..."}' --regime neutral \
      --price 189.5 --entry 190 --stop 178 --target 215 [--order-ref usa-...]
  python scripts/log_decision.py recent [--days 30] [--symbol AAPL]
  python scripts/log_decision.py review              # score old decisions vs SPY, for reflection
  python scripts/log_decision.py lesson "text"       # append a lesson to memory/lessons.md
  python scripts/log_decision.py profile AAPL ["note"]   # read or append a ticker profile note
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from common import MEMORY, db, emit, fail, load_config, now  # noqa: E402


def cmd_log(a, con):
    if a.analysts:
        try:
            json.loads(a.analysts)
        except json.JSONDecodeError:
            fail("--analysts must be JSON")
    cur = con.execute(
        "INSERT INTO decisions (ts, symbol, action, conviction, thesis, analysts, regime, entry, stop, target, "
        "price_at_decision, order_ref) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (now().isoformat(), a.symbol.upper(), a.action, a.conviction, a.thesis, a.analysts, a.regime,
         a.entry, a.stop, a.target, a.price, a.order_ref),
    )
    con.commit()
    emit({"ok": True, "decision_id": cur.lastrowid})


def cmd_recent(a, con):
    since = (now() - timedelta(days=a.days)).isoformat()
    q, args = "SELECT * FROM decisions WHERE ts >= ?", [since]
    if a.symbol:
        q += " AND symbol = ?"; args.append(a.symbol.upper())
    rows = [dict(r) for r in con.execute(q + " ORDER BY ts DESC LIMIT 100", args)]
    orders = [dict(r) for r in con.execute(
        "SELECT ts, client_order_id, symbol, side, qty, limit_price, stop_price, status, approval "
        "FROM orders WHERE ts >= ? ORDER BY ts DESC LIMIT 100", (since,))]
    emit({"decisions": rows, "orders": orders})


def cmd_review(a, con):
    import yfinance as yf

    days = load_config().get("review", {}).get("outcome_after_days", 10)
    cutoff = (now() - timedelta(days=days)).isoformat()
    rows = [dict(r) for r in con.execute(
        "SELECT * FROM decisions WHERE reviewed_ts IS NULL AND ts <= ? AND action IN ('buy','sell') "
        "AND price_at_decision IS NOT NULL", (cutoff,))]
    if not rows:
        emit({"to_review": [], "note": f"No unreviewed buy/sell decisions older than {days} days."})
        return
    syms = sorted({r["symbol"] for r in rows} | {"SPY"})
    start = min(r["ts"][:10] for r in rows)
    closes = yf.download(syms, start=start, interval="1d", auto_adjust=True, progress=False)["Close"]
    out = []
    for r in rows:
        d = r["ts"][:10]
        try:
            px_now = float(closes[r["symbol"]].dropna().iloc[-1])
            spy = closes["SPY"].dropna()
            spy_ret = (float(spy.iloc[-1]) / float(spy[spy.index >= d].iloc[0]) - 1) * 100
        except Exception as e:
            out.append({"id": r["id"], "symbol": r["symbol"], "error": str(e)})
            continue
        ret = (px_now / r["price_at_decision"] - 1) * 100 * (1 if r["action"] == "buy" else -1)
        hit_stop = r["stop"] is not None and r["action"] == "buy" and \
            float(closes[r["symbol"]][closes.index >= d].min()) <= r["stop"]
        con.execute("UPDATE decisions SET outcome_pct=?, reviewed_ts=? WHERE id=?",
                    (round(ret, 2), now().isoformat(), r["id"]))
        out.append({"id": r["id"], "date": d, "symbol": r["symbol"], "action": r["action"],
                    "conviction": r["conviction"], "regime": r["regime"], "thesis": r["thesis"],
                    "return_pct": round(ret, 2), "spy_return_pct": round(spy_ret, 2),
                    "beat_spy": ret > spy_ret, "stop_touched": bool(hit_stop)})
    con.commit()
    emit({"to_review": out,
          "next": "Write 1-3 short, specific lessons with `log_decision.py lesson`, only where a pattern is clear."})


def cmd_lesson(a, con):
    path = MEMORY / "lessons.md"
    with open(path, "a") as f:
        f.write(f"- {now():%Y-%m-%d}: {a.text.strip()}\n")
    emit({"ok": True, "file": str(path)})


def cmd_profile(a, con):
    path = MEMORY / "tickers" / f"{a.symbol.upper()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if a.note:
        if not path.exists():
            path.write_text(f"# {a.symbol.upper()}\n\n")
        with open(path, "a") as f:
            f.write(f"- {now():%Y-%m-%d}: {a.note.strip()}\n")
    emit({"symbol": a.symbol.upper(), "profile": path.read_text() if path.exists() else ""})


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    lg = sub.add_parser("log")
    lg.add_argument("--symbol", required=True)
    lg.add_argument("--action", required=True, choices=["buy", "sell", "hold", "skip"])
    lg.add_argument("--conviction", type=float)
    lg.add_argument("--thesis", default="")
    lg.add_argument("--analysts", default=None, help="JSON object of analyst views")
    lg.add_argument("--regime")
    lg.add_argument("--price", type=float, help="price when the decision was made")
    lg.add_argument("--entry", type=float); lg.add_argument("--stop", type=float)
    lg.add_argument("--target", type=float); lg.add_argument("--order-ref")
    rc = sub.add_parser("recent")
    rc.add_argument("--days", type=int, default=30); rc.add_argument("--symbol")
    sub.add_parser("review")
    ls = sub.add_parser("lesson"); ls.add_argument("text")
    pf = sub.add_parser("profile"); pf.add_argument("symbol"); pf.add_argument("note", nargs="?")
    a = p.parse_args()
    con = db()
    {"log": cmd_log, "recent": cmd_recent, "review": cmd_review,
     "lesson": cmd_lesson, "profile": cmd_profile}[a.cmd](a, con)


if __name__ == "__main__":
    main()
