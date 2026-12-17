"""Shared helpers: paths, config, state database, broker client, market regime."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
MEMORY = ROOT / "memory"
DB_PATH = STATE / "agent.db"
KILL_FILE = STATE / "KILL"
ACK_FILE = STATE / "risk_ack.json"
GUARD_FILE = STATE / "guard.json"
PENDING_DIR = STATE / "pending"


def now() -> datetime:
    return datetime.now(timezone.utc)


def load_config() -> dict:
    with open(ROOT / "config.yaml") as f:
        return yaml.safe_load(f)


def emit(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def fail(msg: str, code: int = 2) -> None:
    emit({"ok": False, "error": msg})
    sys.exit(code)


# ---------- state database ----------

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  symbol TEXT NOT NULL,
  action TEXT NOT NULL,          -- buy / sell / hold / skip
  conviction REAL,
  thesis TEXT,
  analysts TEXT,                 -- JSON of analyst views
  regime TEXT,
  entry REAL, stop REAL, target REAL,
  price_at_decision REAL,
  order_ref TEXT,
  outcome_pct REAL,
  reviewed_ts TEXT
);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  client_order_id TEXT UNIQUE,
  symbol TEXT, side TEXT, qty REAL, limit_price REAL, stop_price REAL, take_profit REAL,
  status TEXT,                   -- pending_approval / submitted / rejected_by_risk / rejected_by_user / expired / broker_error
  approval TEXT,                 -- manual / auto
  broker_order_id TEXT,
  detail TEXT
);
CREATE TABLE IF NOT EXISTS equity (
  ts TEXT NOT NULL,
  equity REAL, last_equity REAL
);
"""


def db() -> sqlite3.Connection:
    STATE.mkdir(exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def orders_today(con: sqlite3.Connection) -> int:
    today = now().date().isoformat()
    row = con.execute(
        "SELECT COUNT(*) FROM orders WHERE status='submitted' AND substr(ts,1,10)=?", (today,)
    ).fetchone()
    return int(row[0])


def peak_equity(con: sqlite3.Connection, current: float) -> float:
    row = con.execute("SELECT MAX(equity) FROM equity").fetchone()
    return max(current, row[0] or 0.0)


def record_equity(con: sqlite3.Connection, equity: float, last_equity: float) -> None:
    con.execute("INSERT INTO equity VALUES (?,?,?)", (now().isoformat(), equity, last_equity))
    con.commit()


# ---------- broker ----------

def _load_env() -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def trading_client():
    """Alpaca client, paper only. Live trading is not part of the MVP."""
    cfg = load_config()
    if cfg.get("broker", {}).get("paper") is not True:
        fail("Live trading is not part of the MVP. Set broker.paper: true.")
    _load_env()
    key, secret = os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        fail("Missing ALPACA_API_KEY / ALPACA_SECRET_KEY. Put your paper keys in .env (see .env.example).")
    from alpaca.trading.client import TradingClient

    return TradingClient(key, secret, paper=True)  # hard-coded: paper endpoint only


def account_snapshot(client) -> dict:
    acct = client.get_account()
    positions = client.get_all_positions()
    return {
        "equity": float(acct.equity),
        "last_equity": float(acct.last_equity),
        "cash": float(acct.cash),
        "buying_power": float(acct.buying_power),
        "trading_blocked": bool(acct.trading_blocked),
        "positions": {
            p.symbol: {
                "qty": float(p.qty),
                "market_value": float(p.market_value),
                "avg_entry": float(p.avg_entry_price),
                "unrealized_pl_pct": round(float(p.unrealized_plpc) * 100, 2),
            }
            for p in positions
        },
    }


# ---------- market regime (sentiment) ----------

def classify_regime(vix: float, vix3m: float, spy_above_200d: bool, breadth_pct: float) -> dict:
    """Deterministic regime. breadth_pct = % of watchlist above its 50-day average."""
    term = vix / vix3m if vix3m else 1.0
    reasons = []
    if vix >= 30:
        reasons.append(f"VIX {vix:.1f} >= 30")
    if term >= 1.0:
        reasons.append(f"VIX/VIX3M {term:.2f} >= 1 (backwardation, near-term fear)")
    if not spy_above_200d and vix >= 20:
        reasons.append("SPY below 200-day average with VIX >= 20")
    if reasons:
        regime = "risk_off"
    elif vix < 18 and term < 0.9 and spy_above_200d and breadth_pct >= 50:
        regime = "risk_on"
        reasons.append("calm VIX, contango, SPY uptrend, broad participation")
    else:
        regime = "neutral"
        reasons.append("mixed signals")
    return {
        "regime": regime,
        "vix": round(vix, 2),
        "vix3m": round(vix3m, 2),
        "vix_term_ratio": round(term, 3),
        "spy_above_200d": spy_above_200d,
        "breadth_pct_above_50d": round(breadth_pct, 1),
        "reasons": reasons,
    }


def market_regime(watchlist: list[str]) -> dict:
    import yfinance as yf

    closes = yf.download(
        ["^VIX", "^VIX3M", "SPY"] + [s for s in watchlist if s != "SPY"],
        period="1y", interval="1d", auto_adjust=True, progress=False,
    )["Close"]
    vix = float(closes["^VIX"].dropna().iloc[-1])
    vix3m = float(closes["^VIX3M"].dropna().iloc[-1])
    spy = closes["SPY"].dropna()
    spy_above = bool(spy.iloc[-1] > spy.rolling(200).mean().iloc[-1])
    above = []
    for s in watchlist:
        if s in closes:
            c = closes[s].dropna()
            if len(c) >= 50:
                above.append(c.iloc[-1] > c.rolling(50).mean().iloc[-1])
    breadth = 100.0 * sum(above) / len(above) if above else 50.0
    return classify_regime(vix, vix3m, spy_above, breadth)
