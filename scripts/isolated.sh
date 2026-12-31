#!/usr/bin/env bash
# Run an agent as another user, orc-agent, on a private copy of this worktree. It never sees
# Orc's files, keys or tokens.
#   isolated.sh PROGRAM ARGS...
#   isolated.sh --save            bring its changes back to this worktree, whatever ended it
#   isolated.sh --snapshot        print a Git tree of its files as they are now, and change nothing
#
# The copy and the agent's conversation stay, so that the session can be opened again.
# maintenance.py removes a copy ORC_COPY_HOURS (default 72) after its last use, and only when
# everything in it is saved on a branch.
set -euo pipefail
umask 077
self=$(realpath "${BASH_SOURCE[0]}")

if [[ ${1:-} == --watch ]]; then # PID UNIT
  # Orc pauses and kills this script's process group, but cannot signal another
  # user's processes. Pass the same thing on to the agent's systemd units.
  frozen=
  while state=$(ps -o stat= -p "$2") && [[ $state != Z* ]]; do
    if [[ $state == T* && -z $frozen ]]; then
      sudo -n systemctl freeze "$3-*.service" && frozen=1
    elif [[ $state != T* && -n $frozen ]]; then
      sudo -n systemctl thaw "$3-*.service" && frozen=
    fi
    sleep 0.5
  done
  # Twice, in case a unit was just starting.
  for _ in 1 2; do
    [[ -z $frozen ]] || sudo -n systemctl thaw "$3-*.service" || true
    sudo -n systemctl stop "$3-*.service" || true
    sleep 1
  done
  exit 0
fi

memory_gib=2
agent_home=${ORC_AGENT_HOME:-/var/lib/orc-agent}
out=$(dirname "$PWD")
label=$(basename "$out")
[[ $label =~ ^orc-[0-9]+-[0-9]+-[0-9a-f]{20}$ ]] || { echo "This is not a worktree of Orc" >&2; exit 2; }
copy=$agent_home/jobs/$label
# Orc can merge into this worktree between two sessions. The copy must take that over first, or
# saving its older files would undo the merge. This file names the last commit that it has.
head=$(git rev-parse HEAD) merged=
if git rev-parse -q --verify 'HEAD^2' >/dev/null && [[ ! -s $out/copied || $(<"$out/copied") != "$head" ]]; then merged=1; fi

as_agent() { # UNIT DIRECTORY PROGRAM ARGS...
  local unit=$1 dir=$2 writable=$copy how=(--wait --pipe) terminal=${TERM:-xterm}
  shift 2
  # Give every step the same view of jobs, including Git clone and cleanup.
  # Only the agent itself needs to refresh its shared authentication files.
  if [[ $unit == *-run ]]; then
    writable=$agent_home
    if [[ -t 0 ]]; then
      [[ $terminal =~ ^[A-Za-z0-9._+-]{1,64}$ ]] || terminal=xterm
      how=(--pty --setenv=TERM="$terminal" --setenv=LANG=C.UTF-8)
    fi
  fi
  # ORC_UNIT is the worker's own unit. Its end must also end the agent.
  if [[ -n ${ORC_UNIT:-} ]]; then how+=(-p BindsTo="$ORC_UNIT" -p After="$ORC_UNIT"); fi
  sudo -n systemd-run --quiet --collect --unit="$unit" "${how[@]}" \
    --uid=orc-agent --gid=orc-agent --working-directory="$dir" \
    -p InaccessiblePaths=/var/tmp -p "TemporaryFileSystem=$agent_home/jobs:ro" -p "BindPaths=$copy" \
    -p "TemporaryFileSystem=/tmp:rw,nosuid,nodev,size=512M,mode=1777" \
    -p NoNewPrivileges=yes -p ProtectSystem=strict -p ProtectHome=yes \
    -p ReadWritePaths="$writable" -p UMask=0077 \
    -p CPUQuota=100% -p TasksMax=256 -p LimitFSIZE=512M -p PrivateDevices=yes \
    -p ProtectKernelTunables=yes -p ProtectControlGroups=yes -p RestrictSUIDSGID=yes \
    -p IPAddressDeny=169.254.169.254 -p MemoryMax="${memory_gib}G" -- "$@"
}

if [[ ${1:-} == --save ]]; then
  sudo -n -u orc-agent test -d "$copy/work" || exit 0 # it never started
  if [[ -n $merged && -s $out/copied ]]; then
    echo "The agent did not start after the merge. Its files are saved the next time." >&2
    exit 0
  fi
  for step in thaw stop; do sudo -n systemctl "$step" "orc-job-$label-*.service" || true; done
  # This worktree holds what was saved last, so only newer changes are left.
  saved=$(git rev-parse 'HEAD^{tree}')
  tree=$(as_agent "orc-save-$label-snap" "$copy/work" bash -c 'rm -f .git/index.lock; git add -A && git write-tree')
  [[ $tree =~ ^[0-9a-f]{40,64}$ ]] || { echo "invalid snapshot" >&2; exit 1; }
  as_agent "orc-save-$label-patch" "$copy/work" git diff --binary --no-color --no-ext-diff --no-textconv \
    --src-prefix=a/ --dst-prefix=b/ "$saved" "$tree" > "$out/patch"
  [[ ! -s $out/patch ]] || git apply --index --whitespace=nowarn "$out/patch"
  exit
fi

if [[ ${1:-} == --snapshot ]]; then
  tmp=$(mktemp -d "$out/snapshot.XXXXXX")
  trap 'rm -rf "$tmp"' EXIT
  saved=$(git rev-parse 'HEAD^{tree}')
  # The agent goes on meanwhile, so leave its index and objects alone.
  as_agent "orc-look-$label-$$" "$copy/work" bash -c '
    set -e
    index=$(git rev-parse --path-format=absolute --git-path index)
    objects=$(git rev-parse --path-format=absolute --git-path objects)
    tmp=$(mktemp -d); trap "rm -rf \"$tmp\"" EXIT
    mkdir "$tmp/objects"
    [[ ! -f $index ]] || cp "$index" "$tmp/index"
    export GIT_INDEX_FILE=$tmp/index GIT_OBJECT_DIRECTORY=$tmp/objects GIT_ALTERNATE_OBJECT_DIRECTORIES=$objects
    git add -A
    git diff --cached --binary --no-color --no-ext-diff --no-textconv --src-prefix=a/ --dst-prefix=b/ "$1" --
  ' _ "$saved" > "$tmp/patch"
  export GIT_INDEX_FILE=$tmp/index
  git read-tree HEAD
  [[ ! -s $tmp/patch ]] || git apply --cached --whitespace=nowarn "$tmp/patch"
  git write-tree
  exit
fi

unit=orc-job-$label-$$ # another one each time, so that a watcher never stops the next agent
env -u ORC_MAIL setsid bash "$self" --watch $$ "$unit" </dev/null >/dev/null 2>&1 &
hours=${ORC_COPY_HOURS:-72}
[[ $hours =~ ^[0-9]{1,5}$ ]] || { echo "ORC_COPY_HOURS must be whole hours" >&2; exit 2; }
# Make room first. A copy that cannot be checked stays, and never stops this job.
python3 "${self%/*}/maintenance.py" --home "$ORC_HOME" clean --copies "$hours" --apply </dev/null | grep '^removed' >&2 || true

branch=$(git symbolic-ref --short HEAD)
sudo -n -u orc-agent mkdir -p -m 700 -- "$copy"
git bundle create -q - "refs/heads/$branch" | as_agent "$unit-copy" "$copy" bash -c '
  set -e
  cat > .bundle
  if [[ -d work ]]; then # opened again, with its files as the agent left them
    cd work
    git fetch -q ../.bundle "$1"
    new=$(git rev-parse FETCH_HEAD)
    if [[ -n $2 ]] && ! git merge-base --is-ancestor "$new" HEAD; then
      git() { command git -c core.hooksPath=/dev/null -c commit.gpgsign=false -c user.name=orc -c user.email=orc@localhost "$@"; }
      rm -f .git/index.lock
      git add -A
      files=$(git commit-tree -p "$new^1" -m "Files of the last session" "$(git write-tree)")
      git reset -q --hard "$files"
      git merge -q --no-ff -m "Take over the merge" "$new" || { git add -A; git commit -qm "Take over the merge, with conflicts"; }
    fi
    cd ..
  else
    rm -rf new
    git clone -q -b "$1" .bundle new
    git -C new remote remove origin
    mv new work
  fi
  rm .bundle' _ "$branch" "$merged"
echo "$head" > "$out/copied"
started=$EPOCHSECONDS
as_agent "$unit-run" "$copy/work" "$@" || {
  rc=$?
  # --collect removes the unit. Match systemd's result for this invocation only.
  if event=$(sudo -n journalctl -q -b --no-pager -n 1 -o cat --since="@$started" \
      _PID=1 "UNIT=$unit-run.service" UNIT_RESULT=oom-kill 2>/dev/null) && [[ -n $event ]]; then
    printf '%s\n' "$memory_gib" > "$out/oom-gib"
  fi
  exit "$rc"
}
