#!/usr/bin/env python3
"""The only way the agent trades. Runs the risk check, then (paper) Alpaca.

  Propose / place:
    python scripts/place_order.py --symbol AAPL --side buy --qty 10 --limit 190 --stop 178 [--take-profit 215] --reason "..."
      approval: manual -> saved as pending; nothing is sent until you approve it
      approval: auto   -> sent at once if the risk check passes and you have run acknowledge_risk.py

  Manual approval (run only when the user says yes to that order):
    python scripts/place_order.py --list
    python scripts/place_order.py --approve <id>     # re-checks risk with fresh data, then sends
    python scripts/place_order.py --reject <id>

  Dry run (risk check only, never sends):  add --dry-run, optionally with --context ctx.json
  (--context without --dry-run is refused, so a saved context can never send an order)
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime, timedelta

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from common import KILL_FILE, PENDING_DIR, db, emit, fail, load_config, now, trading_client  # noqa: E402
from risk_check import check_order, live_context  # noqa: E402


def log_order(con, order, status, approval, coid, broker_id=None, detail=None):
    con.execute(
        "INSERT OR REPLACE INTO orders (ts, client_order_id, symbol, side, qty, limit_price, stop_price, "
        "take_profit, status, approval, broker_order_id, detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (now().isoformat(), coid, order["symbol"], order["side"], order["qty"], order.get("limit_price"),
         order.get("stop_price"), order.get("take_profit"), status, approval, broker_id,
         json.dumps(detail, default=str) if detail is not None else None),
    )
    con.commit()


def submit(order: dict, coid: str):
    from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce
    from alpaca.trading.requests import (
        GetOrdersRequest, LimitOrderRequest, StopLossRequest, TakeProfitRequest,
    )
    from alpaca.trading.enums import QueryOrderStatus

    client = trading_client()
    sym = order["symbol"]
    if order["side"] == "sell":
        # Free shares held by this ticker's open stop / take-profit legs first.
        for o in client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[sym])):
            client.cancel_order_by_id(o.id)
        req = LimitOrderRequest(
            symbol=sym, qty=order["qty"], side=OrderSide.SELL, time_in_force=TimeInForce.DAY,
            limit_price=order["limit_price"], client_order_id=coid,
        ) if order.get("limit_price") else None
        if req is None:
            from alpaca.trading.requests import MarketOrderRequest
            req = MarketOrderRequest(symbol=sym, qty=order["qty"], side=OrderSide.SELL,
                                     time_in_force=TimeInForce.DAY, client_order_id=coid)
    else:
        kwargs = dict(
            symbol=sym, qty=order["qty"], side=OrderSide.BUY, time_in_force=TimeInForce.GTC,
            limit_price=round(order["limit_price"], 2), client_order_id=coid,
            stop_loss=StopLossRequest(stop_price=round(order["stop_price"], 2)),
        )
        if order.get("take_profit"):
            kwargs.update(order_class=OrderClass.BRACKET,
                          take_profit=TakeProfitRequest(limit_price=round(order["take_profit"], 2)))
        else:
            kwargs.update(order_class=OrderClass.OTO)
        req = LimitOrderRequest(**kwargs)
    return client.submit_order(req)


def checked_send(order, cfg, approval, coid, con, ctx_file=None, dry_run=False, approved=False):
    """Risk-check, then send / save as pending. Returns (exit_code, payload). Never sends on a saved context."""
    if ctx_file:
        if not dry_run:
            return 2, {"ok": False, "error": "--context is only allowed with --dry-run."}
        ctx, effective = json.loads(open(ctx_file).read()), cfg
    else:
        ctx, effective = live_context(order["symbol"], cfg)
    ctx["kill_switch"] = bool(ctx.get("kill_switch")) or KILL_FILE.exists()
    result = check_order(order, ctx, effective)
    result["approval_mode"] = effective.get("approval")
    if not result["ok"]:
        if not dry_run:
            log_order(con, order, "rejected_by_risk", approval, coid, detail=result)
        return 1, {**result, "sent": False, "status": "rejected_by_risk"}
    if dry_run:
        return 0, {**result, "sent": False, "dry_run": True}
    auto = effective.get("approval") == "auto"
    if auto and not approved and not ctx.get("risk_ack"):
        return 2, {**result, "sent": False, "error": "approval is auto but the risk acknowledgement is missing. "
                   "The user must run `python scripts/acknowledge_risk.py` in their own terminal."}
    if not auto and not approved:
        PENDING_DIR.mkdir(parents=True, exist_ok=True)
        pending = {"id": coid, "created": now().isoformat(), "order": order, "check": result}
        (PENDING_DIR / f"{coid}.json").write_text(json.dumps(pending, indent=2, default=str))
        log_order(con, order, "pending_approval", "manual", coid, detail=result)
        return 0, {**result, "sent": False, "status": "pending_approval", "pending_id": coid,
                   "next": f"Show this to the user. Send only after they approve: place_order.py --approve {coid}"}
    mode = "manual" if approved else "auto"
    try:
        o = submit(order, coid)
    except SystemExit:
        raise
    except Exception as e:  # broker rejected or unreachable
        log_order(con, order, "broker_error", mode, coid, detail={"error": str(e)})
        return 3, {**result, "sent": False, "status": "broker_error", "error": str(e)}
    log_order(con, order, "submitted", mode, coid, broker_id=str(o.id), detail=result)
    return 0, {**result, "sent": True, "paper": True, "status": "submitted",
               "broker_order_id": str(o.id), "broker_status": str(o.status)}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--symbol"); p.add_argument("--side", choices=["buy", "sell"])
    p.add_argument("--qty", type=float)
    p.add_argument("--limit", dest="limit_price", type=float)
    p.add_argument("--stop", dest="stop_price", type=float)
    p.add_argument("--take-profit", dest="take_profit", type=float)
    p.add_argument("--reason", default="")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--context")
    p.add_argument("--list", action="store_true")
    p.add_argument("--approve"); p.add_argument("--reject")
    a = p.parse_args()

    cfg = load_config()
    con = db()

    if a.list:
        items = []
        for f in sorted(PENDING_DIR.glob("*.json")) if PENDING_DIR.exists() else []:
            items.append(json.loads(f.read_text()))
        emit({"pending": items})
        return

    if a.reject:
        f = PENDING_DIR / f"{a.reject}.json"
        if not f.exists():
            fail(f"No pending order {a.reject}.")
        pending = json.loads(f.read_text()); f.unlink()
        log_order(con, pending["order"], "rejected_by_user", "manual", a.reject)
        emit({"ok": True, "rejected": a.reject})
        return

    if a.approve:
        f = PENDING_DIR / f"{a.approve}.json"
        if not f.exists():
            fail(f"No pending order {a.approve}.")
        pending = json.loads(f.read_text())
        ttl = cfg["risk"].get("pending_order_ttl_hours", 24)
        if now() - datetime.fromisoformat(pending["created"]) > timedelta(hours=ttl):
            f.unlink()
            log_order(con, pending["order"], "expired", "manual", a.approve)
            fail(f"Pending order {a.approve} expired (older than {ttl}h). Re-analyze and propose again.")
        code, out = checked_send(pending["order"], cfg, "manual", a.approve, con, ctx_file=a.context,
                                 dry_run=a.dry_run, approved=True)
        if out.get("status") in ("submitted", "rejected_by_risk"):
            f.unlink()  # done with it; on key / broker errors it stays pending
        emit(out)
        sys.exit(code)

    if not (a.symbol and a.side and a.qty):
        p.error("--symbol, --side and --qty are required to place an order")
    qty = int(a.qty) if a.qty == int(a.qty) else a.qty
    order = {"symbol": a.symbol.upper(), "side": a.side, "qty": qty, "limit_price": a.limit_price,
             "stop_price": a.stop_price, "take_profit": a.take_profit, "reason": a.reason}
    coid = f"usa-{now():%Y%m%d}-{uuid.uuid4().hex[:8]}"
    code, out = checked_send(order, cfg, cfg.get("approval", "manual"), coid, con, ctx_file=a.context,
                             dry_run=a.dry_run)
    emit(out)
    sys.exit(code)


if __name__ == "__main__":
    main()
