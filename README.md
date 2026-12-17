# us-stock-agent

A Claude skill that swing-trades US stocks for you on an **Alpaca paper account**.
It is the MVP from the PRD: Claude does the analysis and decisions; a Python risk check
decides whether any order may go out.

## Setup

1. Create a free Alpaca account and get **paper** API keys.
2. In this folder:
   ```bash
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env    # then paste your paper keys into .env
   ```
3. Put the folder where Claude Code loads skills, e.g. `~/.claude/skills/us-stock-agent`.
4. Check it works: `python scripts/fetch_data.py account` and `python scripts/fetch_data.py market`.
5. Edit `config.yaml`: watchlist and risk limits.

## Use

Ask Claude: "run the trading agent". It runs the daily routine in `SKILL.md`, then reports.
To run it every weekday, create a scheduled task in the Claude app that says
"run the us-stock-agent daily routine" at about 10:00 ET.

## Approval

- `approval: manual` (default): orders wait as pending. Tell Claude "approve <id>", or run
  `python scripts/place_order.py --approve <id>` yourself.
- `approval: auto`: first run `python scripts/acknowledge_risk.py` **in your own terminal**
  (it refuses to run non-interactively), then set `approval: auto`. Risk limits and the kill
  switch still apply.

## Safety

- Paper only: the client is hard-coded to Alpaca's paper endpoint, and `broker.paper: false` is refused.
- Every buy is a limit order with a stop-loss leg at the broker.
- Hard limits (in `scripts/risk_check.py`): watchlist only, per-position size, risk per trade,
  stop distance, open positions, orders per day, cash, regime exposure cap (VIX-based),
  daily loss limit, max drawdown, min price and liquidity, kill switch.
- Emotion guard: after a losing day, loosening a limit (or switching to auto) is held for 24 h.
- Kill switch: `python scripts/kill_switch.py on`. Only you can turn it off, in a terminal.

## Tests

```bash
python -m unittest discover -s tests -v
```
