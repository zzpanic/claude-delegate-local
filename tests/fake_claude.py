"""Stand-in for the `claude` CLI in tests/test_delegate.py. Behaviour comes from FAKE_CLAUDE_MODE:

  ok      write RESULT.md in the working directory and emit a stream-json result line
  forget  emit a result line without writing RESULT.md, unless called with --resume (the nudge)
  sleep   start a grandchild that sleeps, then sleep (exercises the timeout's tree kill)
  fail    exit 3 without output

Every invocation appends its argv and selected environment to FAKE_CLAUDE_LOG (JSON lines).
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

argv = sys.argv[1:]
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    env = {k: v for k, v in os.environ.items() if k.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "MAX_THINKING"))}
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "env": env}) + "\n")

resumed = "--resume" in argv


def result_line(sid="sess-1"):
    print(json.dumps({"type": "system", "subtype": "init"}))
    print(json.dumps({"type": "result", "subtype": "success", "session_id": sid, "num_turns": 4,
                      "permission_denials": [], "is_error": False}))


if mode == "ok" or (mode == "forget" and resumed):
    Path("RESULT.md").write_text("## Summary\nok\n", encoding="utf-8")
    result_line()
elif mode == "forget":
    result_line()
elif mode == "sleep":
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    print(json.dumps({"type": "system", "subtype": "init"}), flush=True)
    time.sleep(60)
elif mode == "fail":
    sys.exit(3)
