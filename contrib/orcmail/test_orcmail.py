"""Drives the real orcmail in a real terminal (tmux), with a real orc in a throwaway home.

    python3 test_orcmail.py [-k NAME]
"""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("orcmail", str(HERE/"orcmail"))
spec = importlib.util.spec_from_loader("orcmail", loader)
orcmail = importlib.util.module_from_spec(spec)
loader.exec_module(orcmail)
ORC = shutil.which("orc") or str(Path.home()/".local/bin/orc")


class Text(unittest.TestCase):
    def test_agent_text_cannot_control_the_terminal(self):
        bad = "a\x1b]0;title\x07b\x1b[2J\x9b31mc\r\u202ed\u200bе\tf\x00"
        for line in orcmail.clean(bad).split("\n"):
            self.assertTrue(all(c.isprintable() for c in line), repr(line))
        self.assertEqual(orcmail.clean("x\ny"), "x\ny")

    def test_a_recording_becomes_the_text_that_stayed(self):
        for raw, text in (("\x1b[1mbold\x1b[0m\n", "bold"), ("10%\r90%\rdone\r\n", "done"), ("\x1b]0;evil\x07ok", "ok"), ("\n", "")):
            self.assertEqual(orcmail.plain(raw), text)

    def test_wrap_fits_and_loses_nothing(self):
        text = "# Head\n\n- one two three four five six seven\n    indented code stays\n" + "x"*50 + "\n雪雪雪雪雪雪雪雪雪雪雪"
        lines = [t for t, _ in orcmail.wrap(text, 20)]
        self.assertTrue(all(orcmail.width(t) <= 20 for t in lines), lines)
        squash = lambda s: "".join(s.split()).replace("#", "")
        self.assertEqual(squash("".join(lines)), squash(text))

    def test_every_character_you_write_has_its_place(self):
        for text in ("", "one two three four", "a\n\nb\n", "x"*25, "雪"*9 + " y", "ab  " * 8):
            rows = list(orcmail.places(text, 10))
            self.assertTrue(all(orcmail.width(text[a:b]) <= 10 for a, b in rows), rows)
            self.assertEqual("".join(text[a:b] for a, b in rows), text.replace("\n", ""))
            self.assertEqual((rows[0][0], rows[-1][1]), (0, len(text)))

    def test_editing(self):
        up, down, left, back = orcmail.curses.KEY_UP, orcmail.curses.KEY_DOWN, orcmail.curses.KEY_LEFT, "\x7f"
        for keys, text in (("abc" + back, "ab"), (["a", "c", left, "b"], "abc"), (["one two", "\x17", "2"], "one 2"),
                           (["ab", "\n", "cd", up, "X", down, "Y"], "abX\ncdY"), (["ab", "\x01", "X", "\x05", "Y"], "XabY"),
                           (["a", "\n", "bcd", "\x15"], "a\n"), ([back, left, up], ""), (["a\tb\x1b[2J"], "a   b[2J"),
                           (["one two six", up, "!"], "one! two six")):
            box = orcmail.Box("new", "New job", "start", "", None)
            box.room = 9
            for c in keys:
                box.edit(c)
            self.assertEqual(box.text, text, keys)

    def test_missing_report_is_said_plainly(self):
        job = dict(memo="kept in /x", detail="kept in /x")
        self.assertEqual(orcmail.report(job), "")
        self.assertEqual(orcmail.report(dict(memo="Done", detail="kept")), "Done")


class Title(unittest.TestCase):
    def test_a_chat_is_called_after_what_you_said_first(self):
        for screen, name in ((["Welcome", "❯ ", "  ? for help"], ""), (["❯ why is it slow?", "It reads all", "", "❯ "], "why is it slow?"),
                             ([" > /model x", " > fix it", "ok", " > try this"], "fix it"), (["Trust it?", " ❯ No, exit", "   Yes"], ""),
                             (["› hello", "> quoted", "›"], "hello"), ([], ""), (["a -> b", "x > y"], "")):
            self.assertEqual(orcmail.said_first(screen), name, screen)

    def test_an_agent_that_waits_for_a_choice(self):
        for screen, waits in (
                ([" Trust this folder?", "", " ❯ No, exit", "   Yes, I trust this folder", "", " enter to confirm · esc to cancel"], True),
                (["  Trust this folder?", "› 1. Trust and continue", "  2. Back", "", "  enter continue · esc back · ^c quit"], True),
                (["❯ run it", "Do you want to proceed?", "│ ❯ 1. Yes", "│   2. No", "Esc to cancel"], True),
                (["Which one?", "  1. Red", "❯ 2. Blue"], True),
                (["❯ fix it", "Done.", "❯ ", "  ? for shortcuts"], False), (["❯ 1. do this", "Done", "❯ "], False),
                (["› Ask Codex to do anything", "  low · ← for agents · ? for shortcuts"], False),
                (["❯ half a thought", "  esc to interrupt"], False), (["1. one", "2. two", "enter and esc"], False), ([], False)):
            self.assertEqual(orcmail.choosing(screen), waits, screen)

    def test_title_is_the_first_sentence(self):
        for prompt, title in (("\n Fix it. Then test.\nMore", "Fix it"), ("Use v1.2 here", "Use v1.2 here"),
                              ("Just this.", "Just this."), ("", "Chat")):
            self.assertEqual(orcmail.title(dict(prompt=prompt)), title)


class Controls(unittest.TestCase):
    def setUp(self):
        from unittest.mock import Mock, patch
        self.mock = Mock
        with patch.object(orcmail, "projects", return_value={"a": "/a", "b": "/b"}), patch.object(orcmail, "load", return_value={}):
            self.app = orcmail.App()
        saving = patch.object(orcmail, "save")  # these tests write no files
        saving.start()
        self.addCleanup(saving.stop)
        for fd in (self.app.wake_r, self.app.wake_w):
            self.addCleanup(os.close, fd)
        self.app.jobs = {p: [dict(id="1", status="running")] for p in self.app.projects}
        self.app.arrange()
        self.app.scr = Mock()
        self.app.scr.getmaxyx.return_value = (24, 80)

    def test_cycle_filter(self):
        for expected in [[("a", "1")], [("b", "1")], [("a", "1"), ("b", "1")]]:
            self.app.filter_project()
            self.assertEqual(self.app.order, expected)
            self.assertIn(self.app.sel, expected)

    def workers(self):
        self.app.workers = {"a": [
            dict(name="desk", agent="claude", state="stale", liveness="stale"),
            dict(name="laptop", agent="codex", state="full", liveness="online"),
            dict(name="oracle", agent="claude,codex", state="on-demand", liveness="stale")]}
        self.app.load_workers = self.mock()

    def type(self, *keys):
        for c in keys:
            self.app.press(c)

    def sent(self, *keys, error=None):
        """The arguments of orc after these keys."""
        from unittest.mock import patch
        app = self.app
        app.background = lambda work, done: done(work(), None) if not error else done(None, error)
        with patch.object(orcmail, "save"), patch.object(orcmail, "rows", return_value=[{"id": "3"}]) as rows, \
                patch.object(orcmail, "git", return_value=self.mock(stdout="commit")):
            self.type(*keys)
        return rows.call_args and [a for a in rows.call_args.args if a != rows.call_args.args[5]]

    def test_the_server_comes_first_and_what_is_off_last(self):
        self.workers()
        self.assertEqual(self.app.where("a"), [("claude", "oracle", True), ("codex", "oracle", True), ("codex", "laptop", True),
                                               ("claude", "desk", False)])

    def test_a_new_job_goes_where_you_say(self):
        self.workers()
        down, up = orcmail.curses.KEY_DOWN, orcmail.curses.KEY_UP
        self.assertEqual(self.sent("n", *"do it", "\r"), ["/a", "run", "--project", "a", "--request-id", "--agent", "claude",
                                                          "--machine", "oracle", "--", "do it"])
        self.assertEqual(self.sent("n", *"more", "\t", down, "\t", *"gptx", "\x7f", "\r"), [
            "/a", "run", "--project", "a", "--request-id", "--agent", "codex", "--machine", "oracle", "--model", "gpt", "--", "more"])
        self.assertEqual(self.sent("n", *"x", "\r")[6:11], ["codex", "--machine", "oracle", "--model", "gpt"])  # the last choice stays
        self.app.attach = self.mock()
        self.assertEqual(self.sent("c", "\r")[6:], ["claude", "--machine", "oracle"])  # chats have their own
        self.type("\t", "\t")
        self.assertEqual(self.sent("n", *"x", "\t", up, "\r")[-4:], ["--machine", "oracle", "--", "x"])  # another agent has other models
        self.assertEqual(self.sent("n", *"x", "\t", "\t", "\t", down, "\r")[:4], ["/b", "run", "--project", "b"])
        self.assertEqual([j["id"] for j in self.app.jobs["b"]], ["1", "3"])  # it shows at once
        self.assertEqual(self.app.sel, ("a", "1"))  # and the cursor stays where it was

    def test_the_model_comes_from_those_you_used(self):
        app, (up, down) = self.app, (orcmail.curses.KEY_UP, orcmail.curses.KEY_DOWN)
        self.workers()
        app.jobs["b"] = [dict(id=str(n), agent=agent, model=model, created=n, run_status=status, status="completed") for n, (agent, model, status) in enumerate((
            ("claude", "opus", "review"), ("claude", "haiku", "completed"), ("claude", "opus", "review"), ("claude", "hiaku", "failed"), ("codex", "gpt", "review"), ("codex", "", "review")), 1)]
        self.type("n", *"x", "\t", "\t")
        self.assertEqual(app.choices(), (["usual model", "opus", "haiku"], 0))  # the last first, and none that failed
        self.type(down)
        self.assertEqual((app.box.pick[2], app.choices()[1]), ("opus", 1))
        self.type(up, up)
        self.assertEqual(app.box.pick[2], "haiku")
        self.type("\x15", *"new")  # or a name of your own
        self.assertEqual(app.choices(), (["usual model", "opus", "haiku", "new"], 3))
        self.type(down)
        self.assertEqual(app.box.pick[2], "")

    def test_another_agent_brings_its_own_model(self):
        app, box = self.app, lambda: self.app.box.pick
        self.workers()
        app.jobs["b"] = [dict(id=str(n), agent=agent, model=model, created=n, status="completed") for n, (agent, model) in enumerate((("claude", "opus"), ("codex", "gpt")), 1)]
        self.type("n", *"x", "\t", "\t", orcmail.curses.KEY_DOWN)
        self.assertEqual((app.chosen()[0], box()[2]), ("claude", "opus"))
        def switch(agent):
            app.box.field = "who"
            while app.chosen()[0] != agent:
                self.type(orcmail.curses.KEY_DOWN)
        switch("codex")
        self.assertEqual(box()[2], "")
        app.box.pick[2] = "gpt"
        switch("claude")
        self.assertEqual(box()[2], "opus")
        switch("codex")
        self.assertEqual(box()[2], "gpt")
        for typed in ("new", "opus"):  # a name you typed before you chose the agent stays
            app.box.pick[2] = typed
            switch("claude")
            self.assertEqual(box()[2], typed)
            switch("codex")

    def test_letters_are_not_commands_while_you_write(self):
        self.app.merge = self.app.close = self.mock()
        self.workers()
        self.type("n", *"memes")
        self.assertEqual(self.app.box.text, "memes")
        self.app.merge.assert_not_called()

    def test_a_new_chat_opens_with_or_without_a_message(self):
        self.workers()
        self.app.attach = self.mock()
        self.assertEqual(self.sent("c", "\r"), ["/a", "chat", "--project", "a", "--request-id", "--agent", "claude", "--machine", "oracle"])
        self.assertEqual(self.app.attach.call_args.args[0]["id"], "3")
        self.assertEqual(self.app.tab, "Chats")
        self.assertEqual(self.app.sel, ("a", "3"))
        self.assertEqual(self.sent("c", *"hé?", "\r")[-2:], ["--", "hé?"])

    def test_a_chat_needs_a_machine_that_is_on(self):
        self.workers()
        self.assertIsNone(self.sent("c", "\t", orcmail.curses.KEY_UP, "\r"))
        self.assertIn("desk is offline", self.app.message)
        self.assertTrue(self.app.box)
        self.type("\x1b")
        self.app.workers = {"a": []}
        self.assertIsNone(self.sent("c", "\r"))
        self.assertIn("orc init", self.app.message)

    def test_an_empty_job_is_not_sent(self):
        self.workers()
        self.assertIsNone(self.sent("n", " ", "\r"))
        self.assertTrue(self.app.box)

    def test_nothing_new_without_a_project(self):
        from unittest.mock import patch
        self.app.background = self.mock()
        with patch.object(orcmail, "projects", return_value={}):
            self.app.refresh()
        self.app.jobs = {}
        self.app.arrange()
        self.type("c")
        self.assertIsNone(self.app.box)
        self.assertIn("orc init", self.app.message)

    def test_what_fails_is_kept_and_keeps_its_request(self):
        self.workers()
        requests = []
        for keys in (("n", *"do it", "\r"), ("\r",), ("\t", orcmail.curses.KEY_DOWN, "\r")):
            self.sent(*keys, error="offline")
            self.assertIn("offline", self.app.message)
            self.assertEqual(self.app.box.text, "do it")  # one key tries again
            requests.append(self.app.drafts["job"]["request"])
        self.assertEqual(requests[0], requests[1])
        self.assertNotEqual(requests[1], requests[2])  # orc refuses the same request for another agent

    def test_the_next_job_does_not_wait_for_this_one(self):
        from unittest.mock import patch
        self.workers()
        app, waiting = self.app, []
        app.background = lambda work, done: waiting.append(done)
        with patch.object(orcmail, "save"), patch.object(orcmail, "git", return_value=self.mock(stdout="commit")):
            self.type("n", *"one", "\r", "n", *"two")
            self.assertEqual(app.box.text, "two")
            waiting[0](None, "offline")
            self.assertEqual(app.box.text, "two")
            self.type("\x1b", "n")
        self.assertEqual(app.box.text, "one")

    def test_an_old_answer_does_not_undo_what_you_did(self):
        app = self.app
        app.loading, before = 1, orcmail.time.time() - 1
        app.add("a", "2", prompt="new")
        app.loaded("a", [dict(id="1", status="running")], None, before)
        self.assertEqual([j["id"] for j in app.jobs["a"]], ["1", "2"])

    def test_chats_and_jobs_have_their_own_lists(self):
        app = self.app
        app.jobs = {"a": [dict(id=str(n), policy=policy, status=status) for n, (policy, status) in enumerate((
            ("submitted", "review"), ("chat", "idle"), ("chat", "completed"), ("chat", "running"), ("submitted", "completed")), 1)],
                    "b": [dict(id="7", policy="chat", status="stopped", created=9), dict(id="8", policy="submitted", status="completed", created=-1)]}
        names = lambda: [item if isinstance(item, str) else item["id"] for item in app.list]
        app.arrange()
        self.assertEqual(names(), ["Inbox", "1"])
        app.press("\t")
        self.assertEqual(names(), ["b", "7", "a", "4", "2"])  # by project, the newest first
        self.assertEqual({app.state(j) for j in app.list if isinstance(j, dict)}, {"active", "idle"})
        self.assertEqual(app.sel, ("b", "7"))
        app.attach = self.mock()
        for c in "\rarw":  # there is one thing to do with a chat
            app.press(c)
        self.assertEqual([c.args[0]["id"] for c in app.attach.call_args_list], ["7"]*4)
        app.press("j")
        app.press("\t")
        self.assertEqual(names(), ["Jobs", "5", "8", "Chats", "3"])
        app.press("j")
        app.press("\t")
        self.assertEqual(names(), ["Inbox", "1"])
        app.press("\t")
        self.assertEqual(app.sel, ("a", "4"))  # each list keeps its place
        app.press("\t")
        self.assertEqual(app.sel, ("b", "8"))
        app.press(orcmail.curses.KEY_BTAB)
        self.assertEqual(app.tab, "Chats")

    def test_a_chat_goes_to_the_archive(self):
        app, now = self.app, orcmail.time.time()
        app.tab, app.act, app.confirm = "Chats", self.mock(), self.mock()
        app.jobs = {"a": [dict(id="1", policy="chat", status="idle")], "b": []}
        app.arrange()
        app.press("e")  # nothing stops, so there is nothing to ask
        app.confirm.assert_not_called()
        self.assertEqual(app.act.call_args.args[1]["id"], "1")
        app.jobs["a"][0]["status"] = "running"
        app.press("e")
        self.assertIn("Its agent stops", app.confirm.call_args.args[0])
        app.act.reset_mock()
        app.windows["a", "1"] = dict(id="@1", text=["hi"], seen=["hi"], moved=now - 9, here=now - 9)
        app.press("e")  # open, but the agent does nothing
        app.act.assert_called_once()

    def work(self, *jobs):
        """One piece of work that took these jobs, each a status, or a status and what the agent wrote."""
        done = {"asked": ("completed", "completed", "Red or blue?"), "told": ("completed", "completed", "It is 42."), "merged": ("completed", "review", "Merged")}
        self.app.jobs = {"a": [dict(zip(("status", "run_status", "memo"), done.get(s, (s, s, ""))), id=str(n), run=str(n), policy="submitted", branch="orc/x", created=n,
                                    prompt=f"Task {n}" + orcmail.CONTINUES.format(n - 1)*(n > 1)) for n, s in enumerate(jobs, 1)], "b": []}
        self.app.arrange()

    def test_one_piece_of_work_is_one_line(self):
        app = self.app
        app.since = 0
        for jobs, where, state, new in (
                (["review"], "Inbox", "to merge", True), (["review", "queued"], "Working", "queued", False), (["review", "running"], "Working", "working", False),
                (["review", "blocked"], "Inbox", "asks you", True), (["review", "blocked", "failed"], "Inbox", "failed", True),
                (["review", "stopped"], "Inbox", "to merge", False), (["review", "told"], "Inbox", "to merge", True), (["review", "asked"], "Inbox", "asks you", True),
                (["failed", "merged"], "Archive", "done", False), (["merged", "stopped"], "Archive", "stopped", False), (["merged", "merged", "review"], "Inbox", "to merge", True),
                (["asked"], "Inbox", "asks you", True), (["asked", "queued"], "Working", "queued", False), (["asked", "merged"], "Archive", "done", False), (["told"], "Inbox", "answered", True)):
            with self.subTest(jobs):
                app.seen, app.tab = {}, "Mail"
                self.work(*jobs)
                if where == "Archive":
                    self.assertEqual(app.list, [])
                    app.tab, where = "Archive", "Jobs"
                    app.arrange()
                self.assertEqual((app.list[0], len(app.list)), (where, 2))
                self.assertEqual((app.sel, app.state(app.job()), app.unread(app.job())), (("a", "1"), state, new))
                self.assertEqual(app.waiting(), where == "Inbox")
                self.assertEqual(app.title(app.job()), "Task 1")

    def test_an_answer_stays_until_you_put_it_away(self):
        app = self.app
        app.since = 0
        for job in "told", "asked":
            self.work(job)
            app.saw(app.job())
            app.arrange()
            self.assertEqual((app.list[0], app.unread(app.job())), ("Inbox", False))
            app.press("e")  # nothing to ask orc for
            self.assertEqual(app.list, [])
            app.seen = {}

    def test_a_job_that_works_cannot_be_put_away(self):
        self.app.since = 0
        self.work("running")
        self.app.press("e")
        self.assertNotIn("a/1", self.app.seen)  # or its answer would never show

    def test_old_jobs_are_not_mail(self):
        self.app.since = 5
        self.work("told")
        self.assertEqual(self.app.list, [])

    def test_a_reply_goes_to_the_last_that_has_something(self):
        app = self.app
        app.since, app.read = 0, self.mock()
        chain = lambda: app.work[0]
        for jobs, to in ((["review"], "1"), (["review", "told"], "2"), (["review", "stopped"], "1"), (["review", "running"], "2"), (["review", "blocked"], "2"), (["stopped"], "1")):
            self.work(*jobs)
            self.assertEqual(app.latest(chain())["id"], to, jobs)

    def test_only_an_earlier_job_of_the_project_is_continued(self):
        app = self.app
        app.jobs = {"a": [dict(id=i, status="review", policy=policy, prompt="x" + orcmail.CONTINUES.format(to)) for i, to, policy in (
            ("1", "2", "submitted"), ("2", "2", "submitted"), ("3", "9", "submitted"), ("4", "5", "submitted"), ("5", "1", "chat"), ("6", "5", "submitted"))]}
        app.arrange()
        self.assertEqual(sorted(i for _, i in app.order), ["1", "2", "3", "4", "6"])

    def test_what_a_chat_does(self):
        app, now = self.app, orcmail.time.time()
        job = dict(id="4", project="a", policy="chat", status="running")
        self.assertEqual(app.state(job), "active")
        self.assertEqual(app.state(dict(job, status="failed")), "idle")
        chat = app.windows["a", "4"] = dict(id="@1", text=["hi"], seen=["hi"], moved=now - 9, here=now - 9)
        self.assertEqual(app.state(job), "open")
        chat.update(text=["hi", "th"], moved=now)
        self.assertEqual(app.state(job), "working")
        chat.update(moved=now - 9)
        self.assertEqual(app.state(job), "your turn")
        chat.update(text=["hi"])
        self.assertEqual((app.state(job), app.turns()), ("open", 0))
        chat.update(text=["Trust it?", "❯ 1. No", "  2. Yes"], seen=["Trust it?", "❯ 1. No", "  2. Yes"])
        self.assertEqual(app.state(job), "your turn")  # you saw it, and it still waits
        chat.update(inside="1")
        self.assertEqual(app.state(job), "open")  # you are there


class Screen(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orcmail-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.bin = self.tmp/"bin"
        self.bin.mkdir()
        self.tool("orc", f'[[ ! -e "{self.tmp}/down" ]] || {{ echo "orc: No route to host" >&2; exit 1; }}\n'
                         f'echo "$*" >> "{self.tmp}/calls"\nexec "{ORC}" "$@"')
        # An editor that writes what the test wants above the rest.
        self.tool("ed-test", f'cp "${{@: -1}}" "{self.tmp}/template"\n[[ -e "{self.tmp}/say" ]] || exit 0\n'
                             f'python3 - "${{@: -1}}" "{self.tmp}/say" <<"P"\n'
                             'import sys\np, say = sys.argv[1:]\nopen(p, "a").write(open(say).read())\nP')
        for name in ("orcmail", "orcchat"):
            (self.bin/name).symlink_to(HERE/"orcmail")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("ORC_", "TMUX", "GIT_"))}
        self.env.update(PATH=f"{self.bin}:{self.env['PATH']}", ORC_HOME=str(self.tmp/"state"), ORCMAIL_HOME=str(self.tmp/"mail"),
                        VISUAL="ed-test", TERM="xterm-256color", GIT_CONFIG_GLOBAL="/dev/null", GIT_PAGER="less")
        (self.tmp/"mail").mkdir(0o700)
        (self.tmp/"mail/seen.json").touch(0o600)
        (self.tmp/"mail/seen.json").write_text('{"since": 0}')  # what these tests did before they start orcmail is mail
        self.repo = self.project("demo")
        self.addCleanup(lambda: self.tmux("kill-server", ok=None))

    def tool(self, name, code):
        (self.bin/name).write_text("#!/bin/bash\n" + code + "\n")
        (self.bin/name).chmod(0o700)

    def sh(self, *cmd, ok=True, cwd=None):
        p = subprocess.run([str(c) for c in cmd], env=self.env, cwd=cwd or self.repo, text=True, capture_output=True, timeout=30)
        if ok is not None:
            self.assertEqual(p.returncode == 0, ok, f"{cmd}\n{p.stdout}{p.stderr}")
        return p.stdout

    def project(self, name):
        repo = self.tmp/"code"/name
        repo.mkdir(parents=True)
        for cmd in (("git", "init", "-qb", "main"), ("git", "config", "user.name", "T"), ("git", "config", "user.email", "t@example.invalid"),
                    ("git", "commit", "-q", "--allow-empty", "-m", name), (ORC, "init", name, "--local")):
            self.sh(*cmd, cwd=repo)
        return repo

    def job(self, prompt, code="true", repo=None):
        self.sh(ORC, "run", "--", prompt, cwd=repo)
        self.sh(ORC, "worker", "--once", "--agent", "claude,default", "--", "bash", "-c", code, cwd=repo)

    def rows(self, *args):
        return json.loads(self.sh(ORC, "--json", *args))

    def tmux(self, *args, ok=True):
        return self.sh("tmux", "-L", f"{self.tmp.name}-{self.opened}", "-f", "/dev/null", *args, ok=ok)

    opened = 0

    def open(self, size=(100, 30), name="orcmail"):
        self.opened += 1  # a new tmux each time, the old one may still be closing
        self.tmux("new-session", "-d", "-s", "m", "-x", size[0], "-y", size[1],
                  f"{self.bin}/{name} 2>{self.tmp}/err; echo LEFT $?; sleep 60")

    def screen(self):
        return self.tmux("capture-pane", "-p", "-t", "m")

    def see(self, *texts, gone=(), seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            s = self.screen()
            if all(t in s for t in texts) and not any(t in s for t in gone):
                return s
            time.sleep(.05)
        self.fail(f"wanted {texts}, not {gone}\n{s}\n{(self.tmp/'err').read_text()}")

    def see_row(self, *texts):
        """All of it in one line."""
        end = time.time() + 10
        while time.time() < end:
            if any(all(t in line for t in texts) for line in self.screen().split("\n")):
                return
            time.sleep(.05)
        self.fail(f"no line with {texts}\n{self.screen()}")

    def keys(self, *keys):
        for k in keys:
            self.tmux("send-keys", "-t", "m", k)
            time.sleep(.05)

    def write(self, text):
        self.tmux("send-keys", "-t", "m", "-l", "--", text)

    def say(self, text):
        (self.tmp/"say").write_text(text)

    # Reading

    def test_list_groups_and_reads(self):
        other = self.project("other")
        self.job("Fix the parser\nwith care", 'echo x > made; "$ORC_BIN" memo "All **fixed**"')
        self.job("Look around", '"$ORC_BIN" memo "Nothing odd"', other)
        self.sh(ORC, "run", "Still waiting")
        self.open()
        s = self.see("Inbox", "Working", "Fix the parser", "Look around", "Still waiting", "● online", gone=("Done", "need you", "needs you", "1 working"))
        self.assertIn("to merge", s)
        self.assertLess(s.index("Fix the parser"), s.index("Still waiting"))
        self.assertLess(s.index("Look around"), s.index("Still waiting"))
        self.keys("Enter")
        s = self.see("All fixed", "Fix the parser", "with care", "1 file changed")
        self.assertEqual(s.count("All fixed"), 1)
        self.keys("q")
        self.see("Inbox")
        self.keys("q")
        self.see("LEFT 0")
        self.assertEqual((self.tmp/"err").read_text(), "")

    def test_hostile_report_is_only_text(self):
        self.job("x", 'printf "echo" >/dev/null; "$ORC_BIN" memo "$(printf \'\\033]0;evil\\007\\033[2Jstill here\')"')
        self.open()
        self.see("answered")
        self.keys("Enter")
        self.see("still here", "Report")

    def test_opens_at_once_from_the_last_list_when_the_server_is_away(self):
        self.job("Remember me", "echo x > made")
        self.open()
        self.see("Remember me", "● online")
        self.keys("q")
        self.see("LEFT 0")
        self.tmux("kill-server")
        (self.tmp/"down").touch()
        self.open()
        self.see("Remember me", "No route to host", "● offline", gone=("● online",))
        (self.tmp/"down").unlink()
        self.keys("u")
        self.see("● online", gone=("No route to host", "● offline"))

    def test_small_and_odd_windows(self):
        self.job("雪"*80, "echo x > made")
        self.open((40, 8))
        self.see("雪")
        for w, h in ((20, 5), (9, 3), (100, 30)):
            self.tmux("resize-window", "-t", "m", "-x", w, "-y", h)
            time.sleep(.4)
            self.keys("Enter", "q", "j", "k")
        self.see("Inbox", "雪")

    def test_long_list_scrolls(self):
        for n in range(1, 31):
            self.sh(ORC, "run", f"Task number {n}.")
        self.open((80, 12))
        self.see("Working", "Task number 30.")
        self.keys("G")
        self.see("Task number 1.", gone=("Task number 30.",))
        self.keys("k", "k")
        self.see("Task number 3.")
        self.keys("g")
        self.see("Working", "Task number 30.")

    def test_empty_and_new(self):
        self.open()
        self.see("No jobs yet")

    # Acting

    def test_merge_asks_first(self):
        self.job("Add it", "echo x > made")
        self.open()
        self.see("Add it")
        self.keys("m")
        self.see("Merge", "into main?")
        self.keys("n")
        self.see("Add it", gone=("into main?",))
        self.assertFalse((self.repo/"made").exists())
        self.keys("m")
        self.see("into main?")
        self.keys("y")
        self.see("Merged job 1", "Nothing waits for you", gone=("Inbox", "Add it"))
        self.assertTrue((self.repo/"made").exists())
        self.keys("Tab", "Tab")
        self.assertNotIn("●   1", self.see("Jobs", "Add it", "done"))  # you know what you did yourself

    def test_a_follow_up_takes_the_first_job_with_it(self):
        self.job("Add it", "echo x > made")
        self.sh(ORC, "reply", 1, "More")
        self.sh(ORC, "worker", "--once", "--agent", "claude,default", "--", "bash", "-c", "echo y > more")
        self.job("Something else", "echo z > other")
        self.open()
        self.see("Inbox", "Mail 2", "1  Add it", "3  Something else", gone=("More",))
        self.keys("j", "d")
        self.see("+x", "+y")  # all that a merge brings, not only the last part
        self.keys("q")
        self.see("Mail 2")
        self.keys("m")
        self.see("Merge job 1")
        self.keys("y")
        self.see("Merged job 1", gone=("with it",))
        self.keys("BTab", "Enter")
        self.see("demo  1", "Report", "You", "Merged into main", "More")
        self.assertEqual([j["status"] for j in self.rows("log")], ["review", "completed", "completed"])

    def test_conflicts_go_to_an_agent(self):
        (self.repo/"song").write_text("la\n")
        self.sh("git", "add", ".")
        self.sh("git", "commit", "-qm", "Song")
        for word in ("one", "two"):
            self.sh(ORC, "run", f"Sing {word}")
        for word in ("one", "two"):
            self.sh(ORC, "worker", "--once", "--agent", "claude,default", "--", "bash", "-c", f"echo {word} >> song")
        self.sh(ORC, "merge", 1)
        self.open()
        self.see("Sing two", "Inbox")
        self.keys("m")
        self.see("Merge job 2")
        self.keys("y")
        self.see("Job 2 conflicts with main in song. Let an agent sort it out?  y / n")
        self.assertEqual(self.sh("git", "status", "--porcelain"), "")
        self.keys("y")
        self.see("An agent sorts it out", "Working", "2  Sing two", "queued", gone=("Inbox", "Sort out"))
        self.sh(ORC, "worker", "--once", "--agent", "claude,default", "--", "bash", "-c",
                'grep -q "^<<<<<<<" song && sed -i "/^[<=>]\\{7\\}/d" song; "$ORC_BIN" memo "Both sing now"')
        self.keys("u")
        self.see("2  Sing two", "to merge", gone=("Working", "Sort out"))
        self.keys("g", "Enter")
        self.see("demo  2", "Both sing now", "You", "Sort out the conflicts between job 2 and main, in song.", gone=("<<<<", "This continues"))
        self.keys("q", "d")
        self.see("+two", gone=("+one", "<<<<"))
        self.keys("q")
        self.see("Mail 1")
        self.keys("m")
        self.see("Merge job 2")
        self.keys("y")
        self.see("Merged job 2", gone=("Inbox", "with it"))
        self.assertEqual({j["status"] for j in self.rows("log")}, {"completed"})
        self.assertIn("Merge job 3: Sort out the conflicts between job 2 and main, in song.", self.sh("git", "log", "-1", "--format=%s"))
        self.assertEqual((self.repo/"song").read_text(), "la\none\ntwo\n")

    def test_failed_merge_is_explained(self):
        (self.repo/"made").write_text("mine\n")
        self.sh("git", "add", ".")
        self.job("Add it", "echo x > made")
        self.open()
        self.see("Add it")
        self.keys("m")
        self.see("into main?")
        self.keys("y")
        self.see("Nothing was merged")
        self.assertEqual(self.rows("show", 1)[0]["status"], "review")

    def test_close(self):
        self.job("Add it", "echo x > made")
        self.open()
        self.see("Add it")
        self.keys("e")
        self.see("Close")
        self.keys("y")
        self.see("Closed job 1", gone=("Inbox",))
        self.assertEqual(self.rows("show", 1)[0]["status"], "completed")

    def test_answer_an_agent_that_waits(self):
        self.sh(ORC, "run", "Ask me")
        p = subprocess.Popen([ORC, "worker", "--once", "--", "bash", "-c", '"$ORC_BIN" block "Which color?"; "$ORC_BIN" show > got'],
                             env=self.env, cwd=self.repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        self.open()
        self.see("asks you", "Ask me", seconds=25)
        self.keys("r")
        self.see("Answer to 1   Ask me", "Question", "Which color?")  # you see what you answer
        self.write("-- blue; $(touch pwned) please")
        self.keys("Enter")
        self.see("Sent", gone=("Answer to 1",))
        p.wait(20)
        self.assertIn("-- blue; $(touch pwned) please", json.dumps(self.rows("show", 1)[0]["thread"]))

    def test_reply_to_a_finished_job_continues_from_its_branch(self):
        self.job("Add it", 'echo x > made; "$ORC_BIN" memo "Added made"')
        self.open()
        self.see("Add it")
        self.keys("r")
        self.see("Reply to 1", "Added made")
        self.write("Now add a test")
        self.keys("Enter")
        self.see("An agent goes on with job 1", "Working", "1  Add it", "queued", gone=("Now add a test", "Inbox"))  # back in the list, where you were
        job = self.rows("show", 2)[0]
        self.assertEqual(job["base"], self.sh("git", "rev-parse", self.rows("show", 1)[0]["branch"]).strip())
        for part in ("Now add a test", "Add it", "Added made"):
            self.assertIn(part, job["prompt"])
        self.assertTrue(job["prompt"].startswith("Now add a test"))
        self.keys("Enter")
        s = self.see("You", "Now add a test", "default", "Added made", "q back", gone=("This continues",))
        self.assertLess(s.index("Now add a test"), s.index("Added made"))  # the newest first
        self.keys("r")
        self.see("Reply to 1   Add it")
        self.keys("Escape")
        self.see("Added made", "q back", gone=("Reply to 1", "Working"))

    def test_a_question_at_the_end_waits_for_you(self):
        self.open()
        self.see("No jobs yet", "● online")
        self.job("Pick a color", '"$ORC_BIN" memo "I changed nothing. Red or blue?"')
        self.job("Count", '"$ORC_BIN" memo "There are 42."')
        self.keys("u")
        self.see("Mail 2", "Inbox", "asks you", "answered", gone=("Archive ",))
        self.keys("G", "Enter")
        self.see("There are 42.", "e archive")
        self.keys("q")
        self.see("Mail 2", "answered", gone=("There are",))
        self.keys("e")
        self.see("Mail 1", "Inbox", "Pick a color", "asks you", gone=("Count",))
        self.keys("g", "r")
        self.write("Blue")
        self.keys("Enter")
        self.see("An agent goes on with job 1", "Working", "1  Pick a color", gone=("Inbox", "Blue"))
        self.sh(ORC, "worker", "--once", "--agent", "claude,default", "--", "bash", "-c", 'echo blue > color')
        self.keys("u")
        self.see("Mail 1", "1  Pick a color", "to merge")

    def test_a_reply_that_came_to_nothing_leaves_what_was_there(self):
        self.job("Add it", 'echo x > made; "$ORC_BIN" memo "Added made"')
        self.sh(ORC, "reply", 1, "Break it")
        self.sh(ORC, "worker", "--once", "--agent", "claude,default", "--", "bash", "-c", "exit 3")
        self.open()
        self.see("1  Add it", "failed")
        self.keys("e")
        self.see("Drop the last reply to job 1?")
        self.keys("y")
        self.see("1  Add it", "to merge", gone=("failed",))
        self.keys("r")
        self.write("Try again")
        self.keys("Enter")
        self.see("queued", "1  Add it")
        self.keys("s")
        self.see("Stop job 1?")
        self.keys("y")
        self.see("1  Add it", "to merge", gone=("queued",))
        self.keys("e")
        self.see("Close job 1 without merging?")
        self.keys("y")
        self.see("Closed job 1", gone=("Inbox",))
        self.assertNotIn("review", {j["status"] for j in self.rows("log")})

    def test_a_reply_that_fails_is_kept(self):
        self.job("Add it", "echo x > made")
        self.open()
        self.see("Add it")
        (self.tmp/"down").touch()
        self.keys("r")
        self.write("Precious words")
        self.keys("Enter")
        self.see("No route to host", "Precious words", "enter send")
        (self.tmp/"down").unlink()
        self.keys("Enter")
        self.see("An agent goes on with job 1")
        self.assertIn("Precious words", self.rows("show", 2)[0]["prompt"])

    def test_new_job(self):
        self.project("other")
        self.job("First", "true")
        self.open()
        self.see("First")
        self.keys("n")
        self.see("New job", "claude on", "usual model", "First", "enter start")  # the list stays
        self.write("Write docs")
        self.keys("C-j", "C-j")
        self.write("for everything")
        self.keys("Enter")
        self.see("Started job 2", "Working", "Write docs", "First", gone=("New job",))
        job = self.rows("show", 2)[0]
        self.assertEqual((job["project"], job["prompt"], job["agent"]), ("demo", "Write docs\n\nfor everything", "claude"))

    def test_the_choices_are_on_the_screen(self):
        self.sh(ORC, "run", "--agent", "claude", "--model", "haiku", "First")
        self.sh(ORC, "worker", "--once", "--agent", "claude", "--", "true")
        self.open()
        self.see("First", "● online")
        self.keys("n", "Tab", "Tab")
        self.see("New job", "usual model   haiku", "enter start")
        self.keys("Down")
        self.see_row("New job", "claude", "haiku")
        self.keys("Tab")
        self.see("What should the agent do?", gone=("usual model",))
        self.write("Second")
        self.keys("Enter")
        self.see("Started job 2")
        self.assertEqual(self.rows("show", 2)[0]["model"], "haiku")

    def test_try_before_you_merge(self):
        self.job("Add it", "echo x > made")
        (self.repo/"mine").write_text("later\n")  # main went on
        self.sh("git", "add", ".")
        self.sh("git", "commit", "-qm", "Later")
        self.open()
        self.see("Add it", "● online")
        self.keys("t")
        self.see("demo  try 1  Add it", "ctrl-q back", "with job 1 merged", seconds=20)
        self.write("cat made mine; echo junk > junk; echo in ${PWD##*mail/}")
        self.keys("Enter")
        self.see("x\nlater", "in try/demo/1")
        self.keys("C-q")
        self.see("Inbox", "to merge", gone=("junk",))
        self.assertFalse((self.repo/"made").exists() or (self.repo/"junk").exists())
        self.assertEqual(self.sh("git", "status", "--porcelain"), "")
        self.keys("t")
        self.see("in try/demo/1", "ctrl-q back")  # it stayed open
        self.keys("C-q")
        self.see("Inbox")
        folder = self.tmp/"mail/try/demo/1"
        self.assertTrue((folder/"junk").exists())
        self.keys("m")
        self.see("Merge job 1")
        self.keys("y")
        self.see("Merged job 1", gone=("Inbox",))
        end = time.time() + 5
        while folder.exists() and time.time() < end:
            time.sleep(.05)
        self.assertFalse(folder.exists())
        self.assertEqual(len(self.sh("git", "worktree", "list").splitlines()), 2)  # ours, and that of the job
        self.keys("BTab")
        self.see("Jobs", "Add it")
        self.keys("t")
        self.see("already in your project")

    def test_what_you_change_while_you_try_is_kept(self):
        self.job("Add it", "echo x > made")
        self.open()
        self.see("Add it", "● online")
        self.keys("t")
        self.see("ctrl-q back", "with job 1 merged", seconds=20)
        self.write("echo y > made; exit")
        self.keys("Enter")
        self.see("Inbox", gone=("ctrl-q back",))
        self.keys("e")
        self.see("Close job 1")
        self.keys("y")
        self.see("Your own changes are still in", "try/demo/1")
        self.assertEqual((self.tmp/"mail/try/demo/1/made").read_text(), "y\n")

    def test_try_shows_the_next_version_and_one_with_conflicts(self):
        self.job("Add it", "echo one > made")
        self.open()
        self.see("Add it", "● online")
        self.keys("t")
        self.see("ctrl-q back", "with job 1 merged", seconds=20)
        self.keys("C-q")
        self.sh(ORC, "reply", 1, "More")
        self.keys("u")
        self.see("queued")
        self.keys("t")
        self.see("still working")
        self.sh(ORC, "worker", "--once", "--agent", "claude,default", "--", "bash", "-c", "echo two > made")
        (self.repo/"made").write_text("mine\n")
        self.sh("git", "add", ".")
        self.sh("git", "commit", "-qm", "Mine")
        self.keys("u")
        self.see("to merge")
        self.keys("t")
        self.see("without the last changes", "conflicts", "ctrl-q back", seconds=20)
        self.write("cat made")
        self.keys("Enter")
        self.see("two")

    def test_what_you_do_not_send_waits_for_you(self):
        self.job("First", "true")
        self.open()
        self.see("First")
        self.keys("n")
        self.write("Half a tho")
        self.keys("Escape")
        self.see("First", "enter read", gone=("Half",))
        self.keys("q")
        self.see("LEFT 0")
        self.open()
        self.see("First")
        self.keys("n")
        self.see("Half a tho")
        self.write("ught")
        self.keys("Enter")
        self.see("Started job 2", "Half a thought")
        self.keys("n")
        self.see("New job", gone=("Half a thought▏",))
        self.assertEqual(self.rows("show", 2)[0]["prompt"], "Half a thought")

    def test_pasted_lines_are_text(self):
        self.job("First", "true")
        self.open()
        self.see("First")
        self.keys("n")
        self.see("New job")
        self.tmux("set-buffer", "one\ntwo m e y\n")
        self.tmux("paste-buffer", "-p", "-r", "-t", "m")
        self.see("one", "two m e y", "New job")
        self.keys("Enter")
        self.see("Started job 2")
        self.assertEqual(self.rows("show", 2)[0]["prompt"], "one\ntwo m e y")

    def test_your_editor_for_long_text(self):
        self.job("First", "true")
        self.open()
        self.see("First")
        self.keys("n")
        self.write("Short")
        self.say(" and long\n\ntext")
        self.keys("C-g")
        self.see("Short and long", "text", "enter start")
        self.keys("Enter")
        self.see("Started job 2")
        self.assertEqual(self.rows("show", 2)[0]["prompt"], "Short and long\n\ntext")

    # Wide: the report is beside the list

    def test_wide_shows_the_report_beside_the_list(self):
        self.job("Look around", '"$ORC_BIN" memo "Nothing odd"; echo x > a')
        self.job("Add it", 'seq 80 | sed "s/$/. step/" > made; "$ORC_BIN" memo "$(cat made)"')
        self.open((160, 30))
        s = self.see("Inbox", "Look around", "Report", "1. step", "1 file changed")
        self.assertRegex(s, r"Inbox .*│")
        self.keys("Space")
        self.see("30. step", "Look around", gone=("  1. step",))  # without leaving the list
        self.keys("Enter", "G")
        self.see("80. step", "Look around")
        self.keys("q", "j")
        self.see("Nothing odd", gone=("80. step",))
        self.keys("r")
        self.see("Reply to 1", "Nothing odd", "Add it")

    def test_wide_shows_a_running_job_live(self):
        self.sh(ORC, "run", "Count")
        p = subprocess.Popen([ORC, "worker", "--once", "--", "bash", "-c", 'echo "step one"; sleep 4; echo x > made; "$ORC_BIN" memo "All counted"'],
                             env=self.env, cwd=self.repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        self.open((160, 30))
        self.see("Count", "Working", "step one", "live")
        self.see("Inbox", "All counted", gone=("step one",), seconds=15)  # its report takes the place

    def test_diff_opens_and_returns(self):
        self.job("Add it", "echo hello-made > made")
        self.open()
        self.see("Add it")
        self.keys("d")
        self.see("+hello-made", "changes of 1", "q back")
        self.keys("q")
        self.see("Inbox", gone=("+hello-made",))
        for key in ("d", "d"):
            self.keys(key)
            self.see("+hello-made")
            self.keys("C-q")
            self.see("Inbox", gone=("+hello-made",))
    def test_the_live_view_scrolls_and_goes_on(self):
        go = self.tmp/"go"
        self.sh(ORC, "run", "Count")
        p = subprocess.Popen([ORC, "worker", "--once", "--", "bash", "-c",
                              f"seq -f 'line %g.' 200; until [[ -e '{go}' ]]; do sleep .05; done; seq -f 'line %g.' 201 300; echo '> the end'"],
                             env=self.env, cwd=self.repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        self.open()
        self.see("Count", "● online")
        self.keys("w")
        self.see("line 200.", "live", "G live")
        self.keys("k")
        self.see("line 199.", "earlier", gone=("line 200.",))
        self.keys("g")
        self.see("line 1.", gone=("line 199.",))
        go.touch()
        p.wait(20)
        self.see("line 1.", "ended", gone=("line 201.",))  # what comes in does not move it
        self.keys("G")
        self.see("line 300.", "the end")
        self.tmux("resize-window", "-t", "m", "-x", "60", "-y", "20")
        self.see("line 300.", "the end")
        self.keys("q")
        self.see("Mail", "Count", gone=("line 300.",))
        self.keys("w")  # and later
        self.see("line 300.", "ended")

    def test_the_foot_shows_what_matters_here(self):
        self.job("Add it", "echo x > made")
        self.open((80, 24))
        self.see("enter read", "n job", "c chat", "tab chats", "? keys", "q quit", "● online", gone=("m merge",))
        self.keys("Enter")
        self.see("Report", "r reply", "d diff", "t try", "w output", "m merge", "e close", "q back", gone=("s stop",))
        self.keys("?")
        self.see("take over a job", "check now", gone=("Report",))
        self.keys("q")
        self.see("Report", gone=("check now",))

    def chats(self, code):
        p = subprocess.Popen([ORC, "worker", "--name", "laptop", "--chats", "--agent", "claude", "--", "bash", "-c", code],
                             env=self.env, cwd=self.repo, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.terminate(), p.wait(20)))

    def test_a_chat_stays_open_behind_the_list(self):
        self.chats('echo "CHATTING $ORC_PROMPT"; read -r')
        self.open()
        self.see("No jobs yet", "● online")
        self.keys("c")
        self.see("New chat", "claude on laptop", "enter open")
        self.write("why? #(touch pwned) %H #[reverse]")
        self.keys("Enter")
        s = self.see("CHATTING why?", "demo  1  why? #(touch pwned) %H #[reverse]", "ctrl-q back", seconds=20)
        self.assertNotIn("[orc-", s)  # the bar of the session's own tmux
        for size in ((90, 20), (120, 35)):
            self.tmux("resize-window", "-t", "m", "-x", size[0], "-y", size[1])
            time.sleep(.6)
            s = self.see("CHATTING why?", "ctrl-q back")
            self.assertNotIn("[orc-", s)
        self.keys("C-q")
        self.see("Chats", "why?", "open", gone=("ctrl-q back", "Working"))
        (self.tmp/"down").touch()  # it is still open, so nothing has to connect
        self.keys("Enter")
        self.see("CHATTING why?", "ctrl-q back", seconds=1)
        (self.tmp/"down").unlink()
        self.keys("C-b", "d")  # tmux's own way out
        self.see("why?", "active", gone=("CHATTING",))
        self.keys("Enter")
        self.see("CHATTING why?")
        self.keys("Enter")  # its agent ends, and the chat stays
        self.see("why?", "idle", gone=("active", "CHATTING"))
        self.keys("Enter")
        self.see("CHATTING", gone=("CHATTING why?",))
        self.keys("C-q")
        self.see("why?", "open")
        self.keys("s")
        self.see("Stop chat 1?")
        self.keys("y")
        self.see_row("why?", "idle")
        self.assertFalse((self.repo/"pwned").exists())
        self.keys("q")
        self.see("LEFT 0")

    def test_a_chat_says_when_it_is_your_turn(self):
        self.chats('echo READY; read -r; for i in 1 2 3 4 5 6; do echo "step $i"; sleep .5; done; echo ANSWER; read -r')
        self.open((160, 30))
        self.see("● online")
        self.keys("c", "Enter")
        self.see("READY", seconds=20)
        self.keys("go", "Enter")
        self.see("step 1")
        self.keys("C-q")
        self.see("working", "step 2", "Mail")  # beside the list you see what it does
        self.see("your turn", "ANSWER", "Chats 1", gone=("working",))
        self.keys("Enter")
        self.see("ctrl-q back")
        time.sleep(1)
        self.keys("C-q")
        self.see("open", gone=("your turn", "Chats 1"))

    def test_a_chat_that_asks_for_a_choice_is_your_turn(self):
        self.chats('printf "Trust it?\\n\\n > No, exit\\n   Yes\\n\\n enter to confirm, esc to cancel\\n"; read -r')
        self.open()
        self.see("● online")
        self.keys("c", "Enter")
        self.assertNotIn("need", self.see("Trust it?", "ctrl-q back", seconds=20))
        time.sleep(.6)
        self.keys("C-q")
        self.see("Chats 1", "your turn")

    def test_chats_have_a_name_and_a_last_screen(self):
        self.chats('printf "> "; read -r a; echo "answer to $a"; printf "> "; read -r')
        self.open((160, 30))
        self.see("● online")
        self.keys("c", "Enter")
        self.see("ctrl-q back", ">", seconds=20)
        self.write("What is this?")
        self.keys("Enter")
        self.see("answer to")
        time.sleep(.5)
        self.keys("C-q")
        self.see("1  What is this?")
        self.keys("q")
        self.see("LEFT 0")
        self.open((160, 30), "orcchat")
        self.see("1  What is this?", "active", "answer to What is this?")

    def test_archive_a_chat_and_go_on_with_it(self):
        self.chats('echo READY; read -r')
        self.open()
        self.see("● online")
        for n in 1, 2:
            self.keys("c")
            self.write(f"talk {n}")
            self.keys("Enter")
            self.see("READY", "ctrl-q back", seconds=20)
            self.keys("Enter")
            self.see_row(f"talk {n}", "idle")
        self.keys("e")
        self.see("Archived chat 2", "talk 1", gone=("talk 2",))
        self.keys("Tab")
        self.see("talk 2", "archived", "tab mail", gone=("talk 1",))
        self.keys("Enter")
        self.see("READY", "ctrl-q back", seconds=20)
        self.keys("C-q")
        self.see("talk 1", "talk 2", "open", "tab archive", gone=("archived",))  # back with the others
        time.sleep(2.5)
        self.keys("e")  # its agent only waits, so there is nothing to ask
        self.see("Archived chat 2", gone=("talk 2",))
        time.sleep(6)
        self.see("talk 1", gone=("talk 2",))
        self.assertEqual({j["id"]: j["status"] for j in self.rows("log")}["2"], "completed")

    def test_a_reply_brings_a_job_back(self):
        self.job("Add it", "echo x > made")
        self.sh(ORC, "merge", 1)
        self.open()
        self.see("Nothing waits for you", "● online")
        self.keys("BTab")
        self.see("Jobs", "1  Add it", "done")
        self.keys("r")
        self.write("More")
        self.keys("Enter")
        self.see("Working", "1  Add it", "queued", "An agent goes on with job 1")

    def test_a_merged_chat_stays_open(self):
        self.chats('echo READY; read -r; echo x > made; [ -e ../again ] || { touch ../again; exit; }; read -r')
        self.open()
        self.see("● online")
        self.keys("c", "Enter")
        self.see("READY", seconds=20)
        self.keys("Enter")
        self.see_row("Chat ", "idle")
        self.keys("m")
        self.see("Merge chat 1 into main?")
        self.keys("y")
        self.see("Merged chat 1", "idle")
        self.assertTrue((self.repo/"made").exists())

    def test_mail_that_comes_shows_in_a_chat(self):
        self.chats('echo READY; read -r')
        self.open()
        self.see("● online")
        self.keys("c", "Enter")
        self.see("READY", "ctrl-q back", gone=("1 needs you",), seconds=20)
        self.job("Add it", "echo x > made")
        self.see("READY", "1 needs you", seconds=20)

    def test_leaves_nothing_behind(self):
        self.chats('echo READY; read -r')
        temporary = self.tmp/"t"
        temporary.mkdir()
        self.env["TMPDIR"] = str(temporary)
        running = lambda: subprocess.run(["pgrep", "-fc", f"{self.tmp}/bin/(orcchat --inside|orc attach)"], capture_output=True, text=True).stdout.strip()
        for quit in (lambda: (self.keys("C-q"), self.see("Chats"), self.keys("q"), self.see("LEFT 0")), lambda: self.tmux("kill-server")):
            self.open(name="orcchat")
            self.see("● online")
            self.keys(*(["c"] if quit.__code__.co_names[0] == "keys" else []), "Enter")
            self.see("READY", seconds=20)
            quit()
            end = time.time() + 5
            while time.time() < end and (running() != "0" or any(temporary.iterdir())):
                time.sleep(.1)
            self.assertEqual((running(), list(temporary.iterdir())), ("0", []))
        self.assertEqual(self.rows("show", 1)[0]["status"], "running")  # the agent goes on

    def test_a_chat_without_a_free_worker_says_it_waits(self):
        self.job("Add it")  # its worker is known, and takes no chats
        self.open()
        self.see("Add it", "● online")
        self.keys("c", "Enter")
        self.see("Waiting for the agent to start")
        self.keys("C-q")
        self.see("Chats", "open")

    def test_close_failed_jobs(self):
        for n in (1, 2, 3):
            self.job(f"Break {n}", "echo x > made; exit 1")
        self.open()
        self.see("Inbox", "Break 3", "failed", "● online")
        for n in (3, 2, 1):  # the cursor goes to the next one by itself
            self.keys("e")
            self.see(f"Close job {n} without merging?")
            self.keys("y")
            self.see(f"Closed job {n}")
        self.see("Nothing waits for you", gone=("Inbox",))
        self.keys("Tab", "Tab")
        self.see("Break 1", "Break 2", "Break 3", "stopped")

    def test_what_changed_while_open_shows_up(self):
        self.open()
        self.see("No jobs yet")
        self.job("Fresh", "echo x > made")
        self.keys("u")
        self.see("Fresh", "Inbox")

    # Speed and privacy

    def test_fast_and_private(self):
        self.job("Add it", "echo x > made")
        self.open()
        self.see("Add it", "Inbox")
        self.keys("q")
        self.see("LEFT 0")
        self.tmux("kill-server")
        self.tool("orc", "sleep 5")
        start = time.time()
        self.open()
        self.see("Add it")
        self.assertLess(time.time() - start, .8)
        start = time.time()
        self.keys("c")
        self.see("New chat", "claude on")
        self.assertLess(time.time() - start, .5)
        mail = self.tmp/"mail"
        for path in (mail, *mail.rglob("*")):
            self.assertEqual(path.stat().st_mode & 0o77, 0, path)


if __name__ == "__main__":
    unittest.main()
