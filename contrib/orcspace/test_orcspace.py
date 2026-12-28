"""Drives the real orcspace in a real terminal (tmux), with a real orc in a throwaway home.

    python3 test_orcspace.py [-k NAME]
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
loader = importlib.machinery.SourceFileLoader("orcspace", str(HERE/"orcspace"))
spec = importlib.util.spec_from_loader("orcspace", loader)
orcspace = importlib.util.module_from_spec(spec)
loader.exec_module(orcspace)
ORC = shutil.which("orc") or str(Path.home()/".local/bin/orc")


class Text(unittest.TestCase):
    def test_agent_text_cannot_control_the_terminal(self):
        bad = "a\x1b]0;title\x07b\x1b[2J\x9b31mc\r\u202ed\u200bе\tf\x00"
        for line in orcspace.clean(bad).split("\n"):
            self.assertTrue(all(c.isprintable() for c in line), repr(line))
        self.assertEqual(orcspace.clean("x\ny"), "x\ny")

    def test_a_recording_becomes_the_text_that_stayed(self):
        for raw, text in (("\x1b[1mbold\x1b[0m\n", "bold"), ("10%\r90%\rdone\r\n", "done"), ("\x1b]0;evil\x07ok", "ok"), ("\n", "")):
            self.assertEqual(orcspace.plain(raw), text)

    def test_wrap_fits_and_loses_nothing(self):
        text = "# Head\n\n- one two three four five six seven\n    indented code stays\n" + "x"*50 + "\n雪雪雪雪雪雪雪雪雪雪雪"
        lines = [t for t, _ in orcspace.wrap(text, 20)]
        self.assertTrue(all(orcspace.width(t) <= 20 for t in lines), lines)
        squash = lambda s: "".join(s.split()).replace("#", "")
        self.assertEqual(squash("".join(lines)), squash(text))

    def test_long_unicode_report_in_a_tiny_preview(self):
        text = "雪" * 20000
        lines = [line for line, _ in orcspace.wrap(text, 5)]
        self.assertEqual(lines, ["雪雪"] * 10000)

    def test_every_character_you_write_has_its_place(self):
        for text in ("", "one two three four", "a\n\nb\n", "x"*25, "雪"*9 + " y", "ab  " * 8):
            rows = list(orcspace.places(text, 10))
            self.assertTrue(all(orcspace.width(text[a:b]) <= 10 for a, b in rows), rows)
            self.assertEqual("".join(text[a:b] for a, b in rows), text.replace("\n", ""))
            self.assertEqual((rows[0][0], rows[-1][1]), (0, len(text)))

    def test_resize_to_one_column_makes_progress(self):
        self.assertEqual(next(orcspace.places("雪x", 1)), (0, 1))

    def test_editing(self):
        up, down, left, back = orcspace.curses.KEY_UP, orcspace.curses.KEY_DOWN, orcspace.curses.KEY_LEFT, "\x7f"
        for keys, text in (("abc" + back, "ab"), (["a", "c", left, "b"], "abc"), (["one two", "\x17", "2"], "one 2"),
                           (["ab", "\n", "cd", up, "X", down, "Y"], "abX\ncdY"), (["ab", "\x01", "X", "\x05", "Y"], "XabY"),
                           (["a", "\n", "bcd", "\x15"], "a\n"), ([back, left, up], ""), (["a\tb\x1b[2J"], "a   b[2J"),
                           (["one two six", up, "!"], "one! two six")):
            box = orcspace.Box("new", "New", "start", "", None)
            box.room = 9
            for c in keys:
                box.edit(c)
            self.assertEqual(box.text, text, keys)

    def test_missing_report_is_said_plainly(self):
        job = dict(memo="kept in /x", detail="kept in /x")
        self.assertEqual(orcspace.report(job), "")
        self.assertEqual(orcspace.report(dict(memo="Done", detail="kept")), "Done")


class Title(unittest.TestCase):
    def test_a_chat_is_called_after_what_you_said_first(self):
        for screen, name in ((["Welcome", "❯ ", "  ? for help"], ""), (["❯ why is it slow?", "It reads all", "", "❯ "], "why is it slow?"),
                             ([" > /model x", " > fix it", "ok", " > try this"], "fix it"), (["Trust it?", " ❯ No, exit", "   Yes"], ""),
                             (["› hello", "> quoted", "›"], "hello"), ([], ""), (["a -> b", "x > y"], "")):
            self.assertEqual(orcspace.said_first(screen), name, screen)

    def test_a_diff_becomes_lines_with_a_color(self):
        diff = ("diff --git a/x.py b/x.py\nindex 1..2 100644\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@ def f\n same\n--- old\n+new\x1b[2J\n"
                "diff --git a/logo b/logo\nnew file mode 100644\nBinary files /dev/null and b/logo differ\n")
        said, lines = orcspace.changes(diff)
        self.assertEqual(said, "2 files changed, +1 -1")
        self.assertEqual(lines[:5], [("x.py", "bold"), ("@@ -1,2 +1,2 @@ def f", "dim"), (" same", ""), ("--- old", "red"), ("+new[2J", "green")])
        self.assertIn(("logo", "bold"), lines)
        self.assertEqual(orcspace.changes("")[0], "")

    def test_title_is_the_first_sentence(self):
        for prompt, title in (("\n Fix it. Then test.\nMore", "Fix it"), ("Use v1.2 here", "Use v1.2 here"),
                              ("Just this.", "Just this."), ("", "Chat")):
            self.assertEqual(orcspace.title(dict(prompt=prompt)), title)


class Controls(unittest.TestCase):
    def setUp(self):
        from unittest.mock import Mock, patch
        self.mock = Mock
        with patch.object(orcspace, "projects", return_value={"a": "/a", "b": "/b"}), patch.object(orcspace, "load", return_value={}):
            self.app = orcspace.App()
        saving = patch.object(orcspace, "save")  # these tests write no files
        saving.start()
        self.addCleanup(saving.stop)
        for fd in (self.app.wake_r, self.app.wake_w):
            self.addCleanup(os.close, fd)
        self.app.jobs = {p: [dict(id="1", status="running")] for p in self.app.projects}
        self.app.arrange()
        self.app.scr = Mock()
        self.app.scr.getmaxyx.return_value = (24, 80)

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
        with patch.object(orcspace, "save"), patch.object(orcspace, "rows", return_value=[{"id": "3"}]) as rows, \
                patch.object(orcspace, "git", return_value=self.mock(stdout="commit")):
            self.type(*keys)
        return rows.call_args and [a for a in rows.call_args.args if a != rows.call_args.args[5]]

    def test_empty_list_stays_still_during_refresh(self):
        app = self.app
        app.jobs = {}
        app.arrange()
        app.put = self.mock()
        app.dim = 0
        def message():
            app.draw_list(20, 80)
            return app.put.call_args[0][2]
        app.loading = {"a"}
        self.assertEqual(message(), "Checking...")
        app.loaded("a", [], None, time.time())
        for app.archive in (False, True):
            app.loading = set()
            idle = message()
            self.assertNotEqual(idle, "Checking...")
            app.loading = {"a"}
            self.assertEqual(message(), idle)

    def test_the_server_comes_first_and_what_is_off_last(self):
        self.workers()
        self.assertEqual(self.app.where("a"), [("claude", "oracle", True), ("codex", "oracle", True), ("codex", "laptop", True),
                                               ("claude", "desk", False)])

    def test_a_new_job_goes_where_you_say(self):
        self.workers()
        down, up = orcspace.curses.KEY_DOWN, orcspace.curses.KEY_UP
        self.assertEqual(self.sent("N", *"do it", "\r"), ["/a", "run", "--project", "a", "--request-id", "--agent", "claude",
                                                          "--machine", "oracle", "--", "do it"])
        self.assertEqual(self.sent("N", *"more", "\t", down, "\t", *"gptx", "\x7f", "\r"), [
            "/a", "run", "--project", "a", "--request-id", "--agent", "codex", "--machine", "oracle", "--model", "gpt", "--", "more"])
        self.assertEqual(self.sent("N", *"x", "\r")[6:11], ["codex", "--machine", "oracle", "--model", "gpt"])  # the last choice stays
        self.assertEqual(self.sent("N", *"x", "\t", up, "\r")[-4:], ["--machine", "oracle", "--", "x"])  # another agent has other models
        self.assertEqual(self.sent("N", *"x", "\t", "\t", "\t", down, "\r")[:4], ["/b", "run", "--project", "b"])
        self.assertEqual([j["id"] for j in self.app.jobs["b"]], ["1", "3"])  # it shows at once
        self.assertEqual(self.app.sel, ("a", "1"))  # and the cursor stays where it was

    def test_the_model_comes_from_those_you_used(self):
        app, (up, down) = self.app, (orcspace.curses.KEY_UP, orcspace.curses.KEY_DOWN)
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
        self.type("n", *"x", "\t", "\t", orcspace.curses.KEY_DOWN)
        self.assertEqual((app.chosen()[0], box()[2]), ("claude", "opus"))
        def switch(agent):
            app.box.field = "who"
            while app.chosen()[0] != agent:
                self.type(orcspace.curses.KEY_DOWN)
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
        self.assertEqual(self.sent("n", "\r"), ["/a", "chat", "--project", "a", "--request-id", "--agent", "claude", "--machine", "oracle"])
        self.assertEqual(self.app.attach.call_args.args[0]["id"], "3")
        self.assertEqual(self.app.sel, ("a", "3"))
        self.assertEqual(self.sent("n", *"hé?", "\r")[1::9], ["chat", "hé?"])  # the last choice stays

    def test_a_chat_needs_a_machine_that_is_on(self):
        self.workers()
        self.assertIsNone(self.sent("n", "\t", orcspace.curses.KEY_UP, "\r"))
        self.assertIn("desk is offline", self.app.message)
        self.assertTrue(self.app.box)
        self.type("\x1b")
        self.app.workers = {"a": []}
        self.assertIsNone(self.sent("n", "\r"))
        self.assertIn("orc init", self.app.message)

    def test_an_empty_job_is_not_sent(self):
        self.workers()
        self.assertIsNone(self.sent("N", " ", "\r"))
        self.assertTrue(self.app.box)

    def test_nothing_new_without_a_project(self):
        from unittest.mock import patch
        self.app.background = self.mock()
        with patch.object(orcspace, "projects", return_value={}):
            self.app.refresh()
        self.app.jobs = {}
        self.app.arrange()
        self.type("n")
        self.assertIsNone(self.app.box)
        self.assertIn("orc init", self.app.message)

    def test_chat_draft_is_never_sent_as_a_background_job(self):
        self.workers()
        self.type("n", "private", "\x1b", "N")
        self.assertEqual(self.app.box.text, "")
        self.type("task", "\x1b", "n")
        self.assertEqual(self.app.box.text, "private")

    def test_new_drafts_stay_with_the_project(self):
        self.workers()
        for key in ("n", "N"):
            self.type(key, "alpha", "\x1b", "j", key)
            self.assertEqual(self.app.box.text, "")
            self.type("beta", "\x1b", "k", key)
            self.assertEqual(self.app.box.text, "alpha")
            self.type("\x1b")

    def test_switching_project_before_typing_saves_in_the_destination(self):
        self.workers()
        self.type("n", "\t", "\t", "\t", orcspace.curses.KEY_DOWN, "beta", "\x1b", "n")
        self.assertEqual(self.app.box.text, "")
        self.type("\x1b", "j", "n")
        self.assertEqual(self.app.box.text, "beta")

    def test_slow_project_does_not_hold_up_another_refresh(self):
        from unittest.mock import patch
        app = self.app
        app.loading = {"a"}
        app.workers = {"a": [], "b": []}
        app.background = self.mock()
        with patch.object(orcspace, "projects", return_value=app.projects):
            app.refresh()
            app.refresh()
        app.background.assert_called_once()
        app.loaded("a", None, "No route", time.time())
        app.loaded("b", [dict(id="1", status="running")], None, time.time())
        self.assertFalse(app.online)
        self.assertEqual(app.errors, {"a": "No route"})

    def test_late_preview_cannot_replace_newer_details(self):
        callbacks = []
        app = self.app
        app.background = lambda _, done: callbacks.append(done)
        app.look_up(app.job())
        app.details.clear()
        app.look_up(app.job())
        callbacks[1]({"memo": "finished"}, None)
        callbacks[0]({"memo": "running"}, None)
        self.assertEqual(app.details[app.sel]["memo"], "finished")

    def test_reopening_keeps_selection_until_the_worker_answers(self):
        app = self.app
        app.job().update(policy="chat", status="queued")
        app.windows[app.sel] = dict(reopening=True)
        app.loading = {"a"}
        app.touched = True
        app.loaded("a", [dict(id="1", policy="chat", status="completed")], None, time.time())
        self.assertEqual(app.sel, ("a", "1"))
        self.assertEqual(app.job()["status"], "queued")

    def test_what_fails_is_kept_and_keeps_its_request(self):
        self.workers()
        requests = []
        for keys in (("n", *"do it", "\r"), ("\r",), ("\t", orcspace.curses.KEY_DOWN, "\r")):
            self.sent(*keys, error="offline")
            self.assertIn("offline", self.app.message)
            self.assertEqual(self.app.box.text, "do it")  # one key tries again
            requests.append(self.app.drafts[self.app.box.key]["request"])
        self.assertEqual(requests[0], requests[1])
        self.assertNotEqual(requests[1], requests[2])  # orc refuses the same request for another agent

    def test_the_next_job_does_not_wait_for_this_one(self):
        from unittest.mock import patch
        self.workers()
        app, waiting = self.app, []
        app.background = lambda work, done: waiting.append(done)
        with patch.object(orcspace, "save"), patch.object(orcspace, "git", return_value=self.mock(stdout="commit")):
            self.type("N", *"one", "\r", "N", *"two")
            self.assertEqual(app.box.text, "two")
            waiting[0](None, "offline")
            self.assertEqual(app.box.text, "two")
            self.type("\x1b", "N")
        self.assertEqual(app.box.text, "one")

    def test_an_old_answer_does_not_undo_what_you_did(self):
        app = self.app
        app.loading, before = {"a"}, orcspace.time.time() - 1
        app.add("a", "2", prompt="new")
        app.loaded("a", [dict(id="1", status="running")], None, before)
        self.assertEqual([j["id"] for j in app.jobs["a"]], ["1", "2"])

    def test_jobs_and_chats_are_one_list(self):
        app = self.app
        app.jobs = {"a": [dict(id=str(n), policy=policy, status=status, created=n) for n, (policy, status) in enumerate((
            ("submitted", "review"), ("chat", "idle"), ("chat", "completed"), ("chat", "running"), ("submitted", "completed"), ("submitted", "running")), 1)],
                    "b": [dict(id="7", policy="chat", status="stopped", created=9), dict(id="8", policy="submitted", status="completed", created=-1)]}
        names = lambda: [item if isinstance(item, str) else item["id"] for item in app.list]
        app.arrange()
        self.assertEqual(names(), ["a", "1", "6", "4", "2", "b", "7"])  # what waits for you, then the newest first
        self.assertEqual([app.state(j) for j in app.list if isinstance(j, dict)], ["to merge", "working", "open", "idle", "idle"])
        self.assertEqual(app.waiting(), 1)
        for c in "jjjj":
            app.press(c)
        app.attach = self.mock()
        for c in "\rr":  # there is one thing to do with a chat
            app.press(c)
        self.assertEqual([c.args[0]["id"] for c in app.attach.call_args_list], ["7"]*2)
        app.press("\t")
        self.assertEqual(names(), ["a", "5", "3", "b", "8"])
        app.press("j")
        app.press("\t")
        self.assertEqual(app.sel, ("b", "7"))  # each list keeps its place
        app.press("\t")
        self.assertEqual(app.sel, ("a", "3"))

    def test_workspace_keys_route_by_id_without_sending_chat_input(self):
        app = self.app
        app.workspace = self.mock()
        for key, tool in zip("df/wt", ("diff", "files", "search", "edit", "shell")):
            self.type(key)
            app.workspace.assert_called_with(app.job(), tool)
        self.workers()
        self.type("n", *"df/wtTps")
        self.assertEqual(app.box.text, "df/wtTps")
        self.assertEqual(app.workspace.call_count, 5)

    def test_handoff_keeps_the_source_and_picks_a_new_harness(self):
        self.workers()
        app = self.app
        app.attach = self.mock()
        self.type("s")
        self.assertIsNone(app.box)
        app.job().update(status="idle", policy="chat", branch="orc/x", agent="codex", worker="oracle")
        sent = self.sent("s", *"Review the API", "\t", orcspace.curses.KEY_UP, "\r")
        self.assertEqual(sent[1], "chat")
        self.assertEqual(sent[sent.index("--from")+1], "1")
        self.assertEqual(sent[sent.index("--agent")+1], "claude")
        self.assertEqual(app.job()["parent"], "1")
        self.assertEqual(app.job()["id"], "3")

    def test_workspace_next_to_chat_keeps_focus_on_the_selected_project(self):
        from unittest.mock import patch
        app = self.app
        app.scr.getmaxyx.return_value = (32, 135)
        app.job().update(policy="chat", branch="orc/x", worker="cloud")
        app.windows[app.sel] = {"id": "@2", "pane": "%9"}
        with patch.object(orcspace, "tmux", return_value=self.mock(returncode=0)) as tmux:
            self.type("d")
            args = tmux.call_args.args
            self.assertIn("split-window", args)
            self.assertIn("%9", args)
            self.assertIn("workspace 1 diff --project a", args[-1])
            app.scr.getmaxyx.return_value = (24, 70)
            self.type("f")
            self.assertEqual(tmux.call_args.args[0], "new-window")

    def test_hidden_editor_returns_and_quit_requires_confirmation(self):
        from unittest.mock import patch
        app = self.app
        app.job()["branch"] = "orc/x"
        with patch.object(orcspace, "tmux", return_value=self.mock(returncode=0, stdout="%5\n")) as tmux:
            self.type("w", "w")
            self.assertEqual(tmux.call_args.args, ("select-window", "-t", "%5", ";", "select-pane", "-t", "%5"))
            for key in ("m", "s"):
                self.type(key)
                self.assertIn("Save and close", app.message)
            self.assertTrue(app.press("q"))
            self.assertTrue(app.press("n"))
            self.assertTrue(app.press("q"))
            self.assertFalse(app.press("y"))

    def test_a_blocked_chat_is_a_question_not_an_idle_session(self):
        app = self.app
        app.job().update(policy="chat", status="blocked", memo="Run migrations?")
        app.arrange()
        self.assertEqual(app.waiting(), 1)
        self.assertEqual(app.state(app.job()), "asks you")
        app.reply = self.mock()
        self.type("r")
        app.reply.assert_called_once_with(app.job())

    def test_enter_goes_one_step_further(self):
        app = self.app
        app.attach, app.look_up = self.mock(), self.mock()
        for job, asks in ((dict(status="review", run_status="review", run="1"), "Talk to the agent of job 1?"),
                          (dict(status="running", run_status="running", run="1", interactive="0"), "Stop job 1 and talk"),
                          (dict(status="queued"), "")):
            app.jobs, app.reading, app.ask = {"a": [dict(job, id="1")], "b": []}, False, None
            app.arrange()
            app.press("\r")
            self.assertTrue(app.reading and not app.ask)
            app.press("l")  # the arrow alone never talks to an agent
            self.assertIsNone(app.ask)
            app.press("\r")
            self.assertIn(asks, app.ask[0] if asks else app.message)
        app.attach.assert_not_called()
        app.reading, app.jobs["a"][0] = False, dict(id="1", status="running", run_status="running", interactive="1")
        app.arrange()
        self.assertEqual(app.state(app.job()), "open")  # you talk to it already
        app.press("\r")
        app.attach.assert_called_once()

    def test_a_chat_goes_to_the_archive(self):
        app = self.app
        app.act, app.confirm = self.mock(), self.mock()
        app.jobs = {"a": [dict(id="1", policy="chat", status="idle")], "b": []}
        app.arrange()
        app.press("e")  # nothing stops, so there is nothing to ask
        app.confirm.assert_not_called()
        self.assertEqual(app.act.call_args.args[1]["id"], "1")
        app.jobs["a"][0]["status"] = "running"
        app.press("e")
        self.assertIn("Its agent stops", app.confirm.call_args.args[0])
        app.act.assert_called_once()

    def work(self, *jobs):
        """One piece of work that took these jobs, each a status, or a status and what the agent wrote."""
        done = {"told": ("completed", "completed", "It is 42."), "merged": ("completed", "review", "Merged")}
        self.app.jobs = {"a": [dict(zip(("status", "run_status", "memo"), done.get(s, (s, s, ""))), id=str(n), run=str(n), policy="submitted", branch="orc/x", created=n,
                                    prompt=f"Task {n}", parent=str(n - 1) if n > 1 else "") for n, s in enumerate(jobs, 1)], "b": []}
        self.app.arrange()

    def test_one_piece_of_work_is_one_line(self):
        app = self.app
        app.since = 0
        for jobs, waits, state, new in (
                (["review"], True, "to merge", True), (["review", "queued"], False, "queued", False), (["review", "running"], False, "working", False),
                (["review", "blocked"], True, "asks you", True), (["review", "blocked", "failed"], True, "failed", True),
                (["review", "stopped"], True, "to merge", False), (["review", "told"], True, "to merge", True),
                (["failed", "merged"], None, "done", False), (["merged", "stopped"], None, "stopped", False), (["merged", "merged", "review"], True, "to merge", True),
                (["told", "queued"], False, "queued", False), (["told", "merged"], None, "done", False), (["told"], True, "answered", True)):
            with self.subTest(jobs):
                app.seen, app.archive = {}, waits is None
                self.work(*jobs)
                self.assertEqual(app.list[:-1], ["a"])
                self.assertEqual((app.sel, app.state(app.job()), app.unread(app.job())), (("a", "1"), state, new))
                self.assertEqual(app.waiting(), bool(waits))
                self.assertEqual(app.title(app.job()), "Task 1")

    def test_an_answer_stays_until_you_put_it_away(self):
        app = self.app
        app.since = 0
        self.work("told")
        app.saw(app.job())
        app.arrange()
        self.assertEqual((app.waiting(), app.unread(app.job())), (1, False))
        app.press("e")  # nothing to ask orc for
        self.assertEqual(app.list, [])

    def test_a_job_that_works_cannot_be_put_away(self):
        self.app.since = 0
        self.work("running")
        self.app.press("e")
        self.assertIn("Stop job 1?", self.app.ask[0])
        self.assertNotIn("a/1", self.app.seen)  # or its answer would never show

    def test_old_jobs_are_not_mail(self):
        self.app.since = 5
        self.work("told")
        self.assertEqual(self.app.list, [])

    def test_a_reply_goes_to_the_last_that_has_something(self):
        app = self.app
        app.since, app.read = 0, self.mock()
        chain = lambda: app.threads[0]
        for jobs, to in ((["review"], "1"), (["review", "told"], "2"), (["review", "stopped"], "1"), (["review", "running"], "2"), (["review", "blocked"], "2"), (["stopped"], "1")):
            self.work(*jobs)
            self.assertEqual(app.latest(chain())["id"], to, jobs)

    def test_only_a_job_is_continued(self):
        app = self.app
        app.jobs = {"a": [dict(id=i, status="review", policy=policy, parent=to) for i, to, policy in (
            ("1", "", "submitted"), ("2", "9", "submitted"), ("3", "", "chat"), ("4", "3", "submitted"), ("5", "4", "submitted"), ("6", "1", "submitted"))]}
        app.arrange()
        self.assertEqual({row[1]: [j["id"] for j in chain] for row, chain in app.chains.items()}, {"1": ["1", "6"], "2": ["2"], "3": ["3"], "4": ["4", "5"]})


class Flow(unittest.TestCase):
    """Use real Orc, SQLite, Git and a disposable worker. Only terminal drawing is simulated."""
    def test_delegate_review_and_merge(self):
        from unittest.mock import patch, Mock
        with tempfile.TemporaryDirectory(prefix="orcspace flow ") as tmp:
            root = Path(tmp)
            repo, state = root/"project", root/"state"
            repo.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith(("ORC_", "GIT_"))}
            env.update(ORC_HOME=str(state), ORCSPACE_HOME=str(root/"ui"),
                       GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            def run(*cmd):
                return subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True, timeout=45, check=True).stdout
            run("git", "init", "-qb", "main")
            run("git", "config", "user.name", "Tester")
            run("git", "config", "user.email", "test@example.invalid")
            run("git", "commit", "-qm", "base", "--allow-empty")
            binary = os.environ.get("ORC_TEST_BIN", ORC)
            run(binary, "init", "--local", "sample")
            run(binary, "worker", "--join", "--name", "laptop", "--agent", "dummy")
            with patch.dict(os.environ, env, clear=True), patch.multiple(orcspace, ORC=binary, STATE=state, MAIL=root/"ui"), \
                    patch.object(orcspace.curses, "beep"), patch.object(orcspace.curses, "curs_set"):
                app = orcspace.App()
                for fd in (app.wake_r, app.wake_w):
                    self.addCleanup(os.close, fd)
                app.scr = Mock()
                app.dim = app.accent = app.green = app.red = app.yellow = 0
                app.scr.getmaxyx.return_value = (24, 130)
                app.background = lambda work, done: done(work(), None)
                app.refresh()
                for key in ("N", *"Check parser", "\r"):
                    app.press(key)
                self.assertEqual(app.job()["status"], "queued")
                for key in ("T", *"Parser tests", "\r"):
                    app.press(key)
                agent = """import json, os, subprocess
from pathlib import Path
orc = os.environ["ORC_BIN"]
active = json.loads(subprocess.check_output([orc, "--json", "status"]))
assert [j["title"] for j in active] == ["Parser tests"], active
Path("example.md").write_text("checked")
subprocess.check_call([orc, "memo", "Checked parser"])
"""
                run(binary, "worker", "--once", "--name", "laptop", "--agent", "dummy", "--", sys.executable, "-c", agent)
                app.refresh()
                self.assertEqual(app.job()["status"], "review", app.job())
                self.assertFalse((repo/"example.md").exists())
                app.read()
                for columns in (42, 80, 105, 130, 200):
                    app.scr.getmaxyx.return_value = (24, columns)
                    screen = [[" "] * columns for i in range(24)]
                    def draw(y, x, s, attr):
                        self.assertLessEqual(x + orcspace.width(s), columns)
                        screen[y][x:x+len(s)] = s
                    app.scr.addstr.side_effect = draw
                    app.draw()
                    text = "\n".join("".join(row).rstrip() for row in screen)
                    self.assertIn("Parser tests", text)
                    self.assertIn("Checked parser", text)
                    if columns >= 105:
                        self.assertIn("Sessions", text)
                    if os.environ.get("SHOW_TEST_SCREEN") and columns == 130:
                        print(text)
                app.press("m")
                self.assertFalse((repo/"example.md").exists())
                app.press("y")
                self.assertEqual((repo/"example.md").read_text(), "checked")
                self.assertEqual(run("git", "status", "--porcelain"), "")
                self.assertEqual(json.loads(run(binary, "usage", "--json"))[0]["runs"], "1")


class Screen(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="orcspace-")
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
        (self.bin/"orcspace").symlink_to(HERE/"orcspace")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("ORC_", "TMUX", "GIT_"))}
        self.env.update(PATH=f"{self.bin}:{self.env['PATH']}", ORC_HOME=str(self.tmp/"state"), ORCSPACE_HOME=str(self.tmp/"mail"),
                        VISUAL="ed-test", TERM="xterm-256color", GIT_CONFIG_GLOBAL="/dev/null", GIT_PAGER="less")
        (self.tmp/"mail").mkdir(0o700)
        (self.tmp/"mail/seen.json").touch(0o600)
        (self.tmp/"mail/seen.json").write_text('{"since": 0}')  # what these tests did before they start orcspace is mail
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

    def open(self, size=(100, 30)):
        self.opened += 1  # a new tmux each time, the old one may still be closing
        self.tmux("new-session", "-d", "-s", "m", "-x", size[0], "-y", size[1],
                  f"{self.bin}/orcspace 2>{self.tmp}/err; echo LEFT $?; sleep 60")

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
        s = self.see("demo", "Fix the parser", "Look around", "Still waiting", "● online", gone=("Done", "1 working"))
        self.assertIn("to merge", s)
        self.assertLess(s.index("Fix the parser"), s.index("Still waiting"))
        self.assertRegex(s, r"(?s)\n demo\n.*Still waiting.*\n other\n.*Look around")
        self.keys("Enter")
        s = self.see("All fixed", "Fix the parser", "with care", "1 file changed")
        self.assertEqual(s.count("All fixed"), 1)
        self.keys("q")
        self.see("demo")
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
        self.see("● online", gone=("No route to host", "● offline"))

    def test_legacy_draft_survives_offline_start(self):
        self.job("Cached job", "echo x > made")
        self.open()
        self.see("Cached job", "online")
        self.keys("q")
        self.see("LEFT 0")
        self.tmux("kill-server")
        legacy = self.tmp/"mail"
        cache = json.loads((legacy/"cache.json").read_text())
        cache["picks"]["kind"] = "job"
        (legacy/"cache.json").write_text(json.dumps(cache))
        (legacy/"drafts.json").write_text(json.dumps({"new": {"text": "Older job draft"}}))
        before = {f.name: f.read_bytes() for f in legacy.iterdir()}
        self.env.pop("ORCSPACE_HOME")
        self.env.update(HOME=str(self.tmp), ORCMAIL_HOME=str(legacy))
        (self.tmp/"down").touch()
        self.open()
        self.see("Cached job", "offline")
        self.keys("n")
        self.see("New   chat", gone=("Older job draft",))
        self.keys("Escape", "N")
        self.see("Older job draft")
        self.keys("Escape", "q")
        self.see("LEFT 0")
        self.assertEqual(before, {f.name: f.read_bytes() for f in legacy.iterdir()})

    def test_same_number_in_two_projects(self):
        self.job("One here", "echo alpha > made")
        home = self.env["ORC_HOME"]
        self.env["ORC_HOME"] = str(self.tmp/"second")
        other = self.project("other")
        self.job("One there", "echo beta > made", other)
        self.env["ORC_HOME"] = home
        shutil.copy(self.tmp/"second/checkouts/other.json", self.tmp/"state/checkouts")
        self.tool("orc", f'if [[ $PWD = "{other}" ]]; then export ORC_HOME="{self.tmp}/second"; fi\nexec "{ORC}" "$@"')
        self.env["GIT_PAGER"] = "cat"
        self.open((80, 24))
        self.see("1  One here", "1  One there")
        self.keys("g")
        for size in (80, 90, 104, 105, 120, 160):
            self.tmux("resize-window", "-t", "m", "-x", size, "-y", 24)
            self.see("orc/orc-1-", "default model")
        self.keys("j", "T")
        self.write("Other project only")
        self.keys("Enter")
        self.see("Other project only", "One here")
        self.keys("d")
        self.see("+beta", "Press Enter", gone=("+alpha",))
        self.keys("Enter", "k", "d")
        self.see("+alpha", "Press Enter", gone=("+beta",))
        self.assertNotIn("title", self.rows("show", 1)[0])

    def test_small_and_odd_windows(self):
        self.job("雪"*80, "echo x > made")
        self.open((40, 8))
        self.see("雪")
        for w, h in ((20, 5), (9, 3), (100, 30)):
            self.tmux("resize-window", "-t", "m", "-x", w, "-y", h)
            time.sleep(.4)
            self.keys("Enter", "q", "j", "k")
        self.see("demo", "雪")

    def test_long_list_scrolls(self):
        for n in range(1, 31):
            self.sh(ORC, "run", f"Task number {n}.")
        self.open((80, 12))
        self.see("demo", "Task number 30.")
        self.keys("G")
        self.see("Task number 1.", gone=("Task number 30.",))
        self.keys("k", "k")
        self.see("Task number 3.")
        self.keys("g")
        self.see("demo", "Task number 30.")

    def test_empty_and_new(self):
        self.open()
        self.see("Nothing waits for you")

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
        self.see("Merged job 1", "Nothing waits for you", gone=("1 waiting", "Add it"))
        self.assertTrue((self.repo/"made").exists())
        self.keys("Tab")
        self.assertNotIn("●   1", self.see("1  Add it", "done"))  # you know what you did yourself

    def test_a_follow_up_takes_the_first_job_with_it(self):
        self.job("Add it", "echo x > made")
        self.sh(ORC, "reply", 1, "More")
        self.sh(ORC, "worker", "--once", "--agent", "claude,default", "--", "bash", "-c", "echo y > more")
        self.job("Something else", "echo z > other")
        self.open()
        self.see("demo", "2 waiting", "1  Add it", "3  Something else", gone=("More",))
        self.keys("j", "Enter")
        self.see("2 files changed, +2 -0", "+x", "+y")  # all that a merge brings, not only the last part
        self.keys("q")
        self.see("2 waiting")
        self.keys("m")
        self.see("Merge job 1")
        self.keys("y")
        self.see("Merged job 1")
        self.keys("Tab", "Enter")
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
        self.see("Sing two", "demo")
        self.keys("m")
        self.see("Merge job 2")
        self.keys("y")
        self.see("Job 2 conflicts with main in song. Let an agent sort it out?  y / n")
        self.assertEqual(self.sh("git", "status", "--porcelain"), "")
        self.keys("y")
        self.see("An agent sorts it out", "demo", "2  Sing two", "queued", gone=("1 waiting", "Sort out"))
        self.sh(ORC, "worker", "--once", "--agent", "claude,default", "--", "bash", "-c",
                'grep -q "^<<<<<<<" song && sed -i "/^[<=>]\\{7\\}/d" song; "$ORC_BIN" memo "Both sing now"')
        self.see("2  Sing two", "to merge", gone=("queued", "Sort out"))
        self.keys("g", "Enter")
        self.see("demo  2", "Both sing now", "You", "Sort out the conflicts between job 2 and main, in song.", gone=("This continues",))
        self.see("+two", gone=("+one",))
        self.keys("q")
        self.see("1 waiting")
        self.keys("m")
        self.see("Merge job 2")
        self.keys("y")
        self.see("Merged job 2", gone=("1 waiting",))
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
        self.see("Closed job 1", gone=("1 waiting",))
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
        self.see("An agent goes on with job 1", "demo", "1  Add it", "queued", gone=("Now add a test", "1 waiting"))  # back in the list, where you were
        job = self.rows("show", 2)[0]
        self.assertEqual(job["base"], self.sh("git", "rev-parse", self.rows("show", 1)[0]["branch"]).strip())
        for part in ("Now add a test", "Add it", "Added made"):
            self.assertIn(part, job["prompt"])
        self.assertTrue(job["prompt"].startswith("Now add a test"))
        self.keys("Enter")
        s = self.see("You", "Now add a test", "Added made", "q back", gone=("This continues",))
        self.assertLess(s.index("Now add a test"), s.index("Added made"))  # the newest first
        self.keys("r")
        self.see("Reply to 1   Add it", "save note", "agent will not receive it")
        self.keys("Escape")
        self.see("Added made", "q back", gone=("Reply to 1", "tab archive"))

    def test_an_answer_waits_for_you(self):
        self.open()
        self.see("Nothing waits for you", "● online")
        self.job("Pick a color", '"$ORC_BIN" memo "I changed nothing. Red or blue?"')
        self.job("Count", '"$ORC_BIN" memo "There are 42."')
        self.see("2 waiting", "demo", "Pick a color", "Count", "answered")
        self.keys("g", "Enter")
        self.see("There are 42.", "e archive")
        self.keys("q")
        self.see("2 waiting", "answered", gone=("There are",))
        self.keys("e")
        self.see("1 waiting", "Pick a color", gone=("Count",))
        self.keys("r")
        self.write("Blue")
        self.keys("Enter")
        self.see("An agent goes on with job 1", "demo", "1  Pick a color", gone=("1 waiting", "Blue"))
        self.sh(ORC, "worker", "--once", "--agent", "claude,default", "--", "bash", "-c", 'echo blue > color')
        self.see("1 waiting", "1  Pick a color", "to merge")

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
        self.keys("e")
        self.see("Stop job 1?")
        self.keys("y")
        self.see("1  Add it", "to merge", gone=("queued",))
        self.keys("e")
        self.see("Close job 1 without merging?")
        self.keys("y")
        self.see("Closed job 1", gone=("1 waiting",))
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

    def test_note_stays_a_note_if_the_job_finishes_while_typing(self):
        self.sh(ORC, "run", "A quick job")
        self.open((80, 24))
        self.see("A quick job", "queued")
        self.keys("r")
        self.see("save note")
        self.write("Personal reminder")
        self.sh(ORC, "worker", "--once", "--", "true")
        self.keys("Enter")
        self.see("Saved as a note")
        self.assertEqual(len(self.rows("log")), 1)
        self.assertEqual(self.rows("show", 1)[0]["thread"][-1]["body"], "Personal reminder")

    def test_new_job(self):
        self.project("other")
        self.job("First", "true")
        self.open()
        self.see("First")
        self.keys("N")
        self.see("New   job   claude on", "usual model", "First", "enter start")  # the list stays
        self.write("Write docs")
        self.keys("C-j", "C-j")
        self.write("for everything")
        self.keys("Enter")
        self.see("Started job 2", "demo", "Write docs", "First", gone=("New   job",))
        job = self.rows("show", 2)[0]
        self.assertEqual((job["project"], job["prompt"], job["agent"]), ("demo", "Write docs\n\nfor everything", "claude"))

    def test_the_choices_are_on_the_screen(self):
        self.sh(ORC, "run", "--agent", "claude", "--model", "haiku", "First")
        self.sh(ORC, "worker", "--once", "--agent", "claude", "--", "true")
        self.open()
        self.see("First", "● online")
        self.keys("N", "Tab", "Tab")
        self.see("New   job", "usual model   haiku", "enter start")
        self.keys("Down")
        self.see_row("New   job", "claude", "haiku")
        self.keys("Tab")
        self.see("What should the agent do?", gone=("usual model",))
        self.write("Second")
        self.keys("Enter")
        self.see("Started job 2")
        self.assertEqual(self.rows("show", 2)[0]["model"], "haiku")

    def test_what_you_do_not_send_waits_for_you(self):
        self.job("First", "true")
        self.open()
        self.see("First")
        self.keys("N")
        self.write("Half a tho")
        self.keys("Escape")
        self.see("First", "enter read", gone=("Half",))
        self.keys("q")
        self.see("LEFT 0")
        self.open()
        self.see("First")
        self.keys("N")
        self.see("Half a tho")
        self.write("ught")
        self.keys("Enter")
        self.see("Started job 2", "Half a thought")
        self.keys("N")
        self.see("New   job", gone=("Half a thought▏",))
        self.assertEqual(self.rows("show", 2)[0]["prompt"], "Half a thought")

    def test_pasted_lines_are_text(self):
        self.job("First", "true")
        self.open()
        self.see("First")
        self.keys("N")
        self.see("New   job")
        self.tmux("set-buffer", "one\ntwo m e y\n")
        self.tmux("paste-buffer", "-p", "-r", "-t", "m")
        self.see("one", "two m e y", "New   job")
        self.keys("Enter")
        self.see("Started job 2")
        self.assertEqual(self.rows("show", 2)[0]["prompt"], "one\ntwo m e y")

    def test_your_editor_for_long_text(self):
        self.job("First", "true")
        self.open()
        self.see("First")
        self.keys("N")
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
        s = self.see("demo", "Look around", "Report", "1. step", "1 file changed")
        self.assertRegex(s, r"demo .*│")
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
        self.see("Count", "demo", "step one", "live")
        self.see("demo", "All counted", gone=("step one",), seconds=15)  # its report takes the place

    def test_the_live_view_scrolls_and_goes_on(self):
        go = self.tmp/"go"
        self.sh(ORC, "run", "Count")
        p = subprocess.Popen([ORC, "worker", "--once", "--", "bash", "-c",
                              f"seq -f 'line %g.' 200; until [[ -e '{go}' ]]; do sleep .05; done; seq -f 'line %g.' 201 300; echo '> the end'"],
                             env=self.env, cwd=self.repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        self.open()
        self.see("Count", "● online")
        self.keys("Enter")
        self.see("line 200.", "live", gone=("G live",))
        self.keys("k")
        self.see("line 199.", "earlier", "G live", gone=("line 200.",))
        self.keys("g")
        self.see("line 1.", gone=("line 199.",))
        go.touch()
        p.wait(20)
        self.see("The agent wrote no report", "Count", gone=("line 1.",))  # it ended, so its report is next
        self.keys("q")
        self.see("Sessions", "Count", "answered")

    def test_what_comes_in_does_not_move_what_you_read(self):
        self.sh(ORC, "run", "Count")
        p = subprocess.Popen([ORC, "worker", "--once", "--", "bash", "-c", "seq -f 'line %g.' 200; sleep 3; seq -f 'line %g.' 201 300; echo '> the end'; sleep 30"],
                             env=self.env, cwd=self.repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.terminate(), p.wait(20)))
        self.open()
        self.see("Count", "● online")
        self.keys("Enter")
        self.see("line 200.", "live")
        self.keys("g")
        self.see("line 1.", "earlier")
        time.sleep(5)
        self.see("line 1.", "earlier", gone=("line 201.",))
        self.keys("G")
        self.see("line 300.", "the end", "live")
        self.tmux("resize-window", "-t", "m", "-x", "60", "-y", "20")
        self.see("line 300.", "the end")

    def test_a_smaller_window_goes_back_to_the_list(self):
        self.sh(ORC, "run", "Count")
        p = subprocess.Popen([ORC, "worker", "--once", "--", "bash", "-c", "echo step one; sleep 30"],
                             env=self.env, cwd=self.repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.terminate(), p.wait(20)))
        self.open((160, 30))
        self.see("Count", "step one", "live")
        self.tmux("resize-window", "-t", "m", "-x", "90", "-y", "20")
        self.see("Archive", "1  Count", "enter read", gone=("step one",))

    def test_a_failed_job_shows_the_end_of_its_output(self):
        self.job("Break", "seq -f 'step %g.' 100; echo 'No such module' >&2; exit 4")
        self.open()
        self.see("Break", "failed")
        self.keys("Enter")
        self.see("What happened", "exit 4", "The end of its output", "step ")
        self.keys("G")
        self.see("step 100.", "No such module")

    def test_the_foot_shows_what_matters_here(self):
        self.job("Add it", "echo x > made")
        self.open((80, 24))
        self.see("enter read", "n new", "tab archive", "? keys", "q quit", "● online", gone=("m merge",))
        self.keys("Enter")
        self.see("Report", "enter talk to it", "r reply", "m merge", "e close", "q back", gone=("e stop",))
        self.keys("?")
        self.see("talk to its agent", "the archive, and back", gone=("Report",))
        self.keys("q")
        self.see("Report", gone=("the archive, and back",))

    def chats(self, code):
        p = subprocess.Popen([ORC, "worker", "--name", "laptop", "--chats", "--agent", "claude", "--", "bash", "-c", code],
                             env=self.env, cwd=self.repo, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.terminate(), p.wait(20)))

    def chat(self):
        """Start a conversation with one key."""
        self.keys("n")
        self.see("New   chat", "Your first message")

    def test_live_diff_beside_native_chat(self):
        self.chats('echo READY; echo change > added; git add added; read -r')
        self.open((160, 32))
        self.see("online")
        self.chat()
        self.write("show the change")
        self.keys("Enter")
        self.see("READY", seconds=20)
        self.keys("C-q")
        self.see("show the change", "open", "d diff")
        self.keys("d")
        self.see("+change", "READY")
        self.keys("C-q")
        self.see("show the change", "open")

    def test_a_chat_stays_open_behind_the_list(self):
        self.chats('echo "CHATTING $ORC_PROMPT"; read -r')
        self.open()
        self.see("Nothing waits for you", "● online")
        self.chat()
        self.see("New   chat   claude on laptop", "enter open")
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
        self.see("demo", "why?", "open", gone=("ctrl-q back",))
        (self.tmp/"down").touch()  # it is still open, so nothing has to connect
        self.keys("Enter")
        self.see("CHATTING why?", "ctrl-q back", seconds=1)
        (self.tmp/"down").unlink()
        self.keys("C-b", "d")  # tmux's own way out
        self.see_row("1  why?", "open")
        self.keys("Enter")
        self.see("CHATTING why?")
        self.keys("Enter")  # its agent ends, and the chat stays
        self.see("why?", "idle", gone=("CHATTING",))
        self.keys("Enter")
        self.see("CHATTING", gone=("CHATTING why?",))
        self.keys("C-q")
        self.see("why?", "open")
        self.assertFalse((self.repo/"pwned").exists())
        self.keys("q")
        self.see("LEFT 0")

    def test_chats_have_a_name_and_a_last_screen(self):
        self.chats('printf "> "; read -r a; echo "answer to $a"; printf "> "; read -r')
        self.open((160, 30))
        self.see("● online")
        self.chat()
        self.keys("Enter")
        self.see("ctrl-q back", ">", seconds=20)
        self.write("What is this?")
        self.keys("Enter")
        self.see("answer to")
        time.sleep(.5)
        self.keys("C-q")
        self.see("1  What is this?")
        self.keys("q")
        self.see("LEFT 0")
        self.open((160, 30))
        self.see("1  What is this?", "open", "answer to What is this?")

    def test_archive_a_chat_and_go_on_with_it(self):
        self.chats('echo READY; read -r')
        self.open()
        self.see("● online")
        for n in 1, 2:
            self.chat() if n == 1 else self.keys("n")
            self.write(f"talk {n}")
            self.keys("Enter")
            self.see("READY", "ctrl-q back", seconds=20)
            self.keys("Enter")
            self.see_row(f"talk {n}", "idle")
        self.keys("e")
        self.see("Archived chat 2", "talk 1", gone=("talk 2",))
        self.keys("Tab")
        self.see("talk 2", "closed", "tab sessions", gone=("talk 1",))
        self.keys("Enter")
        self.see("READY", "ctrl-q back", seconds=20)
        self.keys("C-q")
        self.see("talk 1", "talk 2", "open", "tab archive", gone=("closed",))  # back with the others
        self.keys("e")
        self.see("Archive chat 2? Its agent stops")
        self.keys("y")
        self.see("Archived chat 2", gone=("talk 2",))
        time.sleep(6)
        self.see("talk 1", gone=("talk 2",))
        self.assertEqual({j["id"]: j["status"] for j in self.rows("log")}["2"], "completed")

    def test_a_reply_brings_a_job_back(self):
        self.job("Add it", "echo x > made")
        self.sh(ORC, "merge", 1)
        self.open()
        self.see("Nothing waits for you", "● online")
        self.keys("Tab")
        self.see("1  Add it", "done")
        self.keys("r")
        self.write("More")
        self.keys("Enter")
        self.see("demo", "1  Add it", "queued", "An agent goes on with job 1")

    def test_an_open_chat_is_stopped_and_merged(self):
        self.chats('echo x > made; echo READY; sleep 60')
        self.open()
        self.see("● online")
        self.chat()
        self.keys("Enter")
        self.see("READY", "ctrl-q back", seconds=20)
        self.keys("C-q", "m")
        self.see("Merge chat 1 into main? Its agent stops first.")
        self.keys("y")
        self.see("Merged chat 1", "idle", seconds=30)
        self.assertTrue((self.repo/"made").exists())

    def test_talk_to_the_agent_of_a_finished_job(self):
        self.job("Add it", "echo x > made")
        self.chats('echo "TALKING $ORC_RESUME"; read -r')
        self.open()
        self.see("Add it", "● online")
        self.keys("Enter", "Enter")
        self.see("Talk to the agent of job 1?")
        self.keys("n")
        self.see("q back", gone=("Talk to",))

    def test_a_merged_chat_stays_open(self):
        self.chats('echo READY; read -r; echo x > made; [ -e ../again ] || { touch ../again; exit; }; read -r')
        self.open()
        self.see("● online")
        self.chat()
        self.keys("Enter")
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
        self.chat()
        self.keys("Enter")
        self.see("READY", "ctrl-q back", gone=("1 waiting",), seconds=20)
        self.job("Add it", "echo x > made")
        self.see("READY", "1 waiting", seconds=20)

    def test_leaves_nothing_behind(self):
        self.chats('echo READY; read -r')
        temporary = self.tmp/"t"
        temporary.mkdir()
        self.env["TMPDIR"] = str(temporary)
        running = lambda: subprocess.run(["pgrep", "-fc", f"{self.tmp}/bin/(orcspace --inside|orc attach)"], capture_output=True, text=True).stdout.strip()
        for quit in (lambda: (self.keys("C-q"), self.see("Sessions"), self.keys("q"), self.see("LEFT 0")), lambda: self.tmux("kill-server")):
            self.open()
            self.see("● online")
            self.chat() if quit.__code__.co_names[0] == "keys" else None
            self.keys("Enter")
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
        self.chat()
        self.keys("Enter")
        self.see("Waiting for the agent to start")
        self.keys("C-q")
        self.see_row("Chat", "waiting")

    def test_close_failed_jobs(self):
        for n in (1, 2, 3):
            self.job(f"Break {n}", "echo x > made; exit 1")
        self.open()
        self.see("demo", "Break 3", "failed", "● online")
        for n in (3, 2, 1):  # the cursor goes to the next one by itself
            self.keys("e")
            self.see(f"Close job {n} without merging?")
            self.keys("y")
            self.see(f"Closed job {n}")
        self.see("Nothing waits for you", gone=("1 waiting",))
        self.keys("Tab")
        self.see("Break 1", "Break 2", "Break 3", "stopped")

    def test_what_changed_while_open_shows_up(self):
        self.open()
        self.see("Nothing waits for you")
        self.job("Fresh", "echo x > made")
        self.see("Fresh", "demo")

    # Speed and privacy

    def test_fast_and_private(self):
        self.job("Add it", "echo x > made")
        self.open()
        self.see("Add it", "demo")
        self.keys("q")
        self.see("LEFT 0")
        self.tmux("kill-server")
        self.tool("orc", "sleep 5")
        start = time.time()
        self.open()
        self.see("Add it")
        self.assertLess(time.time() - start, .8)
        start = time.time()
        self.keys("N")
        self.see("New   job   claude on")
        self.assertLess(time.time() - start, .5)
        mail = self.tmp/"mail"
        for path in (mail, *mail.rglob("*")):
            self.assertEqual(path.stat().st_mode & 0o77, 0, path)


if __name__ == "__main__":
    unittest.main()
