#!/usr/bin/env python3
"""Hard risk limits, enforced in code. The LLM cannot override these.

Usage:
  python scripts/risk_check.py --symbol AAPL --side buy --qty 10 --limit 190 --stop 178 [--take-profit 215]
  python scripts/risk_check.py ... --context ctx.json     # offline: use a saved context instead of live data

Prints JSON {"ok": bool, "violations": [...], "warnings": [...], "metrics": {...}}.
Exit code 0 when ok, 1 when rejected.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from datetime import datetime, timedelta

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from common import (  # noqa: E402
    ACK_FILE, GUARD_FILE, KILL_FILE, account_snapshot, db, emit, load_config,
    market_regime, now, orders_today, peak_equity, record_equity, trading_client,
)

# ---------- emotion guard: hold loosened limits after a losing day ----------

GUARDED_KEYS = ("approval", "watchlist", "risk", "regime_exposure_cap_pct", "emotion_guard")
BIGGER_IS_LOOSER = {
    "max_position_pct", "max_risk_per_trade_pct", "max_stop_distance_pct", "max_open_positions",
    "max_orders_per_day", "daily_loss_limit_pct", "max_drawdown_pct", "pending_order_ttl_hours",
    "risk_on", "neutral", "risk_off",
}
SMALLER_IS_LOOSER = {"min_price", "min_avg_dollar_volume", "cooldown_hours"}
TRUE_IS_LOOSER = {"use_margin", "allow_short"}


def guarded_view(cfg: dict) -> dict:
    return {k: copy.deepcopy(cfg.get(k)) for k in GUARDED_KEYS}


def loosened(old: dict, new: dict) -> list[str]:
    """Names of limits that are looser in `new` than in `old`."""
    out = []
    if old.get("approval") == "manual" and new.get("approval") == "auto":
        out.append("approval manual -> auto")
    added = set(new.get("watchlist") or []) - set(old.get("watchlist") or [])
    if added:
        out.append(f"watchlist added {sorted(added)}")
    for section in ("risk", "regime_exposure_cap_pct", "emotion_guard"):
        o, n = old.get(section) or {}, new.get(section) or {}
        for k, nv in n.items():
            ov = o.get(k)
            if ov is None or nv == ov:
                continue
            if (k in BIGGER_IS_LOOSER and nv > ov) or (k in SMALLER_IS_LOOSER and nv < ov) \
                    or (k in TRUE_IS_LOOSER and nv and not ov):
                out.append(f"{section}.{k} {ov} -> {nv}")
    return out


def guard_decide(cfg: dict, state: dict | None, daily_pl: float, t: datetime):
    """Return (effective_cfg, new_state, note). Pure function, no I/O."""
    state = dict(state or {})
    if daily_pl < 0:
        state["last_loss_day"] = t.isoformat()
    current = guarded_view(cfg)
    previous = state.get("limits")
    if previous is None:
        state["limits"] = current
        return cfg, state, None
    looser = loosened(previous, current)
    last_loss = state.get("last_loss_day")
    cooldown_h = (previous.get("emotion_guard") or {}).get("cooldown_hours", 24)
    in_cooldown = last_loss is not None and t - datetime.fromisoformat(last_loss) < timedelta(hours=cooldown_h)
    if looser and in_cooldown:
        effective = copy.deepcopy(cfg)
        effective.update(copy.deepcopy(previous))
        until = datetime.fromisoformat(last_loss) + timedelta(hours=cooldown_h)
        note = f"Emotion guard: loosened limits held until {until.isoformat()} after a losing day: {looser}"
        return effective, state, note
    state["limits"] = current
    return cfg, state, None


# ---------- the checks ----------

def check_order(order: dict, ctx: dict, cfg: dict) -> dict:
    """Pure function. order: symbol, side, qty, limit_price, stop_price, take_profit (optional).
    ctx: see live_context()."""
    r = cfg["risk"]
    v: list[str] = []
    w: list[str] = []
    sym, side = order["symbol"].upper(), order["side"].lower()
    qty = order.get("qty")
    equity = ctx["equity"]
    pos = ctx["positions"].get(sym, {})
    held_qty = pos.get("qty", 0.0)

    if cfg.get("mode") != "swing":
        v.append("Only swing mode is supported by this skill.")
    if ctx.get("kill_switch"):
        v.append("Kill switch is ON (state/KILL). No orders until you turn it off.")
    if ctx.get("trading_blocked"):
        v.append("Broker reports the account is blocked from trading.")
    if sym not in [s.upper() for s in cfg["watchlist"]]:
        v.append(f"{sym} is not on the watchlist.")
    if side not in ("buy", "sell"):
        v.append(f"Unknown side {side!r}.")
    if not isinstance(qty, (int, float)) or qty < 1 or int(qty) != qty:
        v.append("qty must be a whole number of shares >= 1.")
        qty = 0
    qty = int(qty)

    metrics = {"symbol": sym, "side": side, "qty": qty, "equity": equity, "regime": ctx.get("regime")}

    if side == "sell":
        if held_qty <= 0 and not r.get("allow_short"):
            v.append(f"No {sym} position to sell and shorting is off.")
        elif qty > held_qty and not r.get("allow_short"):
            v.append(f"Sell qty {qty} exceeds position {held_qty:g}; shorting is off.")
        # Selling to reduce risk is allowed under loss / drawdown halts.
        return {"ok": not v, "violations": v, "warnings": w, "metrics": metrics}

    # ---- buys ----
    limit, stop, tp = order.get("limit_price"), order.get("stop_price"), order.get("take_profit")
    price = ctx.get("price")
    if not limit or limit <= 0:
        v.append("Buy needs a positive limit_price (no market orders).")
        limit = price or 0
    if not stop:
        v.append("Buy needs a stop_price (every entry carries a stop).")
    elif stop >= limit:
        v.append("stop_price must be below limit_price.")
    if tp is not None and tp <= limit:
        v.append("take_profit must be above limit_price.")
    if price:
        if abs(limit / price - 1) > 0.05:
            v.append(f"limit {limit} is more than 5% away from last price {price:.2f}.")
        if price < r["min_price"]:
            v.append(f"Price {price:.2f} below min_price {r['min_price']}.")
    else:
        v.append("No current price available.")
    adv = ctx.get("avg_dollar_volume")
    if adv is None or adv < r["min_avg_dollar_volume"]:
        v.append(f"20-day avg dollar volume {adv} below {r['min_avg_dollar_volume']}.")

    value = qty * limit
    metrics["order_value"] = round(value, 2)
    if stop and stop < limit:
        dist_pct = (limit - stop) / limit * 100
        risk_usd = qty * (limit - stop)
        metrics.update(stop_distance_pct=round(dist_pct, 2), risk_usd=round(risk_usd, 2),
                       risk_pct_equity=round(risk_usd / equity * 100, 3))
        if dist_pct > r["max_stop_distance_pct"]:
            v.append(f"Stop {dist_pct:.1f}% below entry exceeds max_stop_distance_pct {r['max_stop_distance_pct']}.")
        if risk_usd > equity * r["max_risk_per_trade_pct"] / 100:
            v.append(f"Risk ${risk_usd:,.0f} exceeds {r['max_risk_per_trade_pct']}% of equity "
                     f"(${equity * r['max_risk_per_trade_pct'] / 100:,.0f}).")

    new_pos_value = pos.get("market_value", 0.0) + value
    metrics["position_pct_after"] = round(new_pos_value / equity * 100, 2)
    if new_pos_value > equity * r["max_position_pct"] / 100:
        v.append(f"{sym} would be {new_pos_value / equity * 100:.1f}% of equity; max {r['max_position_pct']}%.")

    n_open = sum(1 for p in ctx["positions"].values() if p.get("qty", 0) > 0)
    if sym not in ctx["positions"] and n_open + 1 > r["max_open_positions"]:
        v.append(f"Would open position #{n_open + 1}; max_open_positions {r['max_open_positions']}.")

    long_value = sum(max(p.get("market_value", 0.0), 0.0) for p in ctx["positions"].values())
    open_buys = ctx.get("open_buy_value", 0.0)
    cap_pct = cfg["regime_exposure_cap_pct"].get(ctx.get("regime") or "risk_off", 0)
    exposure_after = (long_value + open_buys + value) / equity * 100
    metrics.update(exposure_pct_after=round(exposure_after, 2), regime_cap_pct=cap_pct)
    if exposure_after > cap_pct:
        v.append(f"Exposure would be {exposure_after:.1f}% of equity; {ctx.get('regime')} cap is {cap_pct}%.")

    funds = ctx["buying_power"] if r.get("use_margin") else ctx["cash"]
    if value + open_buys > funds:
        v.append(f"Order ${value:,.0f} plus open buys ${open_buys:,.0f} exceeds available "
                 f"{'buying power' if r.get('use_margin') else 'cash'} ${funds:,.0f}.")

    last_eq = ctx.get("last_equity") or equity
    day_pl_pct = (equity - last_eq) / last_eq * 100
    metrics["day_pl_pct"] = round(day_pl_pct, 2)
    if day_pl_pct <= -r["daily_loss_limit_pct"]:
        v.append(f"Today's P&L {day_pl_pct:.2f}% hit the daily loss limit -{r['daily_loss_limit_pct']}%. No new buys today.")

    peak = ctx.get("peak_equity") or equity
    dd_pct = (peak - equity) / peak * 100
    metrics["drawdown_pct"] = round(dd_pct, 2)
    if dd_pct >= r["max_drawdown_pct"]:
        v.append(f"Drawdown {dd_pct:.1f}% from peak hit max_drawdown_pct {r['max_drawdown_pct']}. No new buys.")

    if ctx.get("orders_today", 0) >= r["max_orders_per_day"]:
        v.append(f"Already {ctx['orders_today']} buy/sell orders today; max {r['max_orders_per_day']}.")

    if ctx.get("guard_note"):
        w.append(ctx["guard_note"])
    return {"ok": not v, "violations": v, "warnings": w, "metrics": metrics}


# ---------- live context ----------

def symbol_stats(symbol: str) -> dict:
    import yfinance as yf

    h = yf.Ticker(symbol).history(period="2mo", interval="1d", auto_adjust=True)
    if h.empty:
        return {"price": None, "avg_dollar_volume": None}
    last20 = h.tail(20)
    return {
        "price": float(h["Close"].iloc[-1]),
        "avg_dollar_volume": float((last20["Close"] * last20["Volume"]).mean()),
    }


def live_context(symbol: str, cfg: dict) -> tuple[dict, dict]:
    """Gather everything check_order needs from the broker and market data.
    Returns (ctx, effective_cfg) with the emotion guard applied."""
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest

    client = trading_client()
    snap = account_snapshot(client)
    con = db()
    record_equity(con, snap["equity"], snap["last_equity"])
    open_orders = client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN))
    open_buy_value = sum(
        float(o.qty or 0) * float(o.limit_price or 0)
        for o in open_orders if str(o.side).lower().endswith("buy") and o.filled_qty in (None, "0", 0)
    )

    state = json.loads(GUARD_FILE.read_text()) if GUARD_FILE.exists() else None
    effective, new_state, note = guard_decide(cfg, state, snap["equity"] - snap["last_equity"], now())
    GUARD_FILE.write_text(json.dumps(new_state, indent=2))

    ctx = {
        **snap,
        **symbol_stats(symbol),
        "kill_switch": KILL_FILE.exists(),
        "peak_equity": peak_equity(con, snap["equity"]),
        "orders_today": orders_today(con),
        "open_buy_value": open_buy_value,
        "regime": market_regime(effective["watchlist"])["regime"],
        "guard_note": note,
        "risk_ack": ACK_FILE.exists(),
    }
    return ctx, effective


def parse_order_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--symbol", required=True)
    p.add_argument("--side", required=True, choices=["buy", "sell"])
    p.add_argument("--qty", required=True, type=float)
    p.add_argument("--limit", dest="limit_price", type=float)
    p.add_argument("--stop", dest="stop_price", type=float)
    p.add_argument("--take-profit", dest="take_profit", type=float)
    p.add_argument("--context", help="JSON file with a saved context (offline / testing)")
    p.add_argument("--reason", default="", help="one-line reason, stored with the order")
    return p.parse_args(argv)


def order_from_args(a) -> dict:
    qty = int(a.qty) if a.qty == int(a.qty) else a.qty
    return {"symbol": a.symbol.upper(), "side": a.side, "qty": qty, "limit_price": a.limit_price,
            "stop_price": a.stop_price, "take_profit": a.take_profit}


def main():
    a = parse_order_args()
    cfg = load_config()
    order = order_from_args(a)
    if a.context:
        ctx = json.loads(open(a.context).read())
        effective = cfg
    else:
        ctx, effective = live_context(order["symbol"], cfg)
    result = check_order(order, ctx, effective)
    emit(result)
    sys.exit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
