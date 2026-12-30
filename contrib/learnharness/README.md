# Learn

A skill that teaches you what you need to make a decision in the project you are in.
It starts from the real code, asks for one quick guess per step, skips what you know,
and has you make the call before it shows its own. [The reasoning](learning.md).

```sh
mkdir -p ~/.claude/skills ~/.agents/skills
ln -s "$PWD/contrib/learnharness" ~/.claude/skills/learn
ln -s "$PWD/contrib/learnharness" ~/.agents/skills/learn
```

Run this from the repository root. The first link is for Claude Code, the second for Codex.
It then works in all your projects.

- `/learn how leases work, I need to decide on auto retry` (`$learn` in Codex)
- "Just tell me" skips a question. "All at once" skips them all.
- "Test me" gives you a real past bug from the project, without the fix.
- "What do I know?" shows your graph.

In [Orcspace](../orcspace), **w** opens a lesson beside the selected chat, about what that
chat is doing, while it goes on working.

What you learned is in `~/.local/share/learn/<project>.md`, outside the repository, so all
worktrees share it and it is never committed. It is plain text. Edit or delete it freely.
Without auto mode, Claude Code asks before it uses that file. To allow it, add this to
`permissions.allow` in `~/.claude/settings.json`:

```json
"Read(~/.local/share/learn/**)", "Edit(~/.local/share/learn/**)", "Bash(orc show *)", "Bash(orc workspace *)"
```
