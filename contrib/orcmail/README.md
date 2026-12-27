# orcmail

Read and answer your agents like mail, in the terminal. It only runs `orc` commands.

    orcmail    # your jobs
    orcchat    # your chats

It is one screen with two lists, and Tab goes from one to the other. You never leave it: you
write at the bottom, the report is beside the list when the window is wide, and a chat you
open stays open behind the list.

| Key | |
| --- | --- |
| `j` `k`, `space` | move, scroll the report |
| `enter`, `q` | read a job or open a chat, back or quit |
| `ctrl-q` | back from a chat. It stays open, so going in again takes no time |
| `n` `c` | new job, new chat |
| `r` | reply: answer a question, or go on with a finished job |
| `d` | what it changed, which is what a merge brings |
| `w` | what it does and did. Scroll up freely, `G` is live again |
| `m` `e` | merge, or close without merging. `e` also puts away what failed or was answered |
| `a` `s` | take over a job, stop it |
| `p` `u` | one project after the other or all, check now |

**Jobs.** One line is one piece of work, from the first task to the merge. What you reply, what
an agent asks and the conflicts it has all stay in that line, and only its state changes:
`queued`, `working`, `asks you`, `to merge`, `done`. The Inbox has what waits for you. An answer
that changed nothing is there until you read it, and one with a question until you reply or
close it. For orc each reply is a job of its own, so `orc log` shows more of them.

**Writing.** Enter sends, Ctrl-j is a new line, and Tab goes to the agent, the model and the
project, which the arrow keys change. Ctrl-g opens your editor for longer text. Esc keeps
what you wrote for the next time.

**Chats.** They are listed by project and never go away. The list says which agent is
`working` and where it is `your turn`. A chat is called after what you say first. After ten
minutes away orcmail lets go of it, but its agent goes on, and `enter` always goes on with
the conversation.

**Conflicts.** When a job does not merge, orcmail offers to give the conflict to an agent. Then
you merge the same line again.

One Python file, which needs tmux, as orc does. orc does not depend on it. To install it, run
this here:

    ln -s "$PWD/orcmail" ~/.local/bin/orcmail
    ln -s "$PWD/orcmail" ~/.local/bin/orcchat

Your unread marks, unsent text and the last screen of each chat are in `~/.local/state/orcmail`.

Test: `python3 test_orcmail.py` (needs tmux and orc, uses a throwaway orc of its own).
