#!/usr/bin/env python3
"""Kill switch. While ON, place_order.py refuses every order.

  python scripts/kill_switch.py on [reason]   # the agent or you may turn it on
  python scripts/kill_switch.py off           # only you, in an interactive terminal
  python scripts/kill_switch.py status
"""
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from common import KILL_FILE, now  # noqa: E402

cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
if cmd == "on":
    KILL_FILE.parent.mkdir(exist_ok=True)
    KILL_FILE.write_text(f"{now().isoformat()} {' '.join(sys.argv[2:])}\n")
    print("Kill switch ON. No orders will be sent.")
elif cmd == "off":
    if not sys.stdin.isatty() or input('Type "resume" to turn the kill switch off: ').strip() != "resume":
        print("Not turned off. Run this yourself in an interactive terminal.")
        sys.exit(2)
    KILL_FILE.unlink(missing_ok=True)
    print("Kill switch OFF.")
else:
    print(f"Kill switch {'ON: ' + KILL_FILE.read_text().strip() if KILL_FILE.exists() else 'OFF'}")
