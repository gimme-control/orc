"""Run an agent and turn its event stream into a readable log.

    agent-log.py FOLDER PROGRAM ARGS...

FOLDER is the run's folder. The agent's final message goes to memo there. Its session ID goes
to session, for agents that pick their own. When its provider refuses it, hold gets the time
until which it cannot work, and why. Output that is not an event is passed on, and is the memo
of an agent that sends no events. job.sh uses this.
"""
import collections, json, re, subprocess, sys, threading, time
from pathlib import Path
folder = Path(sys.argv[1])
result = last = known = until = None
LIMIT = 60000
raw = bytearray()
tail = collections.deque(maxlen=100)


def message(text):
    if not isinstance(text, str):
        raise TypeError("expected message text")
    # A NUL cannot travel through argv or the coordinator protocol.
    return text.replace("\0", "")


def out(line, to=sys.stdout):
    tail.append(line)
    print(line, file=to, flush=True)


def say(text, lead="", lines=None):
    rows = str(text).strip().splitlines()
    for row in rows[:lines]:
        out(lead + (row[:200] if lines else row))
    if lines and len(rows) > lines:
        out(f"{lead}({len(rows) - lines} more lines)")


def used(tool, given):
    detail = next((given[k] for k in ("command", "file_path", "filePath", "pattern", "url", "query", "description")
                   if given.get(k)), "")
    say(tool + " " + str(detail), "> ", 1)


def remember(session):
    global known
    if session != known:
        known = session
        (folder / "session").write_text(session)


# Only collect counts explicitly reported by the harness.
tokens = [0, 0]
measured = False


def meter(e):
    global measured
    kind = e.get("type")
    if kind == "step_finish":
        data = (e.get("part") or {}).get("tokens") or {}
        pair = data.get("input"), data.get("output")
    elif kind in ("result", "turn.completed"):
        data = e.get("usage") or {}
        pair = data.get("input_tokens"), data.get("output_tokens")
    else:
        return
    if all(type(n) is int and 0 <= n <= 2147483647 for n in pair):
        measured = True
        tokens[:] = [a + b for a, b in zip(tokens, pair)]


def event(e):
    global result, last, until
    kind, item, part = e.get("type"), e.get("item") or {}, e.get("part") or {}
    if re.fullmatch("ses_[0-9A-Za-z]{8,64}", str(e.get("sessionID"))):  # OpenCode, in every event
        remember(e["sessionID"])
    if kind == "thread.started" and re.fullmatch("[0-9A-Fa-f-]{32,64}", e["thread_id"]):
        remember(e["thread_id"])
    elif kind == "text":
        last = message(part["text"])
        say(last)
    elif kind == "tool_use":
        used(part["tool"], part["state"]["input"])
        say(part["state"].get("output") or "", "  ", 3)
    elif kind in ("assistant", "user"):
        content = e["message"]["content"]
        for part in content if isinstance(content, list) else []:
            if part["type"] == "text" and kind == "assistant":
                last = message(part["text"])
                say(last)
            elif part["type"] == "tool_use":
                used(part["name"], part["input"])
            elif part["type"] == "tool_result":
                got = part.get("content") or ""
                say(got if isinstance(got, str) else "\n".join(p.get("text", "") for p in got), "  ", 3)
    elif kind == "rate_limit_event" and e["rate_limit_info"]["status"] == "rejected":  # Claude
        until = int(e["rate_limit_info"]["resetsAt"])
    elif kind == "result":
        result = message(e.get("result") or "")
        if result != last:
            say(result or e.get("subtype"))
    elif kind == "item.started" and item["type"] == "command_execution":
        say(item["command"], "> ", 1)
    elif kind == "item.completed" and item["type"] == "command_execution":
        say(item.get("aggregated_output") or "", "  ", 3)
    elif kind == "item.completed" and item["type"] == "agent_message":
        last = message(item["text"])
        say(last)
    elif kind == "item.completed" and item["type"] == "file_change":
        say("changed " + " ".join(c["path"] for c in item["changes"]), "> ", 1)
    elif kind in ("turn.failed", "error"):
        text = (e.get("error") or e)["message"]
        say(text)
        left = re.findall(r"(\d+) (day|hour|minute)", text.partition("again in ")[2])  # Codex
        if left:
            until = time.time() + sum(int(n) * dict(day=86400, hour=3600, minute=60)[unit] for n, unit in left)


def refused(lines):
    """Until when the provider refuses this agent, and why, from the end of a failed job's log."""
    now = time.time()
    for line in (line for line in lines if len(line) < 300):
        if line.startswith("You've hit your ") and "limit" in line:
            return until if until and until > now else now + 3600, line
        if line.startswith(("Not logged in", "Login expired")) and "/login" in line:
            return now + 3600, line
    text = "\n".join(lines)
    if re.search("401 Unauthorized|invalid_api_key", text):
        return now + 3600, "the provider refused the login, sign in again"
    if re.search("429 Too Many Requests|rate_limit_exceeded", text):
        return now + 60, "provider rate limit"


def errors():
    for line in agent.stderr:
        out(line.decode("utf-8", "replace").rstrip("\n"), sys.stderr)


for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(errors="replace")
agent = subprocess.Popen(sys.argv[2:], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
listener = threading.Thread(target=errors)
listener.start()
for line in agent.stdout:
    text = line.decode("utf-8", "replace")
    try:
        e = json.loads(text)
        if not isinstance(e, dict) or "type" not in e:
            raise ValueError
    except (ValueError, RecursionError):
        raw.extend(message(text).encode())
        del raw[:-LIMIT]
        out(text.rstrip("\n"))
        continue
    try:
        meter(e)
        event(e)
    except (KeyError, TypeError, AttributeError):
        pass  # an event this version does not know
listener.join()
code = agent.wait()
with open(folder / "memo", "wb") as f:
    data = (result or last).encode("utf-8", "replace") if result or last else raw.rstrip()
    f.write(data[-LIMIT:].decode("utf-8", "ignore").encode())
if measured and max(tokens) <= 2147483647:
    (folder / "tokens").write_text(f"{tokens[0]} {tokens[1]}")
if code and (why := refused(tail)):
    (folder / "hold").write_text(f"{int(why[0])} {why[1]}\n")
sys.exit(code if code >= 0 else 128 - code)
