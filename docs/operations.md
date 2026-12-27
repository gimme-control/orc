# Operating orc

How to run agents on more machines, connect apps, and look after the data.
Daily use is in the [README](../README.md).

## The server

```sh
orc login ubuntu@192.0.2.1   # once per computer
orc init                     # once per project, in its folder
```

`login` checks that `ssh ubuntu@192.0.2.1` works without a password, builds this version of
orc there and creates the user `orc-agent` that agents run as. It needs Ubuntu or Debian
and sudo without a password. When an agent on the server is not signed in, it prints the command
that does it.

`init` names the project after its folder, or use `orc init NAME`. On the server it makes
`~/.local/state/orc-projects/NAME` with a git repository, the queue, a worker, daily
backups and weekly cleanup. Run it again at any time, and in every other clone. Two
different repositories cannot share a name.

* Upgrade: install the new orc on your computer, then repeat `orc login` with the same server.
* New server address: `orc login` with the new address moves all your projects to it.
* `orc init --here` also installs a service on this computer, which runs the agents it has, up to three jobs at once. Jobs for it wait while the computer is off. Run it again after an upgrade.
* `orc init --local` ignores the server and runs jobs here.
* The login is your own SSH access, and orc uses it for everything. Anyone who can run orc as you can use that server as you.

A machine is called what `hostname -s` says. Write another name to `~/.local/state/orc/name`
before `orc init` to change that. A worker offers the agents that are installed. Set
`ORC_AGENTS=one,two` to choose them, first the one that jobs get when they name none.

How a job runs on the server:

* Each `run`, `retry` or opened chat makes systemd start a worker, which exits when nothing is left. At most two jobs run at once, and chats take no slot. A timer picks up queued jobs every minute, which covers reboots. A job that was running during a reboot ends as stopped or lost and needs `retry`.
* It starts from the commit you are on, or `--base COMMIT`. `run` pushes that commit to the project's repository on the server.
* The agent runs as `orc-agent` on a private copy of the repository, without access to the orc database, keys or tokens. Up to the last 60,000 bytes of its final message become the report, which is also the commit message. Orc takes over its changes as a patch and pushes them to the job's own `orc/*` branch there, never forced. If the push fails, the job says so and keeps the work.
* The agent can't use orc there, so no `block` or `reply`.
* A copy stays 72 hours after its last use, or `ORC_COPY_HOURS`. Set it with a systemd drop-in for the worker unit. The next job then removes the copy with the same checks as `maintenance.py clean`: its files must equal a commit on the job's branch, and it must hold no other commits, stashes, nested repositories or ignored files that are not caches. Otherwise it stays, whatever its age.

On your own computer jobs run unattended too, but as you and with your agent's own settings.
What an agent would ask is refused.

## Chats, and opening a job

```bash
orc chat                    # start one on the server
orc chat --machine desk     # or on another machine
orc attach 42               # open it again, or take over a job
orc close 42                # finish with it
```

* Ctrl-b then d leaves the agent running. `orc watch ID` only looks.
* When you leave the agent itself, its changes are saved to the `orc/*` branch and the chat is `idle`. `attach` goes on with the same conversation and the same files.
* An agent nobody talks to ends after an hour and is saved the same way. A chat takes no slot, has no deadline and never merges by itself. If its machine restarts, open it again.
* `merge` takes what a chat has saved so far and leaves it open.
* A chat on the server opens from every computer with that server and project. One on another machine opens there, or from elsewhere with `ORC_ATTACH=desk=SSH_ALIAS`. That needs inbound SSH to the account that runs the worker.
* Orc does not record what a chat shows. The agent keeps the conversation.
* `attach` on a running job asks first, stops the unattended run, then opens its conversation with the same files and restrictions. An ended job opens directly. What you change is saved to its branch when you leave. If saving fails, orc says why and the files stay where they are.
* `orc chat --json` only queues it and returns the ID.

## Workers of your own

Your agent needs one small file, and then runs everywhere the others do. Name it like its program,
put it in `~/.config/orc/agents` and run `orc init --here` again. [agents/claude](../scripts/agents/claude)
explains the variables:

```sh
job=(my-agent run --session "$session" "${model[@]}")
chat=(my-agent chat --session "$session" "${model[@]}" ${prompt:+"$prompt"})
```

A worker can also run any other program. Start one in a project's folder.

```sh
orc worker --name gpu --tags gpu,cuda --agent sim -- python3 experiment.py '{prompt}'
orc run --agent sim --requires gpu "Run five seeds"
```

Add `--connect ubuntu@192.0.2.1` to take jobs from the server's queue. The worker's clone
needs the job's commit.

Workers ask every two seconds for the oldest compatible job matching project, agent and every required tag. A job without an agent goes to the first worker that is free. `--once` polls once per slot and waits for claimed jobs. A successful worker command can report a failed job, see `orc show`. Arguments after `--` go directly to the program. An entire `{prompt}` argument is replaced literally. Use `orc run -- '--json'` for text resembling options. Never use prompt text as program source.

With `--chats` the program also opens sessions for a person. It gets a terminal, `ORC_CHAT=1`, and
`ORC_RESUME=1` when the session is opened again.

Keep `ORC_HOME`, by default `~/.local/state/orc`, on local Linux storage and outside all repositories.

## Commands inside a job

Orc gives a job `ORC_BIN`, `ORC_ID`, `ORC_RUN`, `ORC_PROJECT` and `ORC_PROMPT`. Keep `ORC_MAIL` private, it is the job's own access.

```sh
"$ORC_BIN" show
"$ORC_BIN" reply "I reproduced the issue"
"$ORC_BIN" log
"$ORC_BIN" show 2
"$ORC_BIN" reply 2 "Evidence from my run"
"$ORC_BIN" memo "Conclusion, evidence, next step and open question"
"$ORC_BIN" block "May I change the public interface?"
```

`orc run --private` hides a job from the others, and them from it. Only humans can hand out jobs or read across projects. A job has one current report. Earlier questions and answers stay in its messages. A retry starts without a report. Without one, `show` has the result of the run.

`block` waits until a human replies, so use it before an action that matters, and stop if it fails. A human can also pause a job:

```sh
orc block 3 "Hold off on editing the public interface"
orc reply 3 "Keep the current interface and proceed"
```

The worker checks for decisions every second locally and every four seconds over SSH, and stops the job's process group until the answer comes. That is not instant, and does not stop other machines or services the job uses. Restrict permissions for irreversible actions separately. If the process has ended, `reply` starts a new job.

### Transport

Worker slots reuse an ordered SSH session across claims, uploads and results. A separate monitor connection handles heartbeats for long runs. Log records carry up to 128 KiB of raw output each. Each exchange has a 25-second deadline. A timeout, malformed reply or disconnect closes the stream. A fresh request opens a new session. Orc never repeats a claim, assignment or message after losing its acknowledgment. Heartbeats, log chunks and results are safe to repeat, so workers do.

A lost connection does not stop a running job. The agent keeps working while its worker tries to reconnect every few seconds, for as long as it takes. A new job waits for the connection before its agent starts. After 60 seconds without contact the coordinator shows the job as `lost`. When the worker comes back, the same attempt continues, including an open question or a stop that was requested meanwhile. A job that ends during an outage commits its work first, keeps its result in `runs/SESSION/result`, and delivers it when the connection returns, or after the worker restarts. `stop ID` on a lost job gives up on it, and `retry ID` replaces it: the old agent then stops as soon as its worker reconnects, and its work stays on its own branch. If the connection drops at the moment a job is claimed, the job is not started and shows as `lost` until you retry it.

Commands you type share one connection to the server. ssh keeps it open for half a minute after the last one, with its socket in ORC_HOME, and the next command within that time skips the login. Workers, chats and commands inside a job do not use it. If the network drops while it is open, the next command can wait up to ten seconds or fail once.

Data commands accept `--json` and emit arrays of objects with string values. Empty strings represent missing values. Diagnostics go to stderr and command errors return nonzero. Text fields are limited to 64 KiB. Piped logs stream raw bytes, and `--json` logs carry hex chunks, ordered by log ID. The coordinator checks contiguous 64-bit byte offsets and rejects conflicting duplicates. Treat output as untrusted terminal data. Keep secrets out of prompts, output and terminal sessions.

## Results and recovery

* Each attempt creates a unique branch and `$ORC_HOME/runs/SESSION/work` on the worker. The adjacent output and check files hold process and check logs. A successful command snapshots all nonignored changes in this initially clean worktree, including new files. Keep unrelated files, generated artifacts and secrets elsewhere. Failures retain the worktree. Use `show ID` and `watch ID --run RUN` for history.
* Only enable `--auto-merge --check PROGRAM --check-arg ARG` on an explicitly authorized local worker. Repeat --check-arg as needed. Use a dedicated, exclusively managed target checkout. Orc checks the candidate in its worktree, verifies cleanliness and commit identities, renews the lease and allows only a fast-forward from the pinned base. A missing or failed check, conflict, changed candidate or moved target leaves work for review. Consider deployment triggers before enabling integration. Orc never deploys, and pushes only `orc/*` branches from workers started with `--push`.
* For a remote result, inspect the branch on the worker. For example, use `git bundle create /tmp/result.bundle refs/heads/BRANCH`, transfer securely and run `git fetch /path/to/result.bundle refs/heads/BRANCH` in the target clone. Inspect FETCH_HEAD and test the exact intended result. Uncommitted work and ignored artifacts need separate transfer. After human review or manual integration, record the decision with `close ID TEXT`.
* Stop requests end the supervised process group or dedicated tmux server. When a job of an `orc init --here` service stops or finishes, everything else it started ends too, such as a server left in the background. SIGINT and SIGTERM stop the worker. A crash can leave execution ambiguous. Leases expire after 60 seconds of coordinator time, reflected on the next request. A lost job whose worker is still alive resumes by itself, see Transport. Otherwise inspect the owning machine, logs, checkout and refs before `retry ID`. For an orphaned terminal verify the exact session with `tmux -L SESSION list-sessions` before joining or stopping it manually. Retry retains the base policy, thread and run history. There is no automatic replay. Git and SQLite cannot commit atomically, so verify the actual target after an interruption during integration.
* Check storage and archive completed work using the maintenance tool.

## Desktop apps (MCP)

`mcp/server.py` lets Claude, ChatGPT or any other MCP client use Orc over stdio. It is installed as `~/.local/share/orc/mcp/server.py` and needs only Python 3.9+ and offers run, log, show, watch, reply, stop, workers, status, doctor, retry and close, and with `--registered` projects. There is no shell tool. Output is cut to its last 3000 characters by default, stripped of control characters and marked as untrusted.

Use only mutually trusted jobs. Same-user processes may still reach files outside their checkout. Use separate identities for projects with different trust requirements. The private flag filters mailbox visibility only.

### Generic Orc plugin

Build it with `python3 scripts/package-mcp.py` and import `orc.zip` in the desktop plugin manager.
The package uses your default WSL user and distro.
Ask Orc to list projects, then specify the project for each operation, for example
"Show workers for my-app" or "List jobs for my-app".

The server discovers names from the local project table and saved routes on each
call. A saved remote route takes priority over a local project of the same name.
No repository path or account name is bundled. If the same project exists here and on the
server, use the CLI with --local for its local history. Each `orc init` records the
current checkout. A missing or mismatched checkout prevents assignment. Rebuild with
`python3 scripts/package-mcp.py`
after adapter changes. Adding a project does not require rebuilding the plugin.

For manually configured clients replace Ubuntu and the server path below.

Claude desktop, in claude_desktop_config.json:

```json
{
  "mcpServers": {
    "orc": {
      "command": "C:\\Windows\\System32\\wsl.exe",
      "args": ["-d", "Ubuntu", "--exec", "python3", "/home/YOU/.local/share/orc/mcp/server.py", "--registered"]
    }
  }
}
```

For the Codex client on Windows, in `%USERPROFILE%\.codex\config.toml`:

```toml
[mcp_servers.orc]
command = 'C:\Windows\System32\wsl.exe'
args = ["-d", "Ubuntu", "--exec", "python3", "/home/YOU/.local/share/orc/mcp/server.py", "--registered"]
```

For single-project installations use `--repo /path/to/repo` instead of
`--registered`. Only that mode supports `--connect USER@SERVER`.
Tool input cannot select arbitrary paths or hosts.

## Deployment and recovery

Back up the coordinator and drain v2 workers. The first v3 connection migrates
the database transactionally, preserving hexadecimal logs. New chunks use binary
storage. Old binaries cannot open v3. Verify the
upgrade with `orc doctor`.
For rollback, quiesce workers and use the previous binary with a restored backup.
Reconcile refs, tasks and orphaned processes before resuming. Run
`orc init` again to restore services.

```sh
python3 scripts/maintenance.py storage
python3 scripts/maintenance.py backup "$HOME/orc-before.sqlite3"
python3 scripts/maintenance.py --home "$HOME/orc-restore" restore "$HOME/orc-before.sqlite3"
bash scripts/backup-timer.sh
# Optional weekly cleanup on the coordinator after 30 days
bash scripts/backup-timer.sh --archive
python3 scripts/maintenance.py gc --days 30 --worktrees
python3 scripts/maintenance.py gc --days 30 --worktrees --archive "$HOME/old-runs.sqlite3"
```

Restore requires a fresh directory and expires old leases. Never run a restored
queue alongside production. The timer keeps 14 daily snapshots on the same host.
Keep a separate off-host copy for disaster recovery. GC previews completed runs.
Adding --archive takes a verified database backup before discarding eligible log
rows. With --worktrees it also runs `clean`, which removes finished checkouts with
nothing unsaved and branches already merged into the default branch. Jobs in review
stay. Weekly archives are kept in ~/.local/state/orc-archives until an operator moves
them to longer-term storage. Backup and archive timers belong on the coordinator
only. `orc doctor` shows the age of the last backup.

`orc init --here`, or `orc init` without a server, installs one service per
project on this computer. The services share nine reservations in ORC_HOME. --gpu-slots controls jobs tagged gpu or cuda. NVIDIA detection occurs
at installation. Check CUDA dependencies separately. Configure ORC_MIN_FREE_MIB,
ORC_MIN_DISK_MIB, ORC_MAX_LOAD and ORC_JOB_TIMEOUT per machine. Zero disables a
limit. The heartbeat monitor checks deadlines including pauses. Supervised Git
commands also stop on cancellation.

When an agent's usage limit ends a job, that agent's other jobs stay queued on that
worker until the limit ends. A failed login holds them for an hour and a rate limit
for a minute. `orc show` says why, and `orc workers` which agents are held. Other
agents go on. Chats still open, and `orc retry` on the failed job runs it at once: if
it works, the rest follow. The failed job itself always needs that retry.

Jobs on your own computer have no default deadline. The server gives them two hours, with limits
on memory, CPU, tasks, temporary storage and individual files. Total checkout
size remains subject to available disk.

Uploaded logs mask Orc run and mailbox credentials. Protect local raw output and
other credentials printed by applications. The server masks sibling job directories
during copy, execution, patch generation and cleanup. Only the provider phase
requests write access to the shared account home. Provider configuration and
credentials can still persist across runs on that account.

## Storage

Run from `~/.local/share/orc`. Set `ORC_HOME`
to the specific project's state directory before maintenance. For example, on
the server a project uses `~/.local/state/orc-projects/my-app/state`. Your computer has
its own files. Its local database does not contain the remote queue.

Finished checkouts take the most space. `clean` lists the ones that can go, on any
machine, and removes them with `--apply`.

```bash
python3 scripts/maintenance.py clean
python3 scripts/maintenance.py clean --days 7 --apply
```

It keeps active jobs, jobs waiting for your review, uncommitted files, ignored files
that are not caches, commits that are on no branch, and branches that are not merged
into the default branch. It says why it kept each one. It does not recognise squash
merges, so those branches stay.

```bash
python3 scripts/maintenance.py storage
python3 scripts/maintenance.py gc --days 30 --worktrees --outputs
python3 scripts/maintenance.py gc --days 30 --unresolved-logs
```

These are reports. Storage shows database log bytes, run IDs, worker files and
unmatched worker directories by session. Compare the session labels with the
coordinator's `show` output. File sizes are logical bytes and exclude symlink
targets. GC reports eligible records without deleting them until you pass
`--archive /new/path.sqlite3` or `--archive-dir /path`. Archive files contain
private project data. Keep them outside the checkout with restricted access.

The completed-run policy also runs `clean` and removes byte-identical copies
of verified, archived log output. Edited or redacted copies are retained.
`--unresolved-logs` includes old inactive failed, stopped, lost and review logs
in the database archive. It does not remove unresolved checkouts or their files.
The scheduled policy omits this flag.

For a worker, `--log-bytes 16777216` or `ORC_LOG_BYTES=16777216` keeps the first
16 MiB of combined output plus a truncation marker. Additional output is drained
so the child can finish. This applies separately to the main command and check.
Zero disables the limit. A cap can hide later diagnostics. This is not a quota
on worktrees, patches, bundles, provider caches or output created by job code.

## Trust boundary

Run only trusted harnesses, repositories, hooks and checks under the worker account. The coordinator validates distinct live mailbox and lease credentials. The child receives mailbox access and no lease credential. A same-user process can still remove environment restrictions, read files, access SSH identities, edit shared Git metadata or escape a process group. Use separate OS accounts or containers with restricted mounts, keys and network access for untrusted code. Keep coordinator files, worker credentials, merge and deployment rights outside such environments. Worktrees isolate edits and provide no security boundary.
