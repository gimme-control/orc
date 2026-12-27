"""Drives the real orclearn in a terminal, with a model that replies from a script.

    python3 test_orclearn.py [-k NAME]
"""
import codecs
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import pty
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("orclearn", str(HERE/"orclearn"))
spec = importlib.util.spec_from_loader("orclearn", loader)
orclearn = importlib.util.module_from_spec(spec)
loader.exec_module(orclearn)

# Git's own ids of these files in amosblomqvist/learnharness at cc44bd97fee66b4856eb6879cc87a59ff1a331b2.
ORIGINAL = {
    "practice/00-base.md": "8ca1fc1e3116e223ac1f0aeae1617af26eb80fbe",
    "practice/10-doctrine.md": "18ca22c525a9ba90c539af8569cde3c3428aa0ae",
    "prober/10-probe-doctrine.md": "46c4c6f699f5396fe11fc4ddea60cac9ac38ff0f",
    "shared/10-voice.md": "e42359765d42b220e903dd2fe15a20ad401e4282",
    "shared/15-accuracy.md": "e474ee6a763fa7331b8027d09b4eb5be981f34ef",
    "shared/16-mental-model.md": "916fa30fad99143abea7de88f0822c96ffaf7ac5",
    "shared/20-question-tools.md": "3aec6b7db8e6c16c279132a92e7d685fcb06a94c",
    "shared/25-confidence.md": "fc6d88389cdd891491b58a7a4a26d26442fab625",
    "shared/30-learner-files.md": "947cadbe014424ec624a2e76f4341a82d8991fd0",
    "shared/35-side-conversations.md": "ee3c5b643d38e118eb66a2e62d8ada0cabbe735b",
    "side-chat/00-base.md": "4a349cae83e10ab29215bce9b578dbc4379b79e4",
    "side-chat/90-style.md": "b31e939a614f0414b349b9b25f6f3600f2b820f1",
    "system-prompt.md": "67d986b3ca0ccd0222b3748bb84487f43dd7ea25",
    "teacher/05-method.md": "4c5ae02e14920203933bf058d85dc49de79a8665",
    "teacher/10-planning.md": "79f92808e80be75977edfa2b352223fe2dd3ac41",
    "teacher/20-teaching.md": "e362b0f0dd33a13399d5dc77821e58d62b64114a",
    "teacher/28-predictions.md": "ee7f38f54e440d1def22660250f6eb450e4662dc",
    "teacher/30-question-principles.md": "54d9441f3bd7e33cb825b1cc4550c9f5c0f84ece",
    "../teaching-methodology.md": "8ec89f147c145b8925ccd407ad48a0b1921d6a89",
}
# Replies come from files 1, 2, 3... and every prompt is kept next to its reply.
MODEL = """n=$(ls {0}/prompt.* 2>/dev/null | wc -l); n=$((n+1)); cat > {0}/prompt.$n; cat {0}/$n"""


def call(tool, text="", **args):
    return f'{text}\n\n<tool name="{tool}">\n{json.dumps(args)}\n</tool>'


CHOICES = dict(question="What is 2 + 2?", options=[dict(label="four", value="a"), dict(label="five", value="b"), dict(label="three", value="c")],
               explanation="Count two, then two more.", correctAnswer="a")
PLAN = "graph TD\n  count[Counting] --> add[Adding]\n  add --> times[Times]"


class Copied(unittest.TestCase):
    def test_prompts_are_word_for_word(self):
        ours = {"terminal.md", "tool-calls.md"}
        found = {str(p.relative_to(HERE/"prompts")) for p in (HERE/"prompts").rglob("*.md")} - ours
        self.assertEqual(found, set(ORIGINAL) - {"../teaching-methodology.md"})
        for name, blob in ORIGINAL.items():
            data = (HERE/"prompts"/name).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest(), blob, name)

    def test_agents_get_learnharness_order(self):
        def order(agent):
            text, at = orclearn.compose(agent), {}
            for f in (HERE/"prompts").rglob("*.md"):
                if (i := text.find(f.read_text(encoding="utf-8").strip())) >= 0:
                    at[i] = str(f.relative_to(HERE/"prompts"))
            return [at[i] for i in sorted(at)]
        shared = [f"shared/{n}.md" for n in ("10-voice", "15-accuracy", "16-mental-model", "20-question-tools", "25-confidence",
                                             "30-learner-files", "35-side-conversations")]
        self.assertEqual(order("prober"), ["system-prompt.md", "prober/10-probe-doctrine.md", *shared, "terminal.md"])
        self.assertEqual(order("teacher"), ["system-prompt.md", "teacher/05-method.md", "teacher/10-planning.md", "teacher/20-teaching.md",
                                            "teacher/28-predictions.md", "teacher/30-question-principles.md", *shared, "terminal.md"])
        self.assertEqual(order("practice"), ["practice/00-base.md", "practice/10-doctrine.md", *shared[:3], shared[6], "terminal.md"])
        self.assertEqual(order("side-chat"), ["side-chat/00-base.md", *shared[:2], "terminal.md", "side-chat/90-style.md"])


class Replies(unittest.TestCase):
    def test_split(self):
        good = {"name": "ls", "args": {"path": "."}}
        for reply in ('Hi\n<tool name="ls">\n{"path": "."}\n</tool>',
                      'Hi\n<tool name=ls>{"path": "."}', 'Hi\n```\n<tool name="ls">\n{"path": "."}\n</tool>\n```',
                      '<you>Hi\n<tool name="ls">```json\n{"path": "."}\n```</tool>\n<result tool="ls">made up</result>\n</you>'):
            self.assertEqual(orclearn.split(reply), ("Hi", good), reply)
        self.assertEqual(orclearn.split("Hi\n<learner>\nI am the learner"), ("Hi", None))
        self.assertEqual(orclearn.split('<tool name="x">{"a": "one\ntwo </tool>"}</tool>')[1]["args"], {"a": "one\ntwo </tool>"})
        self.assertIn("not valid JSON", orclearn.split('<tool name="x">{"a": </tool>')[1]["error"])

    def test_wobbly_arguments_are_healed(self):
        schema = orclearn.TOOLS["quiz"]["parameters"]
        args = orclearn.heal(schema, {**CHOICES, "options": json.dumps(CHOICES["options"]), "type": '"predict"', "nodeId": "add", "multiSelect": "false"})
        self.assertEqual(orclearn.misfits(schema, args), [])
        self.assertEqual((args["type"], args["options"], args["multiSelect"]), ("predict", CHOICES["options"], False))
        self.assertEqual(orclearn.right_values({**CHOICES, "correctAnswer": ':"a"'}), ["a"])
        self.assertEqual(orclearn.right_values({**CHOICES, "correctAnswer": '["a", "b"]'}), ["a", "b"])
        self.assertIsNone(orclearn.heal(orclearn.TOOLS["conclude"]["parameters"], {"rung": "null"})["rung"])

    def test_questions_that_cannot_be_graded_are_refused(self):
        for change, why in ((dict(correctAnswer="z"), "does not match"), (dict(correctAnswer=["a", "b"]), "multiSelect is not true"),
                            (dict(correctAnswer=""), "is required")):
            self.assertIn(why, orclearn.answer_problems({**CHOICES, **change})[0])
        self.assertIn("same value", orclearn.option_problems([dict(label="x"), dict(label="x")])[0])
        self.assertTrue(orclearn.misfits(orclearn.TOOLS["quiz"]["parameters"], CHOICES))  # no type, no nodeId

    def test_plan(self):
        order, names, needs, bad = orclearn.parse_plan('graph TD\n%% note\n b["Bee"] --> c\n a --> b')
        self.assertEqual((order, names, needs, bad), (["a", "b", "c"], {"a": "a", "b": "Bee", "c": "c"}, {"a": [], "b": ["a"], "c": ["b"]}, []))
        for plan, why in (("", "empty"), ("a --> b", "header"), ("graph TD\nA --> b", "lowercase slug"), ("graph TD\na --> a", "self-loop"),
                          ("graph TD\na --> b --> a", "cycle"), ("graph TD\nsubgraph one two", "can't parse"), ("graph TD", "No nodes")):
            self.assertIn(why, "\n".join(orclearn.parse_plan(plan)[3]), plan)

    def test_model_text_cannot_control_the_terminal(self):
        self.assertEqual(orclearn.clean("a\x1b]0;title\x07b\x1b[2J\x9b31mc\r\n\u202ed\x00"), "ab31mc\nd")


class Files(unittest.TestCase):
    def test_only_the_lesson_folder_and_no_secrets(self):
        with tempfile.TemporaryDirectory() as d:
            root, was = Path(d).resolve()/"in", orclearn.ROOT
            (root/"sub").mkdir(parents=True)
            (root.parent/"out.txt").write_text("needle")
            (root/"sub/a.py").write_text("one\nneedle\n")
            (root/".env").write_text("needle")
            (root/"link").symlink_to(root.parent/"out.txt")
            orclearn.ROOT = root
            self.addCleanup(setattr, orclearn, "ROOT", was)
            self.assertEqual(orclearn.grep("NEEDLE"), "sub/a.py:2: needle")
            self.assertEqual(orclearn.find("*.py"), "sub/a.py")
            self.assertEqual(orclearn.ls(), "link\nsub/")
            self.assertEqual(orclearn.read("sub/a.py", 2), "needle\n")
            for path in ("../out.txt", str(root.parent/"out.txt"), "link", ".env", "~"):
                with self.assertRaises(ValueError, msg=path):
                    orclearn.read(path)
            (root/"long").write_text("x\n"*700)
            self.assertIn("go on with offset 501", orclearn.read("long"))


class Screen:
    """orclearn in a terminal of its own."""

    def __init__(self, test, home, folder, *args):
        self.pid, self.fd = pty.fork()
        if not self.pid:
            os.chdir(folder)
            os.environ.update(ORCLEARN_HOME=str(home), TERM="xterm", COLUMNS="100", LINES="40", INPUTRC="/dev/null")
            os.execv(sys.executable, [sys.executable, str(HERE/"orclearn"), *args])
        self.test, self.text, self.at, self.decode = test, "", 0, codecs.getincrementaldecoder("utf-8")("replace").decode
        test.addCleanup(self.end)

    def end(self):
        try:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass
        os.close(self.fd)

    def see(self, want):
        """Wait for WANT after what was seen before. Returns the text up to it."""
        limit = time.monotonic() + 15
        while (i := self.text.find(want, self.at)) < 0:
            if time.monotonic() > limit or not select.select([self.fd], [], [], 1)[0]:
                if time.monotonic() > limit:
                    self.test.fail(f"never saw {want!r} in:\n{self.text[self.at:]}")
                continue
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                self.test.fail(f"orclearn ended before {want!r}:\n{self.text[self.at:]}")
            self.text += re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\r", "", self.decode(data))
        seen, self.at = self.text[self.at:i], i + len(want)
        return seen

    def type(self, text):
        os.write(self.fd, (text + "\n").encode())

    def left(self):
        self.see("Saved.")
        return os.waitstatus_to_exitcode(os.waitpid(self.pid, 0)[1])


class Lessons(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.command = MODEL.format(shlex.quote(str(self.dir)))
        self.count = 0

    def replies(self, *replies):
        for reply in replies:
            self.count += 1
            (self.dir/str(self.count)).write_text(reply)

    def open(self, *args):
        return Screen(self, self.dir/"home", self.dir, "--command", self.command, *args)

    def prompt(self, n):
        return (self.dir/f"prompt.{n}").read_text()

    def result(self, n, tool):
        """The last result the model saw in prompt N."""
        found = re.findall(rf'<result tool="{tool}">\n(.*?)\n</result>', self.prompt(n), re.S)
        return json.loads(found[-1])

    def pick(self, s, label):
        """The letter an option was given, from the screen."""
        s.see("or ? if you don't know: ")
        return re.findall(rf"([A-Z])\. {label}", s.text)[-1]

    def test_probe_plan_teach(self):
        self.replies(
            call("quiz", "First, a question.", **CHOICES),  # the teacher's tool, not there yet
            call("probe", **{**CHOICES, "correctAnswer": "z"}),
            call("probe", **CHOICES),
            call("probe", "Another.", **{**CHOICES, "question": "And 1 + 3?"}),
            call("probe_done", assessment=dict(strands=[dict(strand="sums", assessment="Holds small sums.")], summary="Start at adding.")),
            call("plan_init", mermaid=PLAN),
            "We go from counting to times. Does this plan suit you?",
            call("quiz", "Adding first.", **CHOICES, type="predict", nodeId="nowhere"),
            call("quiz", **CHOICES, type="predict", nodeId="add"),
            call("quiz", "Adding is counting on.", **{**CHOICES, "question": "What is 3 + 1?"}, type="check", nodeId="add"),
            "That is the lesson.")
        s = self.open("sums")
        s.see("First, a question.")
        s.see("What is 2 + 2?")
        letter = self.pick(s, "four")
        s.type("nonsense words")
        s.see("Pick from the list")
        s.see("don't know: ")
        s.type(letter.lower())
        s.see("0 to 100? Enter for 50: ")
        s.type("500")
        s.see("Enter for 50: ")
        s.type("90")
        s.see("Your thinking, or Enter: ")
        s.type("two and two\\")
        s.type("make four")
        s.see("Right.")
        s.see("Count two")
        # What was refused, and what the model was told.
        self.assertIn("there is no tool quiz now, you have: probe, ask_user_question, probe_done, read", self.prompt(2))
        self.assertIn('correctAnswer "z" does not match any option value. Valid values: "a", "b", "c".', self.prompt(3))

        s.see("And 1 + 3?")
        s.see("don't know: ")
        s.type("?")
        s.see("Your thinking, or Enter: ")
        s.type("")
        s.see("The answer is:")
        s.see("four")
        got = self.result(4, "probe")
        self.assertEqual(list(got), ["kind", "optionOrder", "answers", "correct", "confidence", "thinking"])
        self.assertEqual((got["correct"], got["confidence"], got["thinking"]), (True, 90, "two and two\nmake four"))
        self.assertEqual((got["answers"][0]["label"], got["answers"][0]["letter"], got["optionOrder"][letter]), ("four", letter, 1))

        s.see("Where you are")
        s.see("sums\nHolds small sums.")
        s.see("The plan")
        s.see("2. Adding (needs 1)")
        s.see("Does this plan suit you?")
        s.see("Enter to go on: ")
        again = self.result(5, "probe")
        self.assertEqual((again["dontKnow"], "correct" in again, "confidence" in again), (True, False, False))
        teacher = (HERE/"prompts/teacher/05-method.md").read_text(encoding="utf-8").strip()
        self.assertNotIn(teacher, self.prompt(5))
        self.assertIn(teacher, self.prompt(6))
        self.assertIn(orclearn.TEXTS["handoff"], self.prompt(6))
        self.assertEqual(self.result(7, "plan_init")["nodeIds"], ["count", "add", "times"])
        s.type("")

        # A prediction is open at once, and its explanation is left to the teaching.
        s.see("Adding first.")
        s.see("Prediction · 2 of 3 · Adding")
        letter = self.pick(s, "five")
        self.assertIn('nodeId "nowhere" matches no node', self.prompt(9))
        s.type(letter)
        s.see("Enter for 50: ")
        s.type("")
        s.see("Your thinking, or Enter: ")
        s.type("")
        s.see("Not quite. The answer is:")
        seen = s.see("Adding is counting on.")
        self.assertNotIn("Count two", seen)
        self.assertEqual((self.result(10, "quiz")["correct"], self.result(10, "quiz")["confidence"]), (False, 50))

        # A check waits for the reading.
        self.assertNotIn("What is 3 + 1?", s.see("Check your understanding."))
        s.see("just Enter: ")
        s.type("so it is counting")
        s.see("Check · 2 of 3 · Adding")
        s.see("What is 3 + 1?")
        s.see("don't know: ")
        s.type("/skip")
        s.see("That is the lesson.")
        self.assertEqual(self.result(11, "quiz"), {"kind": "quiz", "dismissed": True})
        s.see("Enter to go on: ")
        s.type("/quit")
        self.assertEqual(s.left(), 0)

    def test_leave_in_a_question_change_model_and_go_on(self):
        self.replies(call("probe", "A question for you.", **CHOICES), "Good.")
        s = self.open("sums")
        letter = self.pick(s, "four")
        s.type("/quit")
        s.left()
        s = Screen(self, self.dir/"home", self.dir, "--command", "echo out of credit >&2; exit 3")
        s.see("1  sums")
        s.see("learn? ")
        s.type("1")
        s.see("A question for you.")
        self.assertEqual(self.pick(s, "four"), letter)
        s.type(letter)
        s.see("Enter for 50: ")
        s.type("100%")
        s.see("Your thinking, or Enter: ")
        s.type("")
        s.see("failed (3)")
        s.see("out of credit")
        s.see("change the model: ")
        s.type("/command " + self.command)
        s.see("change the model: ")
        s.type("")
        s.see("Good.")
        self.assertTrue(self.result(2, "probe")["correct"])

    def test_side_question_never_sees_the_answer(self):
        self.replies(call("probe", "Let's see.", **{**CHOICES, "explanation": "SECRET why"}), "It means adding.", "Good.")
        s = self.open("sums")
        s.see("don't know: ")
        s.type("/side what is the plus?")
        s.see("It means adding.")
        s.see("don't know: ")
        side = self.prompt(2)
        self.assertIn("### OPEN question", side)
        self.assertIn("What is 2 + 2?", side)
        self.assertIn("Side question: what is the plus?", side)
        self.assertNotIn("SECRET", side)
        self.assertNotIn("correctAnswer", side.split("<lesson>")[1])
        s.type("?")
        s.see("Your thinking, or Enter: ")
        s.type("")
        s.see("SECRET why")
        s.see("Good.")
        self.assertIn("Learner:\nwhat is the plus?", self.prompt(3))
        self.assertIn("Helper:\nIt means adding.", self.prompt(3))

    def test_own_words_and_preferences(self):
        self.replies(call("ask_user_question", question="How deep?", options=[dict(label="Quick", description="ten minutes"), dict(label="Full")]),
                     call("ask_user_question", question="Which?", options=[dict(label="Red"), dict(label="Blue"), dict(label="Green")], multiSelect=True),
                     call("probe", **CHOICES), call("recall", question="Why four?", correctAnswer="Because counting on twice."), "Close.")
        s = self.open("sums")
        s.see("A. Quick — ten minutes")
        s.see("B. Full")
        s.see("or your own answer: ")
        s.type("somewhere between")
        s.see("3. Green")
        s.see("own answer: ")
        s.type("/recall")
        s.see("own words")
        s.see("own answer: ")
        s.type("3, 1")
        s.see("Why four?")
        s.see("Your answer: ")
        self.assertEqual(self.result(2, "ask_user_question"), {"kind": "ask", "optionOrder": {"A": 1, "B": 2}, "other": "somewhere between"})
        self.assertEqual(self.result(3, "ask_user_question")["answers"], [{"index": 1, "label": "Red"}, {"index": 3, "label": "Green"}])
        self.assertIn("there is no tool probe now, you have: recall", self.prompt(4))
        s.type("you count")
        s.see("Because counting on twice.")
        s.see("Close.")
        self.assertEqual(self.result(5, "recall"), {"kind": "explain", "text": "you count"})

    def test_practice(self):
        problem = dict(statement="Add 17 and 25.", mode="recall", modelSolution="THE WHOLE SOLUTION is 42")
        done = dict(outcome="solvedWithHints", verdict="The carry slipped once.", rung="R1", missClass=None, retest=True)
        self.replies(call("conclude", **done), call("problem", "Here we go.", **problem), "What do the ones make?", call("conclude", "Yes.", **done),
                     "The carry is yours now.", "Because ten ones are one ten.", call("problem", **{**problem, "statement": "Add 38 and 14."}),
                     "Then we stop here.")
        s = self.open("/practice adding")
        s.see("Add 17 and 25.")
        s.see("or your answer: ")
        self.assertIn("no active problem to conclude", self.prompt(2))
        self.assertIn((HERE/"prompts/practice/10-doctrine.md").read_text(encoding="utf-8").strip(), self.prompt(2))
        self.assertNotIn("You are the agent of a learning harness. Your job is to install", self.prompt(2))
        s.type("32?")
        s.see("What do the ones make?")
        s.see("or your answer: ")
        self.assertIn("<learner>\nYour thinking:\n32?\n</learner>", self.prompt(3))
        self.assertNotIn("THE WHOLE", s.text)
        s.type("42")
        s.see("Solved with hints")
        s.see("The carry slipped once.")
        s.see("THE WHOLE SOLUTION is 42")
        s.see("The carry is yours now.")
        s.see("Enter for the next problem: ")
        s.type("why carry?")
        s.see("one ten.")
        s.see("next problem: ")
        s.type("")
        s.see("Add 38 and 14.")
        s.see("or your answer: ")
        self.assertIn(orclearn.TEXTS["next"], self.prompt(7))
        s.type("/skip")
        self.assertNotIn("THE WHOLE", s.see("next problem: "))
        s.type("")
        s.see("Then we stop here.")
        self.assertIn('{"outcome": "dismissed"}', self.prompt(8))

    def test_tutor_reads_the_project(self):
        (self.dir/"notes.txt").write_text("the lesson is about owls")
        self.replies(call("read", "Let me look.", path="notes.txt"), call("read", path="/etc/passwd"), "Owls, then.")
        s = self.open("my notes")
        s.see("read notes.txt")
        s.see("Owls, then.")
        self.assertIn("the lesson is about owls", self.prompt(2))
        self.assertIn("outside the lesson's folder", self.prompt(3))

    def test_keeps_asking_only_so_long(self):
        self.replies(*[call("probe", question="?")]*5, "Better.")
        s = self.open("sums")
        s.see("got this tool call wrong 5 times")
        s.see("model: ")
        s.type("")
        s.see("Better.")

    def test_stop_a_slow_model(self):
        s = Screen(self, self.dir/"home", self.dir, "--command", "sleep 60", "sums")
        s.see("thinking")
        time.sleep(.3)
        os.write(s.fd, b"\x03")
        s.see("Stopped.")
        s.see("change the model: ")
        os.write(s.fd, b"\x04")
        self.assertEqual(s.left(), 0)

    def test_says_what_it_needs(self):
        env = {k: v for k, v in os.environ.items() if k != "ORCLEARN_COMMAND"}
        r = subprocess.run([sys.executable, HERE/"orclearn", "sums"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("needs a command that runs a model", r.stderr)

    @unittest.skipUnless(shutil.which("orc") and shutil.which("tmux"), "needs orc and tmux")
    def test_opens_as_an_orc_chat(self):
        """With a real orc in a throwaway home, and nothing changed in orc."""
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ORC", "TMUX", "GIT_"))}
        env.update(ORC_HOME=str(self.dir/"orc"), ORCLEARN_HOME=str(self.dir/"home"), GIT_CONFIG_GLOBAL="/dev/null", TERM="xterm-256color")
        repo = self.dir/"demo"
        repo.mkdir()

        def sh(*cmd):
            return subprocess.run(cmd, env=env, cwd=repo, check=True, capture_output=True, text=True, timeout=30).stdout

        def until(check):
            limit = time.monotonic() + 20
            while not (got := check()):
                self.assertLess(time.monotonic(), limit, sh("orc", "list"))
                time.sleep(.05)
            return got

        def job():
            found = json.loads(sh("orc", "--json", "show", "1"))
            return found[0] if isinstance(found, list) else found

        for cmd in (["git", "init", "-qb", "main"], ["git", "config", "user.name", "T"], ["git", "config", "user.email", "t@example.invalid"],
                    ["git", "commit", "-q", "--allow-empty", "-m", "demo"], ["orc", "init", "demo", "--local"]):
            sh(*cmd)
        self.replies(call("probe", "First, a question.", **CHOICES))
        worker = subprocess.Popen(["orc", "worker", "--name", "learn", "--agent", "learn", "--chats", "--",
                                   HERE/"orclearn", "--command", self.command], env=env, cwd=repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: worker.poll() is None and (worker.terminate(), worker.wait(20)))
        until(lambda: "learn" in sh("orc", "workers"))
        sh("orc", "chat", "--json", "--agent", "learn", "--machine", "learn")
        session = until(lambda: job()["run"] and job()["session"])

        def pane():
            return subprocess.run(["tmux", "-L", session, "capture-pane", "-p"], env=env, capture_output=True, text=True).stdout

        until(lambda: "What do you want to learn?" in pane())
        sh("tmux", "-L", session, "send-keys", "sums", "Enter")
        until(lambda: "if you don't know:" in pane())
        self.assertIn("First, a question.", pane())
        sh("tmux", "-L", session, "send-keys", "/quit", "Enter")
        until(lambda: job()["status"] == "completed")


if __name__ == "__main__":
    unittest.main()
