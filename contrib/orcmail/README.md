# orcmail

Read and answer your agents like mail, in the terminal. It only runs `orc` commands.

    orcmail    # your jobs
    orcchat    # your chats

It is one screen with two lists, and Tab goes from one to the other. `?` shows every key.

| Key | |
| --- | --- |
| `j` `k`, `enter`, `q` | move, read a job or open a chat, back or quit |
| `n` `c` | new job, new chat |
| `r` | reply. A waiting agent gets your answer, a finished job is continued by a new agent |
| `d` | what it changed |
| `w` | what it does and did. Scroll up freely, `G` is live again |
| `m` `e` | merge, or close without merging. `e` also clears a failed job |
| `a` `s` | take over a job, stop it |
| `p` `u` | one project after the other or all, check now |

`n` opens your editor. Write the task there, and change the project, agent, model or machine
if you like. Clear it to cancel. `c` asks where, and for a first message, which can be empty.

Leave a chat with Ctrl-b then d. It stays in the list until you close it with `e`, and `enter`
goes on with the conversation.

One Python file, no packages needed. orc does not depend on it. To install it, run this here:

    ln -s "$PWD/orcmail" ~/.local/bin/orcmail
    ln -s "$PWD/orcmail" ~/.local/bin/orcchat

Your unread marks and unsent text are in `~/.local/state/orcmail`.

Test: `python3 test_orcmail.py` (needs tmux and orc, uses a throwaway orc of its own).
