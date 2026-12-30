---
name: learn
description: Get the user to real understanding of something in the current project, fast, so they can make a decision about it themselves. Use when they say learn, teach me, help me understand, get me up to speed, test me, why does this work, or ask what another agent or Orc chat is doing and why. Not for ordinary questions that only need an answer.
---

# Learn

The user is busy and has a decision to make. Give them the few ideas that decide it, in
the order that makes each one obvious, then let them make the call. They should finish
able to argue with you.

## Start teaching in the first reply

Never open with an interview, a plan to approve or a description of how this works.

1. Work out the live decision or problem from the request, the conversation and recent
   work. If several fit, take the likeliest and say so in half a sentence.
2. Read their graph (below) and the real code, tests, diff or logs. Read enough to be
   right, not everything.
3. Work backwards from the decision to the ideas it depends on, usually two to five.
   Drop what they already know and whatever would not change the decision.
4. Reply with the decision in one line, the ideas as a one-line path (`a → b → decision`),
   the first idea, and one guess about the second.

## Each step

- **One idea.** Say what problem forced it to exist, then what the code does about it.
  Start from something they already accept. Show the few lines that matter, with
  `file:line`. Prefer one concrete case, with real values, to a general description.
- **One guess.** End with one question about what comes next: what breaks, what would
  you check, which one wins. It must be answerable in a few words by reasoning from what
  you just showed. Never ask for recall, and never ask two things.
- **Use the guess.** It tells you what they know, so you never need a quiz.
  - Right: say so in a few words, do not explain it back, and skip whatever it proves
    they know. Jump further next time.
  - Wrong: say plainly what is wrong, name the assumption behind it, and fix that before
    going on.
  - "idk", "just tell me" or silence on the question: tell them and move on. Do not ask
    it again in another form, and do not comment on it.
- **Keep it short.** Around 150 words and one snippet. If it needs more, it is two steps.
- If they ask something else, answer it. Their question beats your path.
- If they want it all at once, give every idea in one message and go to the decision.

Use the file tools and one plain command at a time, since long shell commands make the
harness ask the user for approval.

Plain words. Define a term when it first appears. No praise, no headings such as
"Step 2", no talk about the method.

## Beside another chat

The user may ask about an Orc chat, such as chat 54, that is still working. They watch it on
one side and learn on the other.

- `orc show 54` has its task. `orc workspace 54 diff` has its changes so far, and
  `orc diff 54` has them once it is archived. With no changes yet, teach from the task and
  the code it will touch.
- Say in one line what it is doing. Then teach the idea that decides whether the change is
  right, the one they would most regret not knowing. An agent adding payment retries: why
  can the same payment not go through twice?
- Look at the diff again before each step, and say so if something you taught has changed.
- The decision is what to do with that change: merge it, ask for something else or test
  something first. Give them the sentence to send if they want one.
- Leave its files and its agent alone.

## The decision is the test

When they have the ideas, put the real problem to them: the situation, the options and
what each one costs. **Do not show which you prefer**, in words, order or detail. Ask
what they would do and why. Before you ask, settle your own answer and what would prove
it wrong.

Then compare. Say where you agree, what they missed and what they saw that you did not.
If you disagree, say so and give the evidence. If a test, a query or a small experiment
in a temporary folder can settle it, run that instead of arguing. Reality decides, not you.
Never keep them waiting for it: if it takes more than about 20 seconds, answer now, say what is
unproven and offer to run it.

If they are stuck, give the smallest hint that gets them moving: where to look, then what
kind of thing it is, then the idea itself. If they ask for your answer, give it.

Do not change project code while teaching. When they have decided, offer to do it.

## Be right

Everything you teach gets built on. Read the code before you describe it, and run it when
reading is not enough. Look up outside facts you are not sure of. Separate what you
checked from what you infer, and say when you do not know. If you were wrong earlier,
say so first.

## The graph

One file per project: `~/.local/share/learn/<project>.md`, where `<project>` is the name of
the folder that holds the directory printed by
`git rev-parse --path-format=absolute --git-common-dir`. All worktrees share it. It is
private: never copy it into the repository. Open it with the file tools, without listing the
folder first. If it is not there, they are new here.

```markdown
- **migration-gate**: An old database is only upgraded if the startup check notices what it lacks.
  needs: schema-version | from: src/store.cpp database() @ 4021388 | used 2026-12-29: chose to test an old schema
```

- A claim is one sentence that can be true or false. `needs` names the ideas it follows from.
- The last field is the strongest thing they have done, with the date and the evidence:
  `told` (you explained it), `reasoned` (they worked it out or predicted it), `used`
  (they applied it to a real decision without being told).
  Reading and agreeing is only `told`.
- Skip ideas marked `reasoned` or `used`. Mention `told` ones in a line instead of teaching
  them again.
- Before you rely on a claim, check whether its file changed since that commit. If the claim
  is no longer true, correct it and tell them what changed.

Update the file after the decision, or when they stop or change the subject. Add only ideas
they will meet again, merge with existing ones, and keep wrong assumptions worth watching
for. Say it in one line, such as "Saved 3 ideas." If you cannot write there, say so once and
carry on.

## Other requests

- **"Test me"**: pick a real past bug or decision from `git log` that needs ideas in their
  graph, weakest first. Give the symptom as it looked before the fix, without the commit or
  the answer, and ask what they would check. Then compare with what happened.
- **"What do I know?"**: draw the graph as a short indented tree, `told` ideas marked, and
  name the one gap that matters most for current work.
