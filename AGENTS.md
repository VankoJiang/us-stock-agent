# AGENTS.md

This repository is a trading-agent skill. If you are a coding or general-purpose agent
(Codex, Cursor, Gemini CLI, Amp, OpenClaw, ...) and the user asks you to run the trading agent,
do the daily trading run, manage positions, approve or reject pending orders, or review trades:

1. Read `SKILL.md` in full and follow its **Hard rules** and **Daily routine** exactly.
2. Run every command from this folder, with the project's Python environment active.
3. Orders go only through `python scripts/place_order.py`. Never call a broker API directly,
   never edit `config.yaml`, `state/` or the scripts to get an order through.

If you are asked to change the code instead: keep every hard limit in `scripts/risk_check.py`,
keep each broker adapter in `scripts/brokers/` paper-only, and run
`python -m unittest discover -s tests` before you finish.
