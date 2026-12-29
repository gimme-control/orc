# Orcspace

A terminal frontend for Orc. Use it independently of other clients.
It needs Orc, tmux and Python 3 with curses on Linux or WSL.

```sh
ln -s "$PWD/contrib/orcspace/orcspace" "$HOME/.local/bin/orcspace"
orcspace
```

Run the link command from the repository root after [installing Orc](../../README.md#install).
Orcspace uses the same `orc` on `PATH` as your shell. Check `command -v orc`
and `orc version --verbose` to identify the build. For remote projects,
`orc status` warns when the coordinator runs a different build.

Register each working project with `orc init`. The frontend reads Orc's registered checkout list and uses the
CLI for operations. State lives in `~/.local/state/orcspace` or `ORCSPACE_HOME`.
With the default location it can read previous Orcmail state without modifying it.

## Everything is a chat

Press **n**, type your message and press Enter. Tab goes to the agent and machine,
the model, approvals, the project if you have several, then its own worktree or your project folder. Type a custom model
or use the arrows. Ctrl-j adds a new line, Ctrl-g opens your editor, Esc saves a
draft for that project. **Ctrl-q** returns to the list and leaves the agent running.

An agent asks before risky steps unless you choose "keeps going without asking".
That is chosen again for each chat.

| Key | Action |
| --- | --- |
| n | New chat |
| j / k, Enter | Select, then open it and talk to its agent |
| d | What it changed |
| s | Go on with another agent or model |
| m | Merge into your current branch |
| e | Archive. Enter in the archive brings a chat back |
| Tab, ?, q | The archive, all keys, back or quit |

| State | Meaning |
| --- | --- |
| working | Its agent is busy |
| your turn | It finished, or it asks you something. ● marks what you have not seen |
| open | It runs, but this agent does not tell whose turn it is |
| stopped | No agent runs. Enter goes on with the conversation |

Claude Code and Codex tell whose turn it is through the title of their terminal.
See [agents/claude](../../scripts/agents/claude) to add this for another agent.
The title also names the chat, unless you set one with `orc title`.

Archiving also removes the chat's worktree, once everything is saved on its branch.
Opening the chat again brings it back.

If a merge conflicts, Orcspace offers to hand it to the same chat. Your commit is
merged into its branch, its agent sorts the files out, and you merge again.

Jobs from `orc run` are in the same list. Enter shows the report, and Enter again
talks to the agent. A job that changed nothing goes straight to the archive.

<<<<<<< HEAD
At 105 columns the list and preview appear together. An open chat behind the list
is as wide as the preview, so its agent fits boxes and tables to it, and gets the
full screen back when you enter it. In a live chat at 90 columns
=======
At 105 columns the list and preview appear together. The preview of the selected
chat is live while its agent runs, also when you have not opened it. It only watches,
and lets go after 10 minutes without a change or a key. In a live chat at 90 columns
>>>>>>> 4867c06b7ff1c264470863d05d537eb16f61f113
or wider, its diff opens beside it. **Ctrl-]** changes panes.
See [handoffs](../../docs/operations.md#handoffs-and-the-diff)
for remote routing and what carries across to another agent.

## Test

```sh
PATH="$PWD/build:$PATH" python3 -B contrib/orcspace/test_orcspace.py -v
```

The suite uses disposable repositories and dummy agents. Screen tests drive
the actual program through tmux. The Flow test calls the real CLI with a
simulated screen and can also use an absolute `ORC_TEST_BIN`.
