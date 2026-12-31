"""Drives the real orcspace in a real terminal (tmux), with a real orc in a throwaway home.

    python3 test_orcspace.py [-k NAME]
"""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import re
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

    def test_a_new_chat_goes_where_you_say(self):
        self.workers()
        self.app.attach = self.mock()
        right = orcspace.curses.KEY_RIGHT
        self.assertEqual(self.sent("n", *"do it", "\r"), ["/a", "chat", "--project", "a", "--request-id", "--agent", "claude",
                                                          "--machine", "oracle", "--", "do it"])
        self.assertEqual(self.sent("n", *"more", "\t", right, "\r")[5:], ["--agent", "codex", "--machine", "oracle", "--", "more"])
        self.assertEqual(self.sent("n", *"x", "\r")[6:9], ["codex", "--machine", "oracle"])  # the last choice stays
        self.assertEqual(self.sent("n", *"x", orcspace.curses.KEY_BTAB, right, "\r")[:4], ["/b", "chat", "--project", "b"])
        self.assertEqual([j["id"] for j in self.app.jobs["b"]], ["1", "3"])  # it shows at once
        self.assertEqual(self.app.sel, ("b", "3"))

    def test_the_line_above_your_text_is_where_you_choose(self):
        self.workers()
        self.app.accent = self.app.yellow = self.app.red = self.app.dim = 0
        right, left, back = orcspace.curses.KEY_RIGHT, orcspace.curses.KEY_LEFT, orcspace.curses.KEY_BTAB
        line = lambda room=200: [text for text, _ in self.app.goes(room)]
        self.type("n", "x")
        box = self.app.box
        self.assertEqual(line(), ["New chat", "claude", "oracle", "own worktree", "a", "tab change"])
        self.type("\t")
        self.assertEqual((box.field, line()), ("agent", ["New chat", "claude", "codex", "oracle", "own worktree", "a"]))
        self.type("\t")
        self.assertEqual((box.field, line()[2:4]), ("machine", ["oracle", "desk (offline)"]))
        self.type("\t", right)
        self.assertEqual((box.field, box.folder), ("folder", True))
        self.type("\t", left)
        self.assertEqual((box.field, box.project), ("project", "b"))
        self.app.load_workers.assert_called_with("b")  # what is known about its machines can be old
        self.type("\t")
        self.assertEqual(box.field, "")
        self.type(back)
        self.assertEqual(box.field, "project")
        self.type("\x1b")  # back to your text, which is still there
        self.assertEqual((self.app.box, box.field), (box, ""))
        self.type("\t", "\t", "y")  # so does typing
        self.assertEqual((box.field, box.text), ("", "xy"))
        self.type(back)
        self.assertEqual(line(1), ["New chat", "b"])  # in a small window, what you are choosing is the last to go

    def test_another_folder_or_agent_does_not_change_the_rest(self):
        self.workers()
        right, left = orcspace.curses.KEY_RIGHT, orcspace.curses.KEY_LEFT
        self.app.workers["a"][0].update(state="free", liveness="online")  # desk has claude, laptop has codex
        self.type("n", "\t", right)
        self.assertEqual(self.app.chosen()[:2], ("codex", "oracle"))
        self.type("\t", "\t", right)
        self.assertEqual(self.app.chosen()[:2], ("codex", "laptop"))  # not claude, which is first in the list
        self.type(left)
        self.assertEqual(self.app.chosen()[:2], ("codex", "oracle"))

    def test_busy_server_never_offers_a_project_folder(self):
        self.workers()
        server = self.app.workers["a"][-1]
        server.update(state="available", liveness="online", project_folder="0")
        self.type("n")
        self.app.box.folder = True
        self.assertNotIn("oracle", [name for _, name, _ in self.app.where("a")])
        self.app.box.folder = False
        self.app.workers["a"] = [server]
        self.assertEqual(self.app.chosen()[1], "oracle")
        self.assertEqual(next(values for key, values, _ in self.app.fields() if key == "folder"), ["own worktree"])

    def test_a_chat_can_be_in_the_project_folder(self):
        self.workers()
        self.app.workers["a"][0].update(state="free", liveness="online")
        self.app.attach = self.mock()
        sent = self.sent("n", *"x", "\t", "\t", "\t", orcspace.curses.KEY_RIGHT, "\r")
        self.assertEqual(sent[-3:], ["--no-worktree", "--", "x"])
        self.assertNotIn("oracle", sent)  # the server has no such folder
        job = self.app.job()
        job.update(status="idle", run="1", branch="", agent="codex", worker="laptop")
        self.assertIn("project folder", self.app.session_info(job, 200))
        self.assertIn("d diff", self.app.hints())
        self.assertNotIn("m merge", self.app.hints())
        self.app.merge(job)
        self.assertIsNone(self.app.ask)
        self.app.stop = self.mock()
        self.assertIn("--no-worktree", self.sent("s", "\r"))  # and stays there with another agent
        self.assertNotIn("--no-worktree", self.sent("n", *"x", "\r"))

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
        self.assertIsNone(self.sent("n", "\t", "\t", orcspace.curses.KEY_LEFT, "\r"))
        self.assertIn("desk is offline", self.app.message)
        self.assertTrue(self.app.box)
        self.type("\x1b")
        self.app.workers = {"a": []}
        self.assertIsNone(self.sent("n", "\r"))
        self.assertIn("orc init", self.app.message)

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

    def test_what_you_wrote_for_a_job_is_not_lost(self):
        self.workers()
        self.app.drafts = {"new/job/a": {"text": "task", "request": "old"}}
        self.type("n")
        self.assertEqual(self.app.box.text, "task")
        self.type("\x1b", "j", "n")
        self.assertEqual(self.app.box.text, "")

    def test_new_drafts_stay_with_the_project(self):
        self.workers()
        self.type("n", "alpha", "\x1b", "j", "n")
        self.assertEqual(self.app.box.text, "")
        self.type("beta", "\x1b", "k", "n")
        self.assertEqual(self.app.box.text, "alpha")

    def test_switching_project_before_typing_saves_in_the_destination(self):
        self.workers()
        self.type("n", orcspace.curses.KEY_BTAB, orcspace.curses.KEY_RIGHT, "beta", "\x1b", "n")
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
        for keys in (("n", *"do it", "\r"), ("\r",), ("\t", orcspace.curses.KEY_DOWN, "\r", "\r")):
            self.sent(*keys, error="offline")
            self.assertIn("offline", self.app.message)
            self.assertEqual(self.app.box.text, "do it")  # one key tries again
            requests.append(self.app.drafts[self.app.box.key]["request"])
        self.assertEqual(requests[0], requests[1])
        self.assertNotEqual(requests[1], requests[2])  # orc refuses the same request for another agent

    def test_an_old_answer_does_not_undo_what_you_did(self):
        app = self.app
        app.loading, before = {"a"}, orcspace.time.time() - 1
        app.add("a", "2", prompt="new")
        app.loaded("a", [dict(id="1", status="running")], None, before)
        self.assertEqual([j["id"] for j in app.jobs["a"]], ["1", "2"])

    def test_jobs_and_chats_are_one_list(self):
        app = self.app
        app.jobs = {"a": [dict(id=str(n), run=str(n), policy=policy, status=status, created=n, turn=turn, turned=turn and "5") for n, (policy, status, turn) in enumerate((
            ("submitted", "review", ""), ("chat", "idle", ""), ("chat", "completed", "yours"), ("chat", "running", ""), ("submitted", "completed", ""),
            ("submitted", "running", ""), ("chat", "running", "working"), ("chat", "idle", "yours")), 1)],
                    "b": [dict(id="7", policy="chat", status="stopped", created=9), dict(id="8", policy="submitted", status="completed", created=-1)]}
        names = lambda: [item if isinstance(item, str) else item["id"] for item in app.list]
        app.arrange()
        self.assertEqual(names(), ["a", "8", "1", "7", "6", "4", "2", "b", "7"])  # what waits for you, then the newest first
        self.assertEqual([app.state(j) for j in app.list if isinstance(j, dict)], ["your turn", "to merge", "working", "working", "open", "stopped", "stopped"])
        self.assertEqual(app.waiting(), 2)
        for c in "jjjjjj":
            app.press(c)
        app.attach = self.mock()
        app.press("\r")
        self.assertEqual(app.attach.call_args.args[0]["id"], "7")
        app.press("\t")
        self.assertEqual(names(), ["a", "5", "3", "b", "8"])
        app.press("j")
        app.press("\t")
        self.assertEqual(app.sel, ("b", "7"))  # each list keeps its place
        app.press("\t")
        self.assertEqual(app.sel, ("a", "3"))

    def test_it_is_your_turn_until_you_have_seen_it(self):
        app = self.app
        chat = dict(id="1", run="1", policy="chat", status="running", run_status="running", turn="yours", turned="100")
        def now(**more):
            app.jobs = {"a": [dict(chat, **more)], "b": []}
            app.arrange()
            return app.state(app.job()), app.waiting()
        self.assertEqual(now(), ("your turn", 1))
        app.saw(app.job())
        self.assertEqual(now(), ("your turn", 0))  # it still is, but that is no news
        self.assertEqual(now(turn="working"), ("working", 0))
        self.assertEqual(now(turned="200"), ("your turn", 1))
        self.assertEqual(now(turned="200", status="idle", run_status="idle"), ("your turn", 1))  # its agent left after an hour
        app.saw(app.job())
        self.assertEqual(now(turned="200", status="idle", run_status="idle"), ("stopped", 0))
        self.assertEqual(now(turn=""), ("open", 0))  # an agent that does not say

    def test_what_ends_as_you_leave_is_not_news(self):
        app = self.app
        new = lambda n: [dict(id="1", run="1", policy="chat", status="running", turn="yours", turned=str(n))]
        app.gone["a", "1"] = time.time() - 1
        app.loaded("a", new(1), None, time.time())
        self.assertEqual(app.waiting(), 0)
        app.gone["a", "1"] = time.time() - 60
        from unittest.mock import patch
        with patch.object(orcspace.curses, "beep") as beep:
            app.loaded("a", new(2), None, time.time())
        self.assertEqual(app.waiting(), 1)
        beep.assert_called_once()

    def test_only_the_shown_keys_do_something(self):
        app = self.app
        app.diff = self.mock()
        self.type("d")
        app.diff.assert_called_once_with(app.job())
        app.background = self.mock()
        self.type("o", "f", "/", "w", "t", "N", "T", "p", "r")
        app.background.assert_not_called()
        self.assertEqual((app.message, app.ask, app.box), ("", None, None))
        self.workers()
        self.type("n", *"dofwtNTpsr")
        self.assertEqual(app.box.text, "dofwtNTpsr")
        app.diff.assert_called_once()

    def test_switching_stops_the_agent_and_picks_another(self):
        self.workers()
        app = self.app
        app.attach, app.stop = self.mock(), self.mock()
        self.type("s")
        self.assertIsNone(app.box)
        source = app.job()
        source.update(status="running", policy="chat", branch="orc/x", run="1", agent="codex", worker="oracle", auto="1")
        sent = self.sent("s", orcspace.curses.KEY_LEFT, *"Review the API", "\r")
        app.stop.assert_called_once_with(source)
        self.assertEqual(sent[1], "chat")
        self.assertEqual(sent[sent.index("--from")+1], "1")
        self.assertEqual(sent[sent.index("--agent")+1], "claude")
        self.assertNotIn("--auto", sent)  # the agent's own settings decide
        self.assertNotIn("--model", sent)
        self.assertEqual((app.job()["parent"], app.job()["id"]), ("1", "3"))

    def test_stopping_waits_for_the_agent(self):
        from unittest.mock import patch
        states = iter((("running", "running"), ("running", "stopping"), ("idle", "idle")))
        self.app.tell = self.mock()
        with patch.object(orcspace, "rows", side_effect=lambda *a: [dict(zip(("run_status", "status"), next(states)))]), patch.object(orcspace.time, "sleep"):
            self.app.stop(self.app.job())
        self.app.tell.assert_called_once()
        with patch.object(orcspace, "rows", return_value=[dict(run_status="idle", status="idle")]):
            self.app.stop(self.app.job())
        self.app.tell.assert_called_once()  # nothing to stop

    def test_diff_next_to_chat_keeps_focus_on_the_selected_project(self):
        from unittest.mock import patch
        app = self.app
        app.scr.getmaxyx.return_value = (32, 135)
        app.job().update(policy="chat", branch="orc/x", run="1", worker="cloud")
        app.windows[app.sel] = {"id": "@2", "pane": "%9"}
        with patch.object(orcspace, "tmux", return_value=self.mock(returncode=0)) as tmux:
            self.type("d")
            args = tmux.call_args.args
            self.assertIn("split-window", args)
            self.assertIn("%9", args)
            self.assertIn("workspace 1 diff --project a", args[-1])
            app.scr.getmaxyx.return_value = (24, 70)
            app.diffs.clear()
            self.type("d")
            self.assertEqual(tmux.call_args.args[0], "new-window")

    def test_only_the_selected_running_chat_is_watched(self):
        from unittest.mock import patch
        app = self.app
        app.wide = True
        for j in app.threads:
            j.update(policy="chat", run_status="running")
        app.arrange()
        made = self.mock(returncode=0, stdout="@5 %5\n")
        with patch.object(orcspace, "tmux", return_value=made) as tmux:
            app.watch()
            app.watch()
            self.assertEqual([c.args[0] for c in tmux.call_args_list], ["new-window"])
            app.move(1)
            app.watch()
            self.assertEqual([c.args[0] for c in tmux.call_args_list], ["new-window", "kill-window", "new-window"])
            tmux.return_value = self.mock(returncode=0, stdout="1 80 24\n\n\n")
            app.look_peek()
            app.peek["here"] = 0  # nothing moved for long, so let it go until a key comes
            app.look_peek()
            self.assertIsNone(app.peek)
            tmux.reset_mock()
            app.watch()
            tmux.assert_not_called()
            app.pressed = time.time() - 1
            tmux.return_value = made
            app.watch()
            self.assertIsNotNone(app.peek)
            tmux.return_value = self.mock(returncode=1)  # orc cannot reach it, so do not try all the time
            app.look_peek()
            tmux.reset_mock()
            app.watch()
            tmux.assert_not_called()
            app.unwatch()
            app.rest = None, 0, 0
            app.job()["run_status"] = "exited"
            app.watch()
            tmux.assert_not_called()

    def test_an_open_diff_comes_back(self):
        from unittest.mock import patch
        self.app.job().update(branch="orc/x", run="1")
        with patch.object(orcspace, "tmux", return_value=self.mock(returncode=0, stdout="%5\n")) as tmux:
            self.type("d", "d")
            self.assertEqual(tmux.call_args.args, ("select-window", "-t", "%5", ";", "select-pane", "-t", "%5"))
            self.assertFalse(self.app.press("q"))

    def test_a_lesson_is_a_chat_that_you_come_back_to(self):
        from unittest.mock import patch
        app, job = self.app, self.app.job()
        self.type("w")
        self.assertIn("not started", app.message)
        job.update(policy="chat", branch="orc/x", run="1", agent="claude")
        app.windows[app.sel] = {"id": "@2", "pane": "%9"}
        app.scr.getmaxyx.return_value = (32, 160)
        app.background = lambda work, done: done(work(), None)
        with patch.object(orcspace, "rows", return_value=[{"id": "7"}]) as rows, \
                patch.object(orcspace, "tmux", return_value=self.mock(returncode=0, stdout="%5\n")) as tmux:
            self.type("w")
            self.assertIn("--no-worktree", rows.call_args.args)
            self.assertIn(f"chat {job['id']}", rows.call_args.args[-1])
            self.assertIn("split-window", tmux.call_args.args)
            self.assertIn("%9", tmux.call_args.args)
            self.assertIn("attach 7", tmux.call_args.args[-1])
            app.sel = app.key(job)
            self.type("w")  # its pane is still open
            self.assertEqual(tmux.call_args.args, ("select-window", "-t", "%5", ";", "select-pane", "-t", "%5"))
            app.lessons.clear()  # as after a restart
            self.type("w")
            self.assertIn("attach 7", tmux.call_args.args[-1])
            rows.assert_called_once()

    def test_a_blocked_chat_is_a_question_not_an_idle_session(self):
        app = self.app
        app.job().update(policy="chat", status="blocked", memo="Run migrations?")
        app.arrange()
        self.assertEqual(app.waiting(), 1)
        self.assertEqual(app.state(app.job()), "your turn")
        app.answer = self.mock()
        self.type("\r")
        app.answer.assert_called_once_with(app.job())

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
                run(binary, "run", "Check parser")
                run(binary, "title", "1", "Parser tests")
                app.refresh()
                self.assertEqual(app.job()["status"], "queued")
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
                        self.assertIn("Chats", text)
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

    def see_row(self, *texts, seconds=10):
        """All of it in one line."""
        end = time.time() + seconds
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
        self.job("Look around", 'echo x > made; "$ORC_BIN" memo "Nothing odd"', other)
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
        self.job("x", 'printf "echo" >/dev/null; "$ORC_BIN" memo "$(printf \'\\033]0;evil\\007\\033[2Jstill here\')"; echo x > made')
        self.open()
        self.see("to merge")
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
        self.see("New chat", "Older job draft")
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
            self.see("orc/orc-1-", gone=("default model",))
        self.keys("j", "d")
        self.see("+beta", "Press Enter", gone=("+alpha",))
        self.keys("Enter", "k", "d")
        self.see("+alpha", "Press Enter", gone=("+beta",))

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
        self.assertNotIn("●   1", self.see("1  Add it", "closed"))  # you know what you did yourself

    def test_conflicts_go_to_the_same_chat(self):
        (self.repo/"song").write_text("la\n")
        self.sh("git", "add", ".")
        self.sh("git", "commit", "-qm", "Song")
        self.chats('if [[ ! -e ../once ]]; then touch ../once; echo one >> song; echo READY; read -r; else echo "TOLD $ORC_PROMPT"; read -r; sed -i "/^[<=>]\\{7\\}/d" song; fi')
        self.open()
        self.see("● online")
        self.chat()
        self.write("Sing one")
        self.keys("Enter")
        self.see("READY", seconds=20)
        self.keys("Enter")
        self.see_row("Sing one", "stopped")
        (self.repo/"song").write_text("la\ntwo\n")
        self.sh("git", "commit", "-qam", "Two")
        self.keys("m")
        self.see("Merge chat 1")
        self.keys("y")
        self.see("Chat 1 conflicts with main in song. Let its agent sort it out?  y / n")
        self.assertEqual(self.sh("git", "status", "--porcelain"), "")
        self.keys("y")
        self.see("Sort them out", "ctrl-q back", seconds=20)
        self.keys("Enter")
        self.see_row("Sing one", "stopped")
        self.assertEqual(len(self.rows("log")), 1)  # no new job
        self.keys("m")
        self.see("Merge chat 1")
        self.keys("y")
        self.see("Merged chat 1")
        self.assertEqual(sorted((self.repo/"song").read_text().split()), ["la", "one", "two"])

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
        self.see("your turn", "Ask me", "enter answer", seconds=25)
        self.keys("Enter")
        self.see("Answer to 1   Ask me", "Question", "Which color?")  # you see what you answer
        self.write("-- blue; $(touch pwned) please")
        self.keys("Enter")
        self.see("Sent", gone=("Answer to 1",))
        p.wait(20)
        self.assertIn("-- blue; $(touch pwned) please", json.dumps(self.rows("show", 1)[0]["thread"]))

    def test_the_choices_are_on_the_screen(self):
        self.sh(ORC, "run", "--agent", "claude", "--model", "haiku", "First")
        self.sh(ORC, "worker", "--once", "--agent", "claude", "--", "bash", "-c", "echo x > made")
        self.chats('echo "READY $ORC_MODEL $ORC_AUTO"; read -r')
        self.open()
        self.see("First", "● online")
        self.keys("n")
        self.see("New chat   claude   laptop   own worktree   tab change")
        self.keys("Tab", "Tab")
        self.see("New chat   claude   laptop   own worktree   project folder", "What do you want to do?", "←→ folder", gone=("tab change",))
        self.keys("Right", "Escape")
        self.see("New chat   claude   laptop   project folder   tab change", "What do you want to do?")
        self.keys("BTab", "Left")
        self.write("Second")
        self.keys("C-j", "C-j")
        self.write("part")
        self.keys("Enter")
        self.see("READY  0", seconds=20)
        job = self.rows("show", 2)[0]
        self.assertEqual((job["model"], job["auto"], job["prompt"]), ("", "0", "Second\n\npart"))

    def test_what_you_do_not_send_waits_for_you(self):
        self.chats("read -r")
        self.open()
        self.see("● online")
        self.chat()
        self.write("Half a tho")
        self.keys("Escape")
        self.see("Nothing waits", gone=("Half",))
        self.keys("q")
        self.see("LEFT 0")
        self.open()
        self.see("● online")
        self.keys("n")
        self.see("Half a tho")
        self.write("ught")
        self.keys("Enter")
        self.see("1  Half a thought", "ctrl-q back", seconds=20)
        self.keys("C-q")
        self.see("tab archive")
        self.chat()
        self.assertEqual(self.rows("show", 1)[0]["prompt"], "Half a thought")

    def test_pasted_lines_are_text(self):
        self.chats("read -r")
        self.open()
        self.see("● online")
        self.chat()
        self.tmux("set-buffer", "one\ntwo m e y\n")
        self.tmux("paste-buffer", "-p", "-r", "-t", "m")
        self.see("one", "two m e y", "New chat")
        self.keys("Enter")
        self.see("ctrl-q back", seconds=20)
        self.assertEqual(self.rows("show", 1)[0]["prompt"], "one\ntwo m e y")

    def test_your_editor_for_long_text(self):
        self.chats("read -r")
        self.open()
        self.see("● online")
        self.chat()
        self.write("Short")
        self.say(" and long\n\ntext")
        self.keys("C-g")
        self.see("Short and long", "text", "enter open")
        self.keys("Enter")
        self.see("ctrl-q back", seconds=20)
        self.assertEqual(self.rows("show", 1)[0]["prompt"], "Short and long\n\ntext")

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

    def test_crash_reason_visible_before_reopening_a_chat(self):
        self.rows("chat", "Refactor")
        self.sh(ORC, "worker", "--chats", "--once", "--", "bash", "-c",
                'echo 2 > "$ORC_RUN_DIR/oom-gib"; exit 143')
        self.open((80, 24))
        self.see("failed", "Out of memory (limit 2 GiB)")
        self.tmux("resize-window", "-t", "m", "-x", "160", "-y", "30")
        self.see("What happened", "Out of memory (limit 2 GiB)")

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
        self.see("enter read", "n new", "tab archive", "? keys", "q quit", "● online", "m merge", gone=("q back",))
        self.keys("Enter")
        self.see("Report", "enter talk", "d diff", "s switch", "m merge", "e close", "q back", gone=("e stop",))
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
        self.see("New chat", "What do you want to do?")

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

    def test_lesson_beside_a_working_chat(self):
        self.chats('case $ORC_PROMPT in *"learn skill"*) echo LESSON;; *) echo WORKING;; esac; read -r')
        self.open((160, 32))
        self.see("online")
        self.chat()
        self.write("add retries")
        self.keys("Enter")
        self.see("WORKING", seconds=20)
        self.keys("C-q")
        self.see("add retries", "w why")
        self.keys("w")
        self.see("WORKING", "LESSON", seconds=20)
        self.keys("C-q")
        self.see("add retries", "Use the learn skill")
        lesson = self.rows("show", 2)[0]
        self.assertEqual((lesson["policy"], lesson["worktree"]), ("chat", "0"))
        self.assertIn("chat 1", lesson["prompt"])

    def test_a_chat_draws_itself_for_the_preview(self):
        # An agent that draws a box as wide as its terminal, again at each resize
        (self.tmp/"box.py").write_text(
            "import os, signal, time\n"
            "def draw(*_):\n"
            "    w = os.get_terminal_size().columns\n"
            "    print('\\x1b[2J\\x1b[H┌' + '─'*(w-2) + '┐\\r\\n│' + f'BOX {w}'.ljust(w-2) + '│\\r\\n└' + '─'*(w-2) + '┘', end='', flush=True)\n"
            "signal.signal(signal.SIGWINCH, draw)\n"
            "draw()\n"
            "while True: time.sleep(1)\n")
        self.chats(f"exec python3 {self.tmp}/box.py")
        self.open((160, 30))
        self.see("● online")
        self.chat()
        self.keys("Enter")
        self.see("BOX 160", "ctrl-q back", seconds=20)
        for size, preview in ((160, 89), (120, 65)):
            self.tmux("resize-window", "-t", "m", "-x", size, "-y", 30)
            self.see(f"BOX {size}", "ctrl-q back")
            self.keys("C-q")
            s = self.see(f"BOX {preview}", "┌" + "─"*(preview - 2) + "┐", "└" + "─"*(preview - 2) + "┘")
            self.assertRegex(s, rf"│BOX {preview} +│")
            self.keys("Enter")
            self.see("┌" + "─"*(size - 2) + "┐", "ctrl-q back")
        self.tmux("resize-window", "-t", "m", "-x", 90, "-y", 30)  # no preview, so nothing to fit
        self.keys("C-q")
        self.see("Archive", gone=("BOX",))
        self.keys("Enter")
        self.see("BOX 90", "ctrl-q back")
        self.keys("C-q")
        self.see("Archive", gone=("BOX",))
        self.keys("q")
        self.see("LEFT 0")
        # The same for a chat that is only watched
        self.open((160, 30))
        self.see("BOX 89", "┌" + "─"*87 + "┐", seconds=20)
        # but not while someone has it open elsewhere
        other = "tmux", "-L", self.tmp.name + "-other", "-f", "/dev/null"
        self.addCleanup(lambda: self.sh(*other, "kill-server", ok=None))
        self.sh(*other, "new-session", "-d", "-x", "140", "-y", "30", f"{ORC} attach 1 --project demo")
        end = time.time() + 20
        while "BOX 140" not in self.sh(*other, "capture-pane", "-p") and time.time() < end:
            time.sleep(.1)
        time.sleep(1.5)
        s = self.sh(*other, "capture-pane", "-p")
        self.assertIn("BOX 140", s)
        self.assertIn("┌" + "─"*138 + "┐", s)

    def test_the_list_says_whose_turn_it_is(self):
        title = "printf '\\033]0;%s\\007' "
        self.chats(f"printf '^W\\n^R\\n: (.+)$\\n' > ../title; {title}'W: The parser'; echo READY; read -r; {title}'R: The parser'; read -r; {title}'W: The parser'; "
                   f"sleep 9; {title}'R: The parser'; read -r")
        self.open()
        self.see("● online")
        self.chat()
        self.write("hi")
        self.keys("Enter")
        self.see("READY", seconds=20)
        self.keys("C-q")
        self.see_row("1  The parser", "working")  # called as its agent calls it
        self.keys("Enter")
        self.see("READY")
        self.keys("Enter", "C-q")
        self.see_row("1  The parser", "your turn")
        self.see("Chats", gone=("1 waiting",))  # it ended as you left
        self.keys("Enter")
        self.see("ctrl-q back")
        self.keys("Enter", "C-q")
        self.see_row("1  The parser", "working")
        self.see_row("●   1  The parser", "your turn", seconds=25)
        self.see("1 waiting")
        self.keys("Enter")
        self.see("ctrl-q back")
        self.keys("C-q")
        self.see("your turn", gone=("1 waiting",))

    def test_switch_goes_on_from_a_live_chat(self):
        self.chats('[[ -e made ]] && echo "GOT $(cat made)" || { echo work > made; echo READY; }; sleep 60')
        self.open()
        self.see("● online")
        self.chat()
        self.write("Start it")
        self.keys("Enter")
        self.see("READY", seconds=20)
        self.keys("C-q")
        self.see("s switch")
        self.keys("s")
        self.see("Switch chat 1   claude   laptop   own worktree", "carry over", "enter open   ^j new line")
        self.write("Finish it")
        self.keys("Enter")
        self.see("GOT work", "demo  2  Finish it", seconds=30)
        self.keys("C-q")
        self.see("1  Start it", "stopped", "2  Finish it", "open")

    def test_a_chat_stays_open_behind_the_list(self):
        self.chats('echo "CHATTING $ORC_PROMPT"; read -r')
        self.open()
        self.see("Nothing waits for you", "● online")
        self.chat()
        self.see("New chat   claude   laptop", "enter open")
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
        self.see("why?", "stopped", gone=("CHATTING",))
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

    def test_an_agent_can_copy_to_your_clipboard(self):
        self.chats("echo READY; read -r; printf '\\033]52;c;Y29waWVkIHRleHQ=\\007'; read -r")
        self.open()
        self.tmux("set", "-s", "set-clipboard", "on")  # this tmux stands for your terminal
        self.see("● online")
        self.chat()
        self.keys("Enter")
        self.see("READY", seconds=20)
        self.keys("Enter")
        end = time.time() + 5
        while (got := self.tmux("show-buffer", ok=None)) != "copied text" and time.time() < end:
            time.sleep(.1)
        self.assertEqual(got, "copied text")

    def test_the_preview_is_live_without_opening_the_chat(self):
        self.chats('for n in $(seq 1000); do echo "$ORC_PROMPT step $n."; sleep .2; done')
        self.open((160, 30))
        self.see("● online")
        self.chat()
        self.write("Count")
        self.keys("Enter")
        self.see("Count step 3.", seconds=20)
        self.keys("C-q")
        self.see("tab archive")
        self.keys("q")
        self.see("LEFT 0")
        self.open((160, 30))  # knows only the last screen
        def step():
            return max(map(int, re.findall(r"Count step (\d+)\.", self.screen())), default=0)
        self.see("Count step ")
        old = step()
        end = time.time() + 15
        while step() < old + 40 and time.time() < end:
            time.sleep(.1)
        first = step()
        self.assertGreaterEqual(first, old + 40)
        time.sleep(2)
        self.assertGreater(step(), first)
        self.assertIn("watch 1 --project demo", (self.tmp/"calls").read_text())
        self.keys("Enter")  # opens the chat itself, not the window that only watches
        self.see("ctrl-q back", "Count step")
        self.keys("C-q")
        self.see("tab archive", "Count step")
        self.keys("q")
        self.see("LEFT 0")
        self.assertEqual(self.rows("show", 1)[0]["status"], "running")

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
            self.see_row(f"talk {n}", "stopped")
        self.keys("e")
        self.see("Archived chat 2", "talk 1", gone=("talk 2",))
        self.keys("Tab")
        self.see("talk 2", "closed", "tab chats", gone=("talk 1",))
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

    def test_an_open_chat_is_stopped_and_merged(self):
        self.chats('echo x > made; echo READY; sleep 60')
        self.open()
        self.see("● online")
        self.chat()
        self.keys("Enter")
        self.see("READY", "ctrl-q back", seconds=20)
        self.keys("C-q")
        self.see("d diff")
        self.keys("m")
        self.see("Merge chat 1 into main? Its agent stops first.")
        self.keys("y")
        self.see("Merged chat 1", "stopped", seconds=30)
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
        self.see_row("Chat ", "stopped")
        self.keys("m")
        self.see("Merge chat 1 into main?")
        self.keys("y")
        self.see("Merged chat 1", "stopped")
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
        for quit in (lambda: (self.keys("C-q"), self.see("tab archive"), self.keys("q"), self.see("LEFT 0")), lambda: self.tmux("kill-server")):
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
        self.job("Add it", "echo x > made")  # its worker is known, and takes no chats
        self.open()
        self.see("Add it", "● online")
        self.chat()
        self.keys("Enter")
        self.see("Waiting for the agent to start")
        self.keys("C-q")
        self.see_row("Chat ", "queued")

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
        self.keys("n")
        self.see("New chat   claude ")
        self.assertLess(time.time() - start, .5)
        mail = self.tmp/"mail"
        for path in (mail, *mail.rglob("*")):
            self.assertEqual(path.stat().st_mode & 0o77, 0, path)


if __name__ == "__main__":
    unittest.main()
