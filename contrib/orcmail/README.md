# orcmail

Read and answer your agents like mail, in the terminal. It only runs `orc` commands.

    orcmail

Everything is a thread. A thread is a chat, or a job with all your replies to it. There is one
list by project, with what waits for you first in each, and an archive for what is over.

| Key | |
| --- | --- |
| `enter` | open a thread. Once more, and you talk to its agent |
| `n` | new job or chat |
| `r` | reply: answer a question, or go on with a finished job |
| `m` | merge |
| `e` | end it: stop what works, put away what is over |
| `tab` | the archive, and back |
| `j` `k`, `space` | move, scroll the thread |
| `q` | back, or quit |

**Jobs.** What you reply, what an agent asks and the conflicts it has stay in one line, and only
its state changes: `queued`, `working`, `asks you`, `to merge`, `done`. An answer that changed
nothing is `answered` until you reply or press `e`. For orc each reply is a job of its own that
knows which one it continues, so `orc log` shows more of them.

**Opening one.** A job that works shows what it does, live. After that you see its report, all that a
merge would bring, and what was said before. One that failed shows the end of its output. When the
window is wide, all this is beside the list. All of the output is in `orc watch ID`.

**Writing.** Enter sends, Ctrl-j is a new line, and Tab goes to job or chat, the agent, the model
and the project, which the arrow keys change. The models are those you used before, and you can type
any other. Ctrl-g opens your editor for longer text. Esc keeps what you wrote for the next time.

**Chats.** `ctrl-q` brings you back to the list and the chat stays open, so going in again takes no
time. `open` means that its agent runs, `idle` that it ended, and `enter` always goes on with the
conversation. After ten minutes away orcmail lets go of it, but its agent goes on. A chat is called
after what you say first.

**Ending.** `e` asks before it stops an agent or closes a job with changes. Nothing is deleted:
`r` on a job or `enter` on a chat in the archive brings it back.

**Conflicts.** When a job does not merge, orcmail offers to give the conflict to an agent. Then
you merge the same line again.

One Python file, which needs tmux, as orc does. orc does not depend on it. To install it, run
this here:

    ln -s "$PWD/orcmail" ~/.local/bin/orcmail

Your unread marks, unsent text and the last screen of each chat are in `~/.local/state/orcmail`.

Test: `python3 test_orcmail.py` (needs tmux and orc, uses a throwaway orc of its own).
