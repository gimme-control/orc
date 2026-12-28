# Orcspace

A terminal frontend for Orc. Use it independently of other clients.
It needs Orc, tmux and Python 3 with curses on Linux or WSL.

```sh
ln -s "$PWD/contrib/orcspace/orcspace" "$HOME/.local/bin/orcspace"
orcspace
```

Run the link command from the repository root. Register each working project
with `orc init`. The frontend reads Orc's registered checkout list and uses the
CLI for operations. State lives in `~/.local/state/orcspace` or `ORCSPACE_HOME`.
With the default location it can read previous Orcmail state without modifying it.

## Work in one conversation

Press **n**, type your message and press Enter. Tab selects the harness and
machine, model, then project if you have several. Type a custom model or use
the arrows. Ctrl-j adds a new line, Ctrl-g opens your editor, Esc saves a draft.
Drafts are separate for each project and for chats and unattended jobs.
Ask the harness to implement something in the same conversation. **Ctrl-q**
returns to the list and leaves that session running.

| From the list | Action |
| --- | --- |
| j / k, Enter | Select, then open a conversation or read a job |
| N | Explicitly start an unattended job |
| r | Enter a chat, answer a blocked agent or follow up on a job |
| T | Publish a short assignment title to project agents. Empty clears it |
| d | Inspect the diff |
| f, / | Browse files or search code |
| w, t | Edit NOTES.md or open a shell in the worktree |
| p | Stop and save the agent without archiving its conversation |
| s | Continue saved work in a linked chat with a different harness or model |
| m | Confirm a manual merge into the current branch |
| e | Archive a chat, stop a job or close a result |
| Tab, ?, q | Toggle archive, show keys, go back or quit |

At 105 columns the list and preview appear together. In a live conversation
at 90 columns or wider, worktree tools open beside the chat. **Ctrl-]** changes
panes. After Ctrl-q, press the same tool key to return to an open pane.
Close the tool normally when done. Save and close editors before merging or switching agents.
See [workspace behavior](../../docs/operations.md#handoffs-and-workspace-tools)
for remote routing and what carries across a handoff.

Interactive instructions go directly to the harness. On a running unattended
job, **r** only saves a note. To take over that job, open it and press Enter
again to confirm stopping the unattended run. A blocked question can be
answered directly. Merge always asks first.

## Test

```sh
PATH="$PWD/build:$PATH" python3 -B contrib/orcspace/test_orcspace.py -v
```

The suite uses disposable repositories and dummy agents. Screen tests drive
the actual program through tmux. The Flow test calls the real CLI with a
simulated screen and can also use an absolute `ORC_TEST_BIN`.
