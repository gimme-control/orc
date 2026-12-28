# Orc product decisions

Orc should let me delegate work in parallel and decide where to get involved.
I should be able to go from an agent's claim to the code, tests or discussion
behind it without having to find the right machine and checkout myself.

These decisions describe the intended experience. See [operations.md](operations.md)
for current behavior.

## How I work

- **Flat delegation.** Agents report directly to me. I set priorities and make
  tradeoffs. No management agents or recursive delegation by default.
- **Chat first.** I can discuss an idea, ask for implementation, leave and come
  back to the same conversation. Orcspace should let me do that without choosing
  between a job and a chat up front.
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
  the harness, model and local or remote machine. The harness manages execution,
  tool approvals and running tests.
- **Access.** Use my account on the selected machine, subject to the harness's
  permissions. Avoid a separate `orc-agent` account. Use Git worktrees to keep
  edits separate. Worktrees do not restrict access to other files or credentials.
- **Workspace navigation.** From a conversation, open its diff, browse and
  search code, edit Markdown or start a shell in the right checkout. Use existing
  terminal tools and SSH. Allow code or a document beside the chat.
- **Continuity.** Conversations should outlive individual agent processes.
  I should be able to replace an agent without losing the project's decisions.
  Keep basic guidance in `AGENTS.md`, longer decisions in repository Markdown
  and implementation history in Git. Let the harness retrieve relevant context.
- **Resources.** I control allocation. Keep usage graphs in a separate
  `orc usage` command. Its JSON output can feed other tools.

## Lifecycle and coordination

- Keep the existing lifecycle. Leaving the UI detaches. Idle agents can exit
  after the default hour. Reopen the same conversation using the harness's
  native resume support. Check interrupted work before retrying.
- When switching harnesses, continue from saved code and a short written
  handoff. Keep the original session available. Private native transcripts
  stay with their harness.
- Use shared repository docs and concise, read-only `orc status` for awareness.
  I assign the work, manage dependencies and resolve conflicts at merge time.
  Worktrees see the docs at their own commit. They do not automatically see
  another agent's unmerged decisions.
- Open concern: independent changes can disagree about behavior even with
  a clean Git merge. For shared interfaces, agree on the contract first and
  test the changes together before accepting them.

Project-specific dashboards are outside Orc. Revisit dedicated learning
functionality after the core workflow. No automatic coordination layer.
