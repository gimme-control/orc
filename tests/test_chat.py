"""Chats in a real terminal, with fake agents. Same disposable setup as test_orc."""

import fcntl
import json
import os
import pty
import struct
import subprocess
import sys
import termios
import threading
import time
import unittest
import uuid
from pathlib import Path

import test_orc  # takes the Orc path from argv

Orc = test_orc.Orc


class ChatTest(unittest.TestCase):
    run_cmd = test_orc.OrcTest.run_cmd
    git = test_orc.OrcTest.git
    orc = test_orc.OrcTest.orc
    show = test_orc.OrcTest.show

    def setUp(self):
        test_orc.OrcTest.setUp(self)
        self.env["TERM"] = "xterm-256color"
        self.bin = self.home.parent / "bin"
        self.bin.mkdir()

    def until(self, check, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if check():
                return
            time.sleep(0.05)
        self.fail(self.orc("log"))

    def stays(self, seconds):
        """The job keeps running for this long."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.assertIn(self.show()["status"], ("running", "blocked"))
            self.assertIsNone(self.worker.poll())
            time.sleep(0.2)

    def ends(self, status, seconds=15):
        self.assertEqual(self.worker.wait(seconds), 0)
        task = self.show()
        self.assertEqual(task["status"], status, task)
        self.run_cmd("tmux", "-L", task["session"], "has-session", ok=False)
        return task

    def attach(self, action="attach", *flags):
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 90, 0, 0))
        client = subprocess.Popen([Orc, action, "1", *flags], env=self.env, cwd=self.repo,
                                  stdin=slave, stdout=slave, stderr=slave)
        os.close(slave)

        def drain():
            try:
                while os.read(master, 8192):
                    pass
            except OSError:
                pass

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()

        def cleanup():
            if client.poll() is None:
                client.kill()
                client.wait()
            reader.join(3)
            os.close(master)

        self.addCleanup(cleanup)
        label = self.show()["session"]
        self.until(lambda: subprocess.run(["tmux", "-L", label, "display-message", "-p", "#{session_attached}"],
                                          env=self.env, capture_output=True, text=True).stdout.strip() == "1")
        return master, client

    def test_claude_tracks_session_switches_per_chat(self):
        config = self.home.parent / "Claude's config"
        self.env.update(HOME=str(self.home.parent), CLAUDE_CONFIG_DIR=str(config),
                        PATH=f"{self.bin}:{self.env['PATH']}", ORC_AGENT="claude", ORC_CHAT="1", ORC_PROMPT="")
        fake = self.bin / "claude"
        fake.write_text(f"#!{sys.executable}\nimport sys, json\nprint(json.dumps(sys.argv[1:]))\n")
        fake.chmod(0o700)
        transcripts = config / "projects" / "same-folder"
        transcripts.mkdir(parents=True)

        def launch(chat):
            folder = self.home / chat
            folder.mkdir(exist_ok=True)
            self.env["ORC_RUN_DIR"] = str(folder)
            args = json.loads(self.run_cmd("bash", test_orc.SCRIPTS / "job.sh"))
            settings = json.loads(args[args.index("--settings") + 1])
            hook = settings["hooks"]["SessionStart"][0]
            self.assertEqual(hook["matcher"], "clear|resume")
            return args[:2], hook["hooks"][0]["command"]

        def switch(command, source, session):
            data = dict(hook_event_name="SessionStart", source=source, session_id=session)
            self.run_cmd("sh", "-c", command, stdin=json.dumps(data))

        (flag, first), hook = launch("one")
        self.assertEqual(flag, "--session-id")
        (transcripts / f"{first}.jsonl").touch()
        (_, other), other_hook = launch("two")
        second, third = str(uuid.uuid4()), str(uuid.uuid4())
        for sid in (second, third):
            (transcripts / f"{sid}.jsonl").touch()
            switch(hook, "clear", sid)
            self.assertEqual(launch("one")[0], ["--resume", sid])
        switch(other_hook, "clear", other)
        switch(hook, "resume", second)
        switch(hook, "fork", third)
        switch(hook, "clear", str(uuid.uuid4()))  # never saved
        self.assertEqual(launch("one")[0], ["--resume", second])
        self.assertEqual(launch("two")[0], ["--session-id", other])
        self.assertEqual((self.home / "one/session").read_text(), first)
        (transcripts / f"{second}.jsonl").unlink()
        self.assertEqual(launch("one")[0], ["--resume", third])
        (transcripts / f"{third}.jsonl").unlink()
        self.assertEqual(launch("one")[0], ["--resume", first])

    def test_chat_watch_detach_and_return(self):
        self.env.pop("TMUX", None)
        self.env["PATH"] = str(self.bin) + os.pathsep + self.env["PATH"]
        (self.bin / "claude").write_text(f"""#!{sys.executable}
import sys, os
assert sys.argv[1] == '--session-id' and sys.argv[3] == '--settings'
assert sys.argv[5:] == ['--model', 'opus'] and os.isatty(0)
open('ready', 'w').close()
open('answer', 'w').write(input())
""")
        (self.bin / "claude").chmod(0o755)
        self.orc("chat", "--model", "opus")
        script = Path(__file__).resolve().parents[1] / "scripts/job.sh"
        self.worker = subprocess.Popen([Orc, "worker", "--once", "--name", "laptop-claude", "--chats",
                                        "--agent", "claude", "--timeout", "1",
                                        "--", "bash", script], env=self.env, cwd=self.repo)
        def stop():
            if self.worker.poll() is None:
                self.worker.terminate()
                self.worker.wait(10)
        self.addCleanup(stop)
        self.until(lambda: self.show()["run"])
        session = self.show()["session"]
        self.until(lambda: (self.home / "runs" / session / "work/ready").exists())
        for action in ("watch", "attach"):
            master, client = self.attach(action)
            if action == "watch":
                os.write(master, b"ignored\r")
            for key in (b"\x02", b"d"):  # tmux takes keys without a pause for a paste
                time.sleep(0.1)
                os.write(master, key)
            self.assertEqual(client.wait(5), 0)
        self.stays(1.5)
        master, client = self.attach()
        os.write(master, b"hello\r")
        task = self.ends("idle")
        self.assertEqual(task["session"], session)
        self.assertEqual(self.git("show", task["branch"] + ":answer"), "hello")

    def test_leaving_a_chat_with_ctrl_c_is_not_a_failure(self):
        self.env.pop("TMUX", None)
        for n, (op, code, status) in enumerate((("chat", "exit 130", "idle"), ("chat", "echo hi > made; exit 130", "idle"),
                                                ("chat", "exit 1", "failed"), ("run", "exit 130", "failed")), 1):
            self.orc(op, *(["work"] if op == "run" else []), "--agent", "claude")
            self.run_cmd(Orc, "worker", "--name", "node", "--chats", "--drain", "--agent", "claude", "--", "bash", "-c", code)
            self.assertEqual((n, self.show(n)["status"]), (n, status))
        self.assertEqual(self.git("show", self.show(2)["branch"] + ":made"), "hi")

    def worker_for(self, code, agent="claude"):
        """A worker whose agents run CODE, with the real job.sh."""
        self.env.pop("TMUX", None)
        self.env["PATH"] = str(self.bin) + os.pathsep + self.env["PATH"]
        (self.bin / agent).write_text("#!/bin/bash\n" + code + "\n")
        (self.bin / agent).chmod(0o755)
        script = Path(__file__).resolve().parents[1] / "scripts/job.sh"
        self.worker = subprocess.Popen([Orc, "worker", "--name", "node", "--chats", "--agent", agent, "--", "bash", script],
                                       env=self.env, cwd=self.repo)
        self.addCleanup(lambda: (self.worker.terminate(), self.worker.wait(20)))

    def test_archiving_removes_the_worktree_and_opening_brings_it_back(self):
        self.env["ORC_TIDY_SECONDS"] = "1"
        self.env["ORC_AGENT_HOME"] = str(self.home.parent / "agent")  # not the one of this machine
        (self.repo / ".gitignore").write_text(".env\nnode_modules/\n")
        self.git("add", ".gitignore")
        self.git("commit", "-qm", "ignore")
        for name in ("first", "second"):
            self.orc("chat", "--agent", "claude", name)
        self.worker_for('[[ -e made ]] || { echo work > made; mkdir node_modules; echo x > node_modules/x; }\n'
                        'if [[ "$*" == *second* ]]; then echo secret > .env; fi\ntouch ready.tmp; rm ready.tmp; read -r')
        trees = []
        for n in (1, 2):
            self.until(lambda: self.show(n)["run_status"] == "running")
            trees.append(self.home / "runs" / self.show(n)["session"] / "work")
            self.until(lambda: (trees[-1] / "node_modules/x").exists())
        self.press("Enter", id=1)
        self.until(lambda: self.show(1)["status"] == "idle")
        time.sleep(3)
        self.assertTrue(trees[0].exists())  # it is still open
        branch = self.show(1)["branch"]
        self.orc("close", 1)
        self.until(lambda: not trees[0].exists())
        self.assertEqual(self.git("show", branch + ":made"), "work")  # not merged, and still there
        self.assertTrue((trees[1] / ".env").exists())
        self.orc("close", 2)  # its agent still runs, and is ended first
        said = lambda: self.run_cmd(Orc, "show", "2")
        self.until(lambda: ".env" in said())
        time.sleep(2.5)
        self.assertEqual(said().count("The worktree of this archived chat stays"), 1)
        self.assertEqual((trees[1] / ".env").read_text(), "secret\n")
        self.attach()
        self.until(lambda: (trees[0] / "made").exists())
        self.assertEqual(self.show(1)["branch"], branch)
        time.sleep(2.5)
        self.assertTrue(trees[0].exists())

    def test_chats_in_the_project_folder(self):
        for name in ("one", "two"):  # as many as you like
            self.orc("chat", "--no-worktree", "--agent", "claude", name)
        self.worker_for('for name; do :; done; echo work > "$name"; echo more >> README; read -r; git add "$name"; git commit -qm "By $name"; read -r')
        (self.repo / "mine").write_text("not committed")
        for n, name in ((1, "one"), (2, "two")):
            self.until(lambda: (self.repo / name).exists() and self.show(n)["run_status"] == "running")
            self.assertEqual((self.show(n)["branch"], self.show(n)["worktree"]), ("", "0"))
            self.assertFalse((self.home / "runs" / self.show(n)["session"] / "work").exists())
        self.assertEqual(self.orc("workspace", 1, "path")[0]["path"], str(self.repo.resolve()))
        self.assertIn("mine", self.run_cmd(Orc, "workspace", "1", "diff"))
        self.press("Enter", id=1)
        self.until(lambda: "By one" in self.git("log", "--format=%s"))
        before = self.git("status", "--porcelain"), self.git("rev-parse", "HEAD")
        self.press("Enter", id=1)
        self.until(lambda: self.show(1)["status"] == "idle")
        self.orc("stop", 2)
        self.until(lambda: self.show(2)["status"] == "idle")
        self.assertEqual((self.git("status", "--porcelain"), self.git("rev-parse", "HEAD")), before)  # orc itself did nothing
        self.assertEqual(self.git("for-each-ref", "refs/heads/orc"), "")
        self.run_cmd(Orc, "merge", "1", ok=False)
        self.attach()
        self.assertEqual(self.show(1)["run_status"], "running")
        self.orc("close", 1)
        self.until(lambda: self.show(1)["run_status"] != "running")
        self.assertTrue((self.repo / "one").exists())
        self.orc("chat", "--from", 2, "--agent", "claude", "go on")
        self.assertEqual(self.show(3)["parent"], "2")

    def test_a_worker_that_does_not_stay_also_tidies(self):
        self.env["ORC_AGENT_HOME"] = str(self.home.parent / "agent")
        self.orc("chat", "--agent", "claude")
        drain = lambda: self.run_cmd(Orc, "worker", "--name", "node", "--chats", "--drain", "--agent", "claude", "--", "bash", "-c", "echo x > made")
        self.env.pop("TMUX", None)
        drain()
        tree = self.home / "runs" / self.show()["session"] / "work"
        self.assertTrue(tree.exists())
        self.orc("close", 1)
        drain()
        self.assertFalse(tree.exists())
        self.assertEqual(self.git("show", self.show()["branch"] + ":made"), "x")

    def press(self, *keys, id=1):
        session = self.show(id)["session"]
        self.until(lambda: (self.home / "runs" / session / "ready").exists())
        self.run_cmd("tmux", "-L", session, "send-keys", "-t", session, *keys)

    def test_whose_turn_it_is(self):
        """From the title of the terminal, as Claude and Codex set it."""
        for n, (agent, busy, ready, topic) in enumerate((
                ("claude", "\u25d0 Claude Code", "\u2733 Fix the parser", "Fix the parser"),
                ("codex", "\u2827 Working | 01a2bf7e-9ac8-7eb1", "[ ! ] Action Required | Add tests", "Add tests"),
                ("codex", "\u2827 Working | Add tests", "Ready | Add tests", "Add tests"),
                ("codex", "Something else", "\u2827 Thinking | Add tests", None)), 1):
            with self.subTest(agent=agent, ready=ready):
                title = "printf '\\033]0;%s\\007' "
                self.orc("chat", "--agent", agent)
                self.worker_for(f"[[ -z ${{TMUX:-}} || {agent} == codex ]] || exit 9\n{title}'{busy}'; read -r; {title}'{ready}'; read -r", agent)
                self.until(lambda: self.show(n)["turn"] == ("working" if topic else "") and self.show(n)["run_status"] == "running")
                self.assertEqual((self.show(n)["topic"], self.show(n)["turned"]), ("", "") if ready[0] != "R" else ("Add tests", ""))
                self.press("Enter", id=n)
                self.until(lambda: self.show(n)["turn"] == ("yours" if topic else "working"))
                task = self.show(n)
                self.assertEqual(task["topic"], topic or "Add tests")
                self.assertEqual(bool(task["turned"]), bool(topic))
                self.press("Enter", id=n)
                self.until(lambda: self.show(n)["status"] == "idle")
                self.assertEqual(self.show(n)["turned"], task["turned"])  # still there when its agent has left
                self.worker.terminate()
                self.worker.wait(20)

    def test_approvals_are_asked_for_unless_you_say_so(self):
        for n, (agent, auto, flag) in enumerate((("claude", True, "--permission-mode auto"), ("claude", False, "--permission-mode"),
                                                 ("codex", True, "--ask-for-approval never"), ("codex", False, "--ask-for-approval")), 1):
            self.orc("chat", "--agent", agent, *["--auto"]*auto, "hello")
            self.worker_for('echo "$*" > said', agent)
            self.until(lambda: self.show(n)["status"] == "idle")
            said = self.git("show", self.show(n)["branch"] + ":said")
            self.assertEqual(flag in said, auto, said)
            self.assertTrue(said.endswith("hello"), said)
            self.assertEqual(self.show(n)["auto"], str(int(auto)))
            self.worker.terminate()
            self.worker.wait(20)
        self.orc("run", "--auto", "a job never asks", ok=False)

    def test_the_agent_of_a_chat_sorts_out_its_conflicts(self):
        commit = lambda text: ((self.repo / "song").write_text(text), self.git("add", "."), self.git("commit", "-qm", "song"))
        def refused():
            p = subprocess.run([Orc, "merge", "1"], env=self.env, cwd=self.repo, capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            return p.stderr
        commit("la\n")
        self.orc("chat", "--agent", "claude", "sing one")
        self.worker_for('last="${@: -1}"; [[ -e ../once ]] || { touch ../once; echo one >> song; exit; }\n'
                        'echo "$last" > ../told; read -r; [[ $REPLY != fix ]] || sed -i "/^[<=>]\\{7\\}/d" song')
        self.until(lambda: self.show()["status"] == "idle")
        commit("la\ntwo\n")
        self.assertIn("onflicts in song", refused())
        head = self.git("rev-parse", "HEAD")

        def again(answer):
            _, client = self.attach("attach", "--resolve")
            run = self.home / "runs" / self.show()["session"]
            self.until(lambda: (run / "told").exists())
            text = (run / "work/song").read_text()
            self.press(answer, "Enter")
            self.until(lambda: self.show()["status"] == "idle")
            client.wait(20)
            return text, (run / "told").read_text()

        text, told = again("leave")
        self.assertIn("<<<<<<<", text)
        self.assertIn("I merged main (" + head[:12], told)
        self.assertIn("onflict marks are left in song", refused())
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        again("fix")  # already merged, so only the marks are left
        diff = self.run_cmd(Orc, "diff", "1")
        self.assertIn("+one", diff)
        self.assertNotIn("+two", diff)  # only what the chat did
        self.run_cmd(Orc, "merge", "1")
        self.assertEqual(sorted((self.repo / "song").read_text().split()), ["la", "one", "two"])

    def test_chat_and_job_run_side_by_side(self):
        """With one slot, for a permanent worker and for one that leaves when nothing is queued."""
        self.env.pop("TMUX", None)
        self.env["PATH"] = str(self.bin) + os.pathsep + self.env["PATH"]
        n = 0
        for kind in ((), ("--drain",)):
            hold = self.home.parent / f"hold{n}"
            code = f"if [[ $ORC_CHAT == 1 ]]; then read -r; else while [[ ! -e '{hold}' ]]; do sleep .05; done; fi"
            command = [Orc, "worker", "--name", "node", "--chats", "--agent", "claude", "--machine-slots", "1", *kind,
                       "--", "bash", "-c", code]
            start = lambda: subprocess.Popen(command, env=self.env, cwd=self.repo)
            job, chat, later = n + 1, n + 2, n + 3
            n += 3
            self.orc("run", "work", "--agent", "claude")
            workers = [start()]
            self.addCleanup(lambda all=workers: [(w.terminate(), w.wait(20)) for w in all if w.poll() is None])
            self.until(lambda: self.show(job)["status"] == "running")
            self.orc("chat")
            if kind:  # the server starts a worker for each assignment
                workers.append(start())
            self.until(lambda: self.show(chat)["status"] == "running")
            hold.touch()
            self.until(lambda: self.show(job)["status"] == "completed")
            self.orc("run", "more", "--agent", "claude")
            if kind:
                workers.append(start())
            self.until(lambda: self.show(later)["status"] == "completed")
            self.assertEqual(self.show(chat)["status"], "running")
            session = self.show(chat)["session"]
            self.until(lambda: (self.home / "runs" / session / "ready").exists())
            self.run_cmd("tmux", "-L", session, "send-keys", "-t", session, "Enter")
            self.until(lambda: self.show(chat)["status"] == "idle")
            if kind:
                self.assertEqual([w.wait(20) for w in workers], [0, 0, 0])
            else:
                workers[0].terminate()
                self.assertEqual(workers[0].wait(20), 0)


if __name__ == "__main__":
    unittest.main()
