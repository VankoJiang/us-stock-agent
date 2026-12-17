#!/usr/bin/env python3
"""MCP server: the same scripts, exposed as tools for any MCP-capable harness
(Claude Desktop, Codex, Cursor, Gemini CLI, Windsurf, VS Code, ...).

  pip install mcp          # 1.x and 2.x both work
  python mcp_server.py            # stdio transport

Every tool runs the matching script in scripts/, so the risk check and approval rules are the
same as in the skill. Read the `get_instructions` tool (SKILL.md) before trading.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

ROOT = Path(__file__).resolve().parent
mcp = _Server("us-stock-agent")


def run(script: str, *args) -> dict:
    cmd = [sys.executable, str(ROOT / "scripts" / script), *[str(a) for a in args if a is not None]]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=300)
    out = p.stdout.strip()
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return {"ok": p.returncode == 0, "output": out, "stderr": p.stderr.strip()[-2000:]}


def opt(flag, value):
    return [flag, value] if value is not None else []


@mcp.tool()
def get_instructions() -> str:
    """The agent's hard rules and daily routine (SKILL.md). Read this first, every session."""
    return (ROOT / "SKILL.md").read_text()


@mcp.tool()
def read_lessons() -> str:
    """Reflection notes from past decisions (memory/lessons.md). Read on every run."""
    return (ROOT / "memory" / "lessons.md").read_text()


@mcp.tool()
def get_account() -> dict:
    """Equity, day P&L, cash, positions, open orders, kill switch and approval mode."""
    return run("fetch_data.py", "account")


@mcp.tool()
def get_market_regime() -> dict:
    """Market regime (risk_on / neutral / risk_off) from VIX, VIX3M, SPY trend and breadth."""
    return run("fetch_data.py", "market")


@mcp.tool()
def scan_watchlist() -> dict:
    """One-line technicals for every watchlist ticker."""
    return run("fetch_data.py", "scan")


@mcp.tool()
def get_ticker(symbol: str) -> dict:
    """Technicals, fundamentals, next earnings date and recent news for one ticker."""
    return run("fetch_data.py", "ticker", symbol)


def _order_args(symbol, side, qty, limit, stop, take_profit):
    return ["--symbol", symbol, "--side", side, "--qty", qty,
            *opt("--limit", limit), *opt("--stop", stop), *opt("--take-profit", take_profit)]


@mcp.tool()
def risk_check(symbol: str, side: str, qty: int, limit: float | None = None, stop: float | None = None,
               take_profit: float | None = None) -> dict:
    """Run the hard risk check on a proposed order without sending anything."""
    return run("place_order.py", *_order_args(symbol, side, qty, limit, stop, take_profit), "--dry-run")


@mcp.tool()
def place_order(symbol: str, side: str, qty: int, limit: float | None = None, stop: float | None = None,
                take_profit: float | None = None, reason: str = "") -> dict:
    """Place an order through the risk check. Buys need limit and stop. In manual approval mode the
    order is only saved as pending; in auto mode it is sent if the check passes."""
    return run("place_order.py", *_order_args(symbol, side, qty, limit, stop, take_profit), "--reason", reason)


@mcp.tool()
def list_pending_orders() -> dict:
    """Orders waiting for the user's approval."""
    return run("place_order.py", "--list")


@mcp.tool()
def approve_order(pending_id: str) -> dict:
    """Send a pending order. Call ONLY after the user has explicitly approved this specific order
    in the conversation. Never in an unattended or scheduled run. Re-checks risk before sending."""
    return run("place_order.py", "--approve", pending_id)


@mcp.tool()
def reject_order(pending_id: str) -> dict:
    """Drop a pending order."""
    return run("place_order.py", "--reject", pending_id)


@mcp.tool()
def log_decision(symbol: str, action: str, thesis: str, conviction: float | None = None,
                 regime: str | None = None, price: float | None = None, entry: float | None = None,
                 stop: float | None = None, target: float | None = None,
                 analysts: dict | None = None, order_ref: str | None = None) -> dict:
    """Log a decision (buy / sell / hold / skip), skips included."""
    return run("log_decision.py", "log", "--symbol", symbol, "--action", action, "--thesis", thesis,
               *opt("--conviction", conviction), *opt("--regime", regime), *opt("--price", price),
               *opt("--entry", entry), *opt("--stop", stop), *opt("--target", target),
               *opt("--analysts", json.dumps(analysts) if analysts else None), *opt("--order-ref", order_ref))


@mcp.tool()
def recent_decisions(days: int = 14, symbol: str | None = None) -> dict:
    """Recent decisions and orders."""
    return run("log_decision.py", "recent", "--days", days, *opt("--symbol", symbol))


@mcp.tool()
def review_decisions() -> dict:
    """Score decisions older than ~10 days against SPY, for reflection."""
    return run("log_decision.py", "review")


@mcp.tool()
def add_lesson(text: str) -> dict:
    """Append one short, specific lesson to memory/lessons.md."""
    return run("log_decision.py", "lesson", text)


@mcp.tool()
def ticker_profile(symbol: str, note: str | None = None) -> dict:
    """Read a ticker's profile notes, or append a note when `note` is given."""
    return run("log_decision.py", "profile", symbol, note)


@mcp.tool()
def kill_switch_on(reason: str) -> str:
    """Stop all orders. Only the user can turn it off (in a terminal)."""
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "kill_switch.py"), "on", reason],
                       cwd=ROOT, capture_output=True, text=True)
    return p.stdout.strip()


@mcp.prompt()
def daily_routine() -> str:
    """Run the daily trading routine."""
    return "Run the daily trading routine. First read the instructions:\n\n" + (ROOT / "SKILL.md").read_text()


if __name__ == "__main__":
    mcp.run()
