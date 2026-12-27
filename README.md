# orc

A git-inspired utility to orchestrate agents.

A session is an agent that works on a branch, on some machine. There are two kinds:

- A **job** gets a task, works alone and ends with a report.
- A **chat** is for you to talk in. It stays until you close it.

You read, ask questions, and merge what is good. You never wait for one agent before
starting the next.

```sh
orc login ubuntu@192.0.2.1           # your server, once per computer
orc init                             # once per project, like git init
orc run "Add tests for the parser"   # an agent starts on it
orc status                           # what needs you, what is running
orc show 12                          # read the report
orc diff 12                          # what it changed
orc merge 12                         # take it
orc chat "How does the parser work?" # or talk to one
```

## Commands

| Set up | |
| --- | --- |
| `orc login USER@SERVER` | Use a server |
| `orc init` | Use orc in this repository |

| Start | |
| --- | --- |
| `orc run PROMPT` | Give an agent a job |
| `orc chat` | Talk to an agent |
| `orc stop ID` | Stop it |
| `orc retry ID` | Run it again |

| Look | |
| --- | --- |
| `orc status`, or only `orc` | What needs you, what is running |
| `orc log` | All jobs |
| `orc show ID` | One job: its report, messages and runs |
| `orc diff ID` | What it changed |
| `orc watch ID` | What the agent says and does, from the start, then live |
| `orc attach ID` | Open a chat, or take over a job |

| Decide | |
| --- | --- |
| `orc reply ID TEXT` | Answer an agent, or ask a finished job for more |
| `orc merge ID` | Merge into your current branch and close the job |
| `orc close ID` | Finish without merging, or clear a failed job. The branch stays |

`orc help COMMAND` explains one command, and `orc help --all` lists the rest.

`run` and `chat` take `--agent NAME`, `--model NAME` and `--machine NAME`. `orc workers` shows
what there is. Without them orc uses the server and its first agent. Work starts from your
current commit, so commit your changes first. You do not have to push it anywhere. `merge`
works or changes nothing, and never pushes.

## Install

Linux or WSL, with CMake 3.20, GCC 11, SQLite 3.37 development files, git and tmux.

```sh
git clone https://github.com/gimme-control/orc
cd orc
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
cmake --install build --prefix ~/.local
```

## Set up

```sh
orc login ubuntu@192.0.2.1   # once per computer
cd my-project
orc init                     # once per project
```

`login` needs a server you can reach with `ssh` without a password, with sudo there. It
installs orc on it. Agents keep working while your laptop is off. After you upgrade orc,
run `orc login` with the same server again.

No server? Skip `login`. `orc init` then runs the agents you have on this computer. With a
server, `orc init --here` adds this computer as another machine.

More in [docs/operations.md](docs/operations.md).

## Any agent, any machine

orc knows no agent and no machine by name. An agent is [a small file](scripts/agents) that says
how to run it. Claude Code, Codex and OpenCode have one. Put your own in `~/.config/orc/agents`.
A machine is anything that runs `orc worker`.

## Mail and chats

[`contrib/orcmail`](contrib/orcmail) is an optional screen for all this: read reports, watch,
reply, merge and chat with one key each.

## How it works

- One SQLite database holds jobs, messages and output. Nothing is lost when an agent exits.
- An agent's report is the message of its commit, so it stays with the code.
- The server keeps a git repository for each project. `run` pushes your commit to it and
  `diff` and `merge` fetch from it. GitHub is not involved.
- A dropped connection does not stop a job.
- Every run has its own worktree and an `orc/...` branch. A stopped or failed job
  keeps its files.
- On the server, agents run as their own user without sudo or your keys. On your own
  computer they run with your permissions. Give jobs only to agents you trust.

## Test

```sh
ctest --test-dir build --output-on-failure
```

MIT licensed.
