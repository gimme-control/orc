"""Human output: formats, widths, piping, escapes, terminal logs, --json and the alias.

Black-box like test_orc.py: a disposable repository and Orc home per test.
Terminal cases run orc on a pseudo-terminal of a known size.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path

Orc = str(Path(sys.argv.pop(1)).resolve())
PY = sys.executable
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
HASH = re.compile(r"\b[0-9a-f]{40,64}\b")


def width(text):
    """Terminal columns of one line, ignoring SGR colour codes."""
    total = 0
    for ch in ANSI.sub("", text):
        if unicodedata.combining(ch):
            continue
        total += 2 if unicodedata.east_asian_width(ch) in "WF" else 1
    return total


# A window title, colours, carriage-return progress and a last line without a newline.
NOISY = (
    "Starting\n\x1b]0;window title\x07\x1b[31mred text\x1b[0m\n"
    + "progress 10%\rprogress 50%\rprogress 100%\r\n"
    + "x" * 130 + "\n"
    + "same\n" * 2
    + "done"
)
NOISY_TEXT = ["Starting", "red text", "progress 100%", "x" * 130, "same", "same", "done"]
HOSTILE = "Title \x1b]0;pwned\x07\x1b[2J\u202eevil\x1b[31m red\nsecond line SECRET"


class DisplayTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orc display ")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.home = self.tmp / "state"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("ORC_", "GIT_")) and k not in ("NO_COLOR", "COLUMNS")}
        self.env.update(ORC_HOME=str(self.home), GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
                        LANG="C.UTF-8", LC_ALL="C.UTF-8", TERM="xterm-256color")
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("commit", "--allow-empty", "-m", "base")
        self.run_orc("init", "--project", "demo")

    # Helpers -----------------------------------------------------------------

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True,
                       capture_output=True)

    def run_orc(self, *args, ok=True, binary=Orc, cwd=None, **env):
        r = subprocess.run([binary, *map(str, args)], cwd=cwd or self.repo,
                           env=dict(self.env, **env), capture_output=True, timeout=60)
        self.assertEqual(r.returncode == 0, ok, (args, r.stdout, r.stderr))
        return r.stdout.decode("utf-8") if ok else r.stderr.decode("utf-8")

    def rows(self, *args):
        return json.loads(self.run_orc("--json", *args))

    def tty(self, *args, cols=80, lines=24, **env):
        """Run orc on a pseudo-terminal and return (exit code, text)."""
        import fcntl
        import pty
        import select
        import struct
        import termios
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", lines, cols, 0, 0))
        p = subprocess.Popen([Orc, *map(str, args)], cwd=self.repo, env=dict(self.env, **env),
                             stdin=slave, stdout=slave, stderr=slave)
        os.close(slave)
        out = b""
        try:
            while True:
                ready, _, _ = select.select([master], [], [], 30)
                if not ready:
                    break
                try:
                    data = os.read(master, 65536)
                except OSError:  # EIO once the child has closed the terminal
                    break
                if not data:
                    break
                out += data
        finally:
            os.close(master)
        p.wait(30)
        return p.returncode, out.decode("utf-8", "replace").replace("\r\n", "\n")

    def worker(self, code, *opts):
        return self.run_orc("worker", "--once", *opts, "--", PY, "-c", code, "{prompt}")

    def write_job(self, data):
        """A finished job whose log is exactly data."""
        n = self.rows("run", "log")[0]["id"]
        self.worker("import sys;sys.stdout.write(%r);sys.stdout.flush()" % data)
        return n

    def text_lines(self, out):
        return [l for l in out.split("\n") if l and not l.startswith("Run ended")]

    def rpc(self, op, **fields):
        req = {"v": "1", "project": "demo", "op": op, **fields}
        r = subprocess.run([Orc, "serve"], cwd=self.repo, env=self.env, input=json.dumps(req) + "\n",
                           text=True, capture_output=True, check=True)
        return json.loads(r.stdout)

    # Name and help -------------------------------------------------------------

    def test_every_command_has_one_name(self):
        import re
        everything = self.run_orc("help", "--all")
        names = set(re.findall(r"^  ([a-z]+) ", everything, re.M))
        self.assertEqual(names, set("login init run chat stop retry status log show diff watch attach reply merge "
                                    "close workers doctor version worker serve memo block workspace usage title".split()))
        for name in names:
            self.assertIn("orc " + name, self.run_orc("help", name))
        for old in ("assign", "list", "logs", "output", "resolve", "send", "resume", "inbox", "thread", "runs",
                    "events", "context", "capabilities"):
            self.assertIn("not an orc command", self.run_orc(old, "1", ok=False))

    def test_reply_picks_answer_or_note(self):
        self.run_orc("run", "job")
        self.assertIn("Note saved in job 1", self.run_orc("reply", 1, "a note"))
        self.assertIn("a note", self.run_orc("show", 1))

    def test_help_is_grouped_with_examples(self):
        text = self.run_orc("help")
        for group in ("Start", "Look", "Decide"):
            self.assertIn(f"\n{group}\n", text)
        for hidden in ("worker", "serve", "memo", "doctor"):
            self.assertNotIn(f"\n  {hidden} ", text)
        everything = self.run_orc("help", "--all")
        for group in ("Start", "Look", "Decide", "More", "Services", "Inside a job"):
            self.assertIn(f"\n{group}\n", everything)
        watch = self.run_orc("help", "watch")
        for want in ("orc watch ID", "--tail", "Example"):
            self.assertIn(want, watch)
        self.assertEqual(self.run_orc("watch", "--help"), watch)
        self.assertIn("orc reply", self.run_orc("help", "reply"))
        self.assertEqual(self.run_orc("--json"), text)  # unchanged: usage

    def test_typo_and_errors_say_what_to_run(self):
        err = self.run_orc("stauts", ok=False)
        self.assertIn("not an orc command", err)
        self.assertIn("did you mean: orc status", err)
        self.assertIn("orc watch", self.run_orc("wacth", ok=False))
        err = self.run_orc("show", 99, ok=False)
        self.assertIn("Job 99 not found in project demo.", err)
        self.assertIn("try: orc log", err)
        # Scripts, such as maintenance.py, recognise the original message.
        self.assertEqual(self.run_orc("--json", "show", 99, ok=False), "orc: assignment not found\n")
        err = self.run_orc("show", ok=False)
        self.assertIn("orc show needs a job ID", err)
        self.assertIn("usage: orc show ID", err)
        self.run_orc("run", "job")
        self.assertIn("has not started yet", self.run_orc("watch", 1, "--tail", 9, ok=False))
        self.assertIn("nothing to merge or close", self.run_orc("close", 1, ok=False))
        self.assertEqual(self.run_orc("show", 99, ok=False).count("\n"), 2)

    def test_orc_alone(self):
        self.run_orc("run", "something")
        text = self.run_orc()
        self.assertIn("demo", text)
        self.assertIn("Waiting (1)", text)
        self.assertIn("Common commands", text)
        outside = self.tmp / "elsewhere"
        outside.mkdir()
        text = self.run_orc(cwd=outside)
        self.assertIn("not an Orc project", text)
        self.assertIn("orc init", text)

    # Piped output ----------------------------------------------------------------

    def test_list_is_plain_aligned_and_never_prints_a_whole_prompt(self):
        self.run_orc("run", "Fix the parser crash\n\nLong details SECRET")
        self.run_orc("run", "--agent", "codex", "Second job")
        text = self.run_orc("log")
        self.assertNotIn("\x1b", text)
        self.assertNotIn("SECRET", text)
        lines = text.splitlines()
        self.assertEqual(lines[0].split(), ["ID", "STATUS", "AGENT", "MACHINE", "AGE", "TITLE"])
        self.assertIn("Second job", lines[1])
        self.assertIn("Fix the parser crash …", lines[2])
        title = lines[0].index("TITLE")
        self.assertEqual(lines[1].index("Second job"), title)
        self.assertEqual(lines[2].index("Fix the parser"), title)
        self.assertTrue(all(width(l) <= 100 for l in lines))
        # Piped output does not depend on the terminal, only on COLUMNS.
        self.assertEqual(text, self.run_orc("log"))

    def test_narrow_and_wide_characters(self):
        self.run_orc("run", "雪" * 60)
        self.run_orc("run", "e\u0301" * 80)
        for cols in (40, 60, 100):
            text = self.run_orc("log", COLUMNS=str(cols))
            for line in text.splitlines():
                self.assertLessEqual(width(line), cols, (cols, line))
            self.assertIn("…", text)
        narrow = self.run_orc("log", COLUMNS="40").splitlines()[0].split()
        self.assertEqual(narrow, ["ID", "STATUS", "TITLE"])

    def test_untrusted_text_cannot_control_the_terminal(self):
        self.run_orc("run", HOSTILE)
        self.run_orc("memo", 1, "Memo \x1b]0;pwned\x07\x1b[2J\u202e text\x1b[H")
        self.run_orc("reply", 1, HOSTILE)
        commands = (["log"], ["show", 1], ["show", 1, "--prompt"], ["show", 1, "--verbose"], ["status"])
        outputs = [self.run_orc(*cmd) for cmd in commands]
        outputs += [self.tty(*cmd)[1] for cmd in commands]
        for out in outputs:
            for bad in ("\x1b]", "\x07", "\x1b[2J", "\u202e", "pwned"):
                self.assertNotIn(bad, out)
        self.assertIn("SECRET", self.run_orc("show", 1, "--prompt"))
        self.assertIn("Title", outputs[0])

    def test_show_header_memo_and_next_steps(self):
        self.run_orc("run", "--agent", "claude", "# Fix the parser\nmore detail")
        text = self.run_orc("show", 1)
        self.assertTrue(text.startswith("#1  Fix the parser\n"), text)
        for want in ("Status", "queued", "Agent", "claude", "Machine", "first free worker",
                     "Time", "queued just now", "Next", "orc workers", "orc show 1 --prompt"):
            self.assertIn(want, text)
        self.assertNotIn("more detail", text)
        self.assertIsNone(HASH.search(text), text)
        verbose = self.run_orc("show", 1, "--verbose")
        self.assertIsNotNone(HASH.search(verbose))
        self.assertIn("policy", verbose)
        self.worker("print('hello')", "--agent", "claude")
        self.run_orc("memo", 1, "## Result\n- first point that is long enough to wrap when the "
                    "terminal is narrow enough to need it\n- second\n\n```\ncode stays\n```")
        text = self.run_orc("show", 1, COLUMNS="50")
        self.assertIn("Report\n  Result\n  • first point", text)
        self.assertIn("    code stays", text)
        self.assertIn("ran ", text)
        for line in text.splitlines():
            self.assertLessEqual(width(line), 50, line)

    def test_status_shows_what_needs_you(self):
        self.run_orc("run", "needs a decision")
        job = self.rpc("claim", worker="x", tags="", agent="default", slots="1", interactive="0")[0]
        self.rpc("block", token=job["mail"], body="May I change the API?")
        self.run_orc("run", "edits files")
        self.worker("open('result','w').write('ok')")
        self.run_orc("run", "just reports")
        self.worker("print('done')")
        self.run_orc("run", "saved a report and changed files")
        self.worker("import os,subprocess;open('r','w').write('x');"
                    "subprocess.check_call([os.environ['ORC_BIN'],'memo','Both parsers agree'])")
        lines = self.run_orc("status").splitlines()
        at = lines.index("Needs you (3)")
        for line, want in zip(lines[at + 1:], ("May I change the API?", "Both parsers agree", "edits files")):
            self.assertIn(want, line)
        self.assertIn("blocked", lines[at + 1])
        self.assertIn("Not running: 1 completed", lines)

    def test_status_workers_and_show(self):
        self.run_orc("run", "work")
        self.worker("print('hi')")
        status = self.run_orc("status")
        self.assertIn("demo · this computer · healthy", status)
        self.assertIn("Machines", status)
        self.assertIn("Not running: 1 completed", status)
        self.assertIsNone(HASH.search(status))
        self.assertIsNotNone(HASH.search(self.run_orc("status", "--verbose")))
        workers = self.run_orc("workers")
        self.assertEqual(workers.splitlines()[0].split()[:3], ["NAME", "STATE", "FREE"])
        self.assertRegex(workers, r"local\s+available\s+1/1")
        self.assertRegex(workers, r"just now|\d+s ago")
        shown = self.run_orc("show", 1)
        for extra in ("Runs", "Events", "Messages"):
            self.assertNotIn("\n" + extra, shown)
        verbose = self.run_orc("show", 1, "--verbose")
        self.assertRegex(verbose, r"Runs\n.*\n\s+1\s+completed\s+local")
        self.assertRegex(verbose, r"Events\n.* queued\n.* running\n.* completed\n")
        self.run_orc("retry", 1)
        self.worker("raise SystemExit(3)")
        self.assertRegex(self.run_orc("show", 1), r"Runs\n.*\n\s+\d\s+(failed.*\n.*completed|completed.*\n.*failed)")
        self.rpc("send", id="1", body="hello there")
        self.assertRegex(self.run_orc("show", 1), r"Messages\n  you  just now\n    hello there")
        doctor = self.run_orc("doctor")
        for want in ("demo · this computer", "Database  ok", "same as this orc"):
            self.assertIn(want, doctor)

    def test_acknowledgements(self):
        self.assertIn("Queued job 1: Fix it", self.run_orc("run", "Fix it"))
        self.assertIn("Stopped job 1 before it started", self.run_orc("stop", 1))
        self.assertIn("Job 1 is queued again", self.run_orc("retry", 1))
        self.assertIn("Note saved in job 1", self.run_orc("reply", 1, "note"))

    # Terminal output -----------------------------------------------------------------

    def test_terminal_colour_width_and_no_color(self):
        self.run_orc("run", "A rather long title " * 10)
        code, text = self.tty("log", cols=50)
        self.assertEqual(code, 0)
        self.assertIn("\x1b[", text)
        for line in text.splitlines():
            self.assertLessEqual(width(line), 50, line)
        self.assertIn("orc show ID", text)
        code, plain = self.tty("log", cols=50, NO_COLOR="1")
        self.assertNotIn("\x1b", plain)
        self.assertEqual(ANSI.sub("", text), plain)
        code, dumb = self.tty("log", cols=50, TERM="dumb")
        self.assertNotIn("\x1b", dumb)

    def test_terminal_list_shows_a_screenful(self):
        for i in range(25):
            self.run_orc("run", f"job {i}")
        code, text = self.tty("log", NO_COLOR="1")
        self.assertIn("job 24", text)
        self.assertNotIn("job 4\n", text)
        self.assertIn("Showing the newest 20", text)
        self.assertEqual(len(self.rows("log")), 25)
        self.assertEqual(len(self.run_orc("log").splitlines()), 26)

    # Watch ------------------------------------------------------------------------

    def test_terminal_log_has_no_control_sequences(self):
        n = self.write_job(NOISY)
        raw = subprocess.check_output([Orc, "watch", n], cwd=self.repo, env=self.env)
        self.assertEqual(raw, NOISY.encode())
        code, text = self.tty("watch", n, NO_COLOR="1")
        self.assertEqual(code, 0)
        self.assertEqual(self.text_lines(text), NOISY_TEXT)
        self.assertNotIn("window title", text)
        self.assertNotIn("\x1b", text)

    def test_characters_split_between_reads(self):
        # It reads in chunks that can end inside a character.
        n = self.rows("run", "log")[0]["id"]
        self.worker("print('é雪🙂 ' * 20000 + '\\nend')")
        code, text = self.tty("watch", n, NO_COLOR="1")
        self.assertNotIn("\ufffd", text)
        self.assertEqual(text.count("雪"), 20000)

    def test_plain_log_and_tail(self):
        n = self.write_job("one\ttab\ntwo\n")
        code, text = self.tty("watch", n, NO_COLOR="1")
        self.assertEqual(self.text_lines(text), ["one    tab", "two"])
        self.assertEqual(self.run_orc("watch", n, "--tail", 4), "two\n")
        chunks = self.rows("watch", n)
        self.assertEqual(b"".join(bytes.fromhex(c["chunk"]) for c in chunks), b"one\ttab\ntwo\n")

    def test_watch_goes_on_until_the_run_ends(self):
        self.run_orc("run", "ticks")
        worker = subprocess.Popen(
            [Orc, "worker", "--once", "--", PY, "-uc",
             "import time\nfor i in range(5):\n print(f'tick {i}');time.sleep(.3)"],
            cwd=self.repo, env=self.env)
        self.addCleanup(lambda: worker.poll() is None and worker.kill())
        self.until_running()
        early = self.run_orc("watch", 1, "--tail", 100)  # what there is now, without waiting
        self.assertLess(len(self.rows("watch", 1)), 5)
        piped = self.run_orc("watch", 1)
        self.assertTrue(piped.startswith(early))
        self.assertEqual(piped, "".join(f"tick {i}\n" for i in range(5)))
        worker.wait(30)
        code, text = self.tty("watch", 1, NO_COLOR="1")
        self.assertIn("tick 4", text)
        self.assertIn("Run ended, job 1 is completed", text)

    def until_running(self):
        import time
        for _ in range(200):
            if self.rows("show", 1)[0]["status"] == "running":
                return
            time.sleep(0.05)
        self.fail("the job did not start")

    # --json stays as it was ---------------------------------------------------------------

    def test_json_is_unchanged(self):
        view = {"id", "project", "prompt", "status", "memo", "agent", "tags", "base", "created",
                "policy", "submitted", "model", "parent", "run", "worker", "branch", "host", "session",
                "interactive", "detail", "run_status", "auto", "worktree", "turn", "topic", "turned"}
        self.run_orc("run", HOSTILE)
        row = self.rows("log")[0]
        self.assertEqual(set(row), view)
        self.assertEqual(row["prompt"], HOSTILE)  # exact text, nothing cleaned
        self.assertEqual(set(self.rows("show", 1)[0]), view | {"last_event", "thread", "runs", "events"})
        info = self.rows("status")[0]
        for key in ("version", "revision", "protocol", "project", "schema",
                    "sqlite", "routing", "coordinator", "client_revision", "build_match",
                    "tasks_queued"):
            self.assertIn(key, info)
        self.assertEqual(self.rows("version")[0]["protocol"], "1")
        out = self.run_orc("--json", "log")
        self.assertTrue(out.startswith("[{") and out.endswith("}]\n"))
        self.assertNotIn("\n", out[:-1])
        self.assertEqual(json.loads(self.run_orc("log", "--json")), self.rows("log"))
        code, text = self.tty("--json", "log")
        self.assertEqual(json.loads(text), self.rows("log"))


if __name__ == "__main__":
    unittest.main()
