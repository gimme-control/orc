# orcmail

Read and answer your agents like mail, in the terminal. It only runs `orc` commands.

    orcmail    # your jobs
    orcchat    # your chats

It is one screen with three lists, Mail, Chats and Archive, and Tab goes to the next. You never leave it: you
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
| `t` | try it: a terminal in a copy of your project with this merged in |
| `w` | what it does and did. Scroll up freely, `G` is live again |
| `m` `e` | merge, or put in the archive. A job with changes is closed without merging |
| `a` `s` | take over a job, stop it |
| `p` `u` | one project after the other or all, check now |

**Jobs.** One line is one piece of work, from the first task to the merge. What you reply, what
an agent asks and the conflicts it has all stay in that line, and only its state changes:
`queued`, `working`, `asks you`, `to merge`, `done`. The Inbox has what waits for you, and
an answer that changed nothing is there until you reply or press `e`. For orc each reply is a job of its own, so `orc log` shows more of them.

**Trying.** `t` shows what you get before you merge. Run it there, go back with `ctrl-q`, and
merge or reply. Your project is not touched. The copy has only what git has, so a project may
need its packages or a `.env` first. It goes when you merge or close the job, with any new
files in it. If you changed or committed the project's own files there, it is kept, and orcmail
says where.

**Writing.** Enter sends, Ctrl-j is a new line, and Tab goes to the agent, the model and the
project, which the arrow keys change. The models are those you used before, and you can type
any other. Ctrl-g opens your editor for longer text. Esc keeps what you wrote for the next time.

**Chats.** They are listed by project. The list says which agent is `working` and where it is
`your turn`, also when it asks whether it may use the folder. A chat is called after what you
say first. After ten minutes away orcmail lets go of it, but its agent goes on, and `enter`
always goes on with the conversation.

**Archive.** What you merged, closed or stopped, and the chats you put there with `e`, which
stops their agent. Nothing is deleted: `r` on a job or `enter` on a chat brings it back.

**Conflicts.** When a job does not merge, orcmail offers to give the conflict to an agent. Then
you merge the same line again.

One Python file, which needs tmux, as orc does. orc does not depend on it. To install it, run
this here:

    ln -s "$PWD/orcmail" ~/.local/bin/orcmail
    ln -s "$PWD/orcmail" ~/.local/bin/orcchat

Your unread marks, unsent text, copies to try and the last screen of each chat are in `~/.local/state/orcmail`.

Test: `python3 test_orcmail.py` (needs tmux and orc, uses a throwaway orc of its own).
