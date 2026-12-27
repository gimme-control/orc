# orclearn

A tutor in the terminal. It finds out what you already know, plans a path from there, and
teaches one step at a time, asking before and after each step.

    orclearn --command 'codex exec -'

The model is any command that reads a prompt on stdin and prints a reply: `codex exec -`,
`ollama run qwen3`, `claude -p`, or your own script. There is no default. `ORCLEARN_COMMAND`
sets it for good. The lesson is kept in a file here and not in the model, so you can change
models in the middle of one.

| | |
| --- | --- |
| a topic | start a lesson |
| `/practice TOPIC` | get problems, with hints one at a time, and no solution until the end |
| a number | go on with a saved lesson |

Inside a lesson:

| | |
| --- | --- |
| `?` | you don't know |
| `/side QUESTION` | ask a helper. It can't see the answer to the open question |
| `/skip` | pass on this question or problem |
| `/recall` | switch between multiple choice and answering in your own words |
| `/command CMD` | use another model from here on |
| `/quit` | leave, the lesson is saved |

The tutor can read files in the folder you start it in, but not outside it, and not ones that look like secrets.
Lessons are in `~/.local/state/orclearn`.

## In orc

orc does not know about orclearn. In your project, a worker opens it as a chat:

    orc worker --name learn --agent learn --chats -- orclearn --command 'codex exec -'
    orc chat --agent learn --machine learn

Stop the worker and it is gone from orc.

## Install

One Python file and its prompts, no packages needed. Run this here:

    ln -s "$PWD/orclearn" ~/.local/bin/orclearn

Test: `python3 test_orclearn.py` (one test needs orc and tmux, and uses a throwaway orc of its own).

## Where the teaching comes from

[LearnHarness](https://github.com/amosblomqvist/learnharness) by amosblomqvist, at commit `cc44bd9`.

* `prompts/` has its prompts word for word, except `terminal.md` and `tool-calls.md`, which are ours.
  `teaching-methodology.md` is the theory they come from.
* `prompts/tools.json` has its tool descriptions, schemas and fixed messages, generated from its source.
* `orclearn` follows its rules: a prober that hands over to a teacher, answers fixed before you see the
  question, no question on a step that is not in the plan, solutions hidden until a problem is closed.
* Left out: the knowledge graph, web research, demos, images, and the prompts that are only about those.

LearnHarness is AGPL-3.0, so this folder is too (see `LICENSE`). The rest of orc is MIT.
