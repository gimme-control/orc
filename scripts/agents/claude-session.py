"""Launch interactive Claude and follow /clear and /resume within one Orc chat."""
import json
import os
from pathlib import Path
import shlex
import sys
from uuid import UUID


# The original UUID stays fixed in Orc. Never select another chat just because
# it was active more recently in the same project folder.
original = str(UUID(sys.argv[1]))
config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").absolute()
history = config / "orc-sessions" / original

# Claude runs this command synchronously. Store only the session ID, even if
# the agent dies before Orc sees a clean exit. Forks have their own lifetime.
hook = r"""
import json, os, sys
from pathlib import Path
from uuid import UUID

event = json.load(sys.stdin)
if event.get("source") in ("clear", "resume"):
    session = str(UUID(event["session_id"]))
    history = Path(sys.argv[1])
    history.parent.mkdir(mode=0o700, exist_ok=True)
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
    with os.fdopen(os.open(history, flags, 0o600), "a") as f:
        f.write(session + "\n")
"""
command = shlex.join([sys.executable, "-I", "-c", hook, str(history)])
on_switch = {"matcher": "clear|resume", "hooks": [{"type": "command", "command": command}]}
settings = {"hooks": {"SessionStart": [on_switch]}}

# An empty conversation may have no transcript. Try earlier saved IDs before
# falling back to the original launch behavior for new and pre-upgrade chats.
previous = history.read_text().splitlines() if history.is_file() else []
flag, session = "--session-id", original
for candidate in dict.fromkeys([*reversed(previous), original]):
    try:
        candidate = str(UUID(candidate))
    except ValueError:
        continue
    if any((config / "projects").glob(f"*/{candidate}.jsonl")):
        flag, session = "--resume", candidate
        break

os.execvp("claude", ["claude", flag, session, "--settings", json.dumps(settings), *sys.argv[2:]])
