#!/usr/bin/env python3
"""One-time risk acknowledgement for auto approval. The USER runs this in their own terminal.

It refuses to run without an interactive terminal, so the agent cannot sign it for you.
  python scripts/acknowledge_risk.py          # sign
  python scripts/acknowledge_risk.py --revoke # remove (anyone may revoke)
"""
import json
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from common import ACK_FILE, now  # noqa: E402

PHRASE = "I accept the risk of automatic trading"

TEXT = """
With approval: auto, the agent sends orders without asking you first.
- It can lose money. Paper results do not predict live results.
- The hard limits in config.yaml and the kill switch still apply.
- This MVP trades on Alpaca's paper account only.
"""

if "--revoke" in sys.argv:
    ACK_FILE.unlink(missing_ok=True)
    print("Risk acknowledgement removed. Auto approval is off until you sign again.")
    sys.exit(0)

if not sys.stdin.isatty():
    print("Run this yourself in an interactive terminal. It cannot be signed by a script or the agent.")
    sys.exit(2)

print(TEXT)
typed = input(f'Type exactly "{PHRASE}": ').strip()
if typed != PHRASE:
    print("Not signed.")
    sys.exit(1)
ACK_FILE.parent.mkdir(exist_ok=True)
ACK_FILE.write_text(json.dumps({"signed": now().isoformat(), "phrase": PHRASE}))
print("Signed. Set approval: auto in config.yaml to let the agent submit orders on its own.")
