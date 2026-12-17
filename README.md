# us-stock-agent

An AI agent that swing-trades US stocks for you on a **paper account**. The language model does the
research and decides; a Python risk check, which the model cannot change, decides whether any order
may go out.

It runs in any agent harness: as a skill (`SKILL.md`), through `AGENTS.md` for coding agents, or as
an MCP server for any MCP client. It trades through any of four brokers, all paper-only.

> **Not financial advice. Paper trading only.** This is an experiment in agent design. Paper results
> don't predict live results. Every broker adapter refuses live trading in code. See [DISCLAIMER](DISCLAIMER.md).

## What it does each day

1. Checks the account and the market regime (VIX, VIX3M term structure, SPY trend, breadth).
2. Scores past decisions against SPY and writes short lessons to memory.
3. Manages open positions; scans the watchlist; analyzes up to 3 candidates
   (technical, fundamental, news, bear case).
4. Sizes each trade from the stop distance, logs the decision, and places a limit order with a
   stop-loss (and take-profit) held at the broker.
5. Reports what it did. In manual mode, orders wait for your OK.

## Quick start (no broker account needed)

```bash
git clone https://github.com/VankoJiang/us-stock-agent.git
cd us-stock-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/fetch_data.py market      # regime check
python scripts/fetch_data.py account     # built-in simulator, $100k paper cash
```

The default broker is `sim`: a local simulator that fills orders from daily prices. Switch brokers
in `config.yaml` → `broker.name`.

## Harnesses

| Harness | How to install |
|---|---|
| **Claude Code / Claude apps** (Agent Skills) | Put the folder in `~/.claude/skills/us-stock-agent` (or `.claude/skills/` in a project). Ask: "run the trading agent". |
| **Other Agent Skills harnesses** | Install as a skill folder; `SKILL.md` follows the open Agent Skills format. |
| **Codex, Cursor, Amp, Windsurf, OpenClaw** and other `AGENTS.md` readers | Open the folder as the workspace. `AGENTS.md` points the agent to `SKILL.md`. |
| **Gemini CLI** | Open the folder; `GEMINI.md` imports `AGENTS.md`. |
| **Any MCP client** (Claude Desktop, Codex, Cursor, VS Code, Gemini CLI, ...) | `pip install mcp`, then add the server below. Start with the `daily_routine` prompt or the `get_instructions` tool. |

MCP config (adjust paths):

```json
{
  "mcpServers": {
    "us-stock-agent": {
      "command": "/path/to/us-stock-agent/.venv/bin/python",
      "args": ["/path/to/us-stock-agent/mcp_server.py"]
    }
  }
}
```

The MCP tools run the same scripts, so the risk check and approval rules are identical everywhere.

## Brokers

| `broker.name` | What you need | Paper-only guard | Status |
|---|---|---|---|
| `sim` (default) | Nothing | Local simulation only | Tested |
| `alpaca` | Paper API keys in `.env`; `pip install alpaca-py` | Client hard-coded to the paper endpoint | Written to the SDK; not yet run against a live paper account |
| `tradier` | Sandbox token + account id in `.env` | Hard-coded sandbox URL | Written to the REST docs; not yet run against the sandbox |
| `ibkr` | TWS or IB Gateway logged in to a paper account; `pip install ib_async` | Refuses live ports 7496/4001 and non-`DU` accounts | Written to `ib_async`; not yet run against TWS |

Adding a broker means one file in `scripts/brokers/` implementing five methods (see `base.py`).
Reports from real paper runs on alpaca, tradier or ibkr are welcome as issues.

The simulator fills from daily bars and is conservative: a resting buy fills at min(open, limit);
stops fill at min(open, stop); a stop and target hit on the same day counts as the stop. No
commissions. Delete `state/sim.json` to reset it.

## Approval

- `approval: manual` (default): orders are saved as pending. Approve in chat, or run
  `python scripts/place_order.py --approve <id>`. Approval re-runs the risk check on fresh data.
- `approval: auto`: first run `python scripts/acknowledge_risk.py` **in your own terminal**
  (it refuses to run non-interactively), then set `approval: auto`.

## Safety

- **Paper only**, enforced in every adapter.
- **Hard limits** in `scripts/risk_check.py`: watchlist only, size per position, risk per trade,
  stop distance, open positions, orders per day, cash, a regime exposure cap (40% of equity when
  risk-off), daily loss limit, max drawdown, minimum price and liquidity, kill switch.
- **Every buy** is a limit order with a stop-loss at the broker. No market buys.
- **Emotion guard**: after a losing day, loosening a limit or switching to auto is held for 24 h.
- **Kill switch**: `python scripts/kill_switch.py on`. Only a human at a terminal can turn it off.
- The agent is told never to edit the config, state or scripts, and never to approve orders in
  unattended runs. The limits don't depend on it following that: they are checked in code.

## Files

```
SKILL.md / AGENTS.md / GEMINI.md   instructions for the agent
mcp_server.py                      the same scripts as MCP tools
config.yaml                        broker, approval, watchlist, risk limits
scripts/fetch_data.py              market regime, account, scan, ticker research
scripts/risk_check.py              every hard limit
scripts/place_order.py             the only way to trade
scripts/log_decision.py            decision log, review, lessons, ticker profiles
scripts/brokers/                   sim, alpaca, tradier, ibkr adapters
memory/                            lessons.md and ticker profiles
state/                             SQLite log, pending orders, simulator (not committed)
```

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)
