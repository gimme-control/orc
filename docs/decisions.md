# Orc product decisions

Orc should let me delegate work in parallel and decide where to get involved.
I should be able to go from an agent's claim to the code, tests or discussion
behind it without having to find the right machine and checkout myself.

These decisions describe the intended experience. See [operations.md](operations.md)
for current behavior.

## Keep it small

- Orc is a minimal orchestration layer, like Git: modular, composable, powerful
  enough to shoot yourself in the foot. It is there so that working with agents is
  not a slot machine. It is not there to hold hands.
- Give options, not policies. Trust me and the agent to handle the rest. Do not add
  limits, warnings or special cases for things that a session can work out itself.
- Before adding something, ask if a flag, Git or the harness already does it.

## How I work

- **Worktree or not.** I choose for each chat. A worktree is the default.
  `--no-worktree` works in the project folder itself, with as many chats as I like.
- **Flat delegation.** Agents report directly to me. I set priorities and make
  tradeoffs. No management agents or recursive delegation by default.
- **A chat is the only primitive. There are no separate jobs.** I can discuss an
  idea, ask for implementation, leave and come back to the same conversation.
  Working with agents is not email: no replies that start new work, no saved notes
  and no reports to file. `orc run` stays in the CLI for scripts, and its jobs
  open as chats.
- **Whose turn it is.** The list says working, your turn or stopped. If a harness
  does not tell, it says open. Never guess.
- **New chat.** Orcspace only asks which agent, machine and folder. I choose the
  model and approvals inside the harness.
- **Direct visibility.** Keep the project list and conversation preview. Show a
  short title, state, harness, model, machine and branch. Questions and results
  belong in the conversation. I choose what to inspect and when.
- **Intervention.** Let me give a running agent instructions when its harness
  supports it. Clearly distinguish a saved note from a delivered instruction.
- **Review and merge.** Agents report what changed and what they verified.
  I can inspect the diff and ask follow-ups. I merge unless I explicitly
  delegate that step.

## What Orc owns

- **Execution.** Keep Orc a CLI and Orcspace its terminal interface. Let me pick
  the harness and local or remote machine. The harness manages execution,
  tool approvals and running tests.
- **Installation.** Install Orc independently. Orcspace uses the same `orc`
  on `PATH` as the terminal. Keep the frontend optional and avoid bundling a
  second CLI with it.
- **Access.** Use my account on the selected machine, subject to the harness's
  permissions. Avoid a separate `orc-agent` account. Use Git worktrees to keep
  edits separate. Worktrees do not restrict access to other files or credentials.
- **Diff.** From a conversation, open its diff beside the chat. Browsing files,
  code search, notes and shells are out of scope for now. Delta formats it. It is an
  optional dependency that `orc login` installs, and my own Git pager wins.
- **Learning.** While an agent works, I can open a lesson beside it to understand the
  change well enough to decide about it. It is a chat with a skill from
  `contrib/learnharness`, so the CLI knows nothing about it. It teaches at once, with one
  quick guess per step and no quiz first. What I know is in one private file per project,
  outside the repository, because worktrees come and go.
- **Continuity.** Conversations should outlive individual agent processes.
  I should be able to replace an agent without losing the project's decisions.
  Keep basic guidance in `AGENTS.md`, longer decisions in repository Markdown
  and implementation history in Git. Let the harness retrieve relevant context.
- **Resources.** I control allocation. Keep usage graphs in a separate
  `orc usage` command. Its JSON output can feed other tools.

## Lifecycle and coordination

- Leaving the UI detaches. Idle agents can exit
  after the default hour. Reopen the same conversation using the harness's
  native resume support. Check interrupted work before retrying.
- Archiving a chat removes its worktree once everything is saved on its branch,
  merged or not. The branch and conversation stay, so the chat can be opened again.
- When switching harnesses, continue from saved code and a short written
  handoff. Keep the original session available. Private native transcripts
  stay with their harness.
- Use shared repository docs and concise, read-only `orc status` for awareness.
  I assign the work and manage dependencies. Merge conflicts go back to the chat
  that has them, and I merge again when they are sorted out.
  Worktrees see the docs at their own commit. They do not automatically see
  another agent's unmerged decisions.
- Open concern: independent changes can disagree about behavior even with
  a clean Git merge. For shared interfaces, agree on the contract first and
  test the changes together before accepting them.

Project-specific dashboards are outside Orc. No automatic coordination layer.
