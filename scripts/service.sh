#!/usr/bin/env bash
# Install a systemd user service that runs a project's jobs and chats on this computer.
# Usage: bash service.sh /absolute/repo project [SERVER]
set -euo pipefail
umask 077
source "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/common.sh"
die() { echo "Orc worker: $*" >&2; exit 1; }
repo=$(realpath "${1:?repository}")
project=${2:?project}
connect=${3:+--connect $3}
job=$scripts/job.sh
[[ -f $job && $job =~ ^/[a-zA-Z0-9_./-]+$ ]] || die "cannot run jobs with $job"
[[ $project =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$ && $connect =~ ^[a-zA-Z0-9_.@\ -]*$ ]] || die "invalid project or server"
[[ $repo != *$'\n'* && $HOME =~ ^/[a-zA-Z0-9_./-]+$ ]] || die "this path is not supported: $repo"
[[ $(git -C "$repo" config --local --get orc.project) == "$project" ]] || die "$repo is not registered as $project"
export PATH="$HOME/.local/bin:$HOME/.opencode/bin:/usr/local/bin:/usr/bin:/bin:/usr/lib/wsl/lib"
agents=$(installed_agents)
[[ -n $agents ]] || die "install an agent first. Orc knows: $(cd "$scripts/agents" && echo *)"
for prog in python3 systemctl orc tmux ${agents//,/ }; do
  command -v "$prog" >/dev/null || die "$prog is not installed"
done
tags=""
if command -v nvidia-smi >/dev/null && nvidia-smi -L 2>/dev/null | grep -q '^GPU '; then
  tags="--tags gpu,cuda"
fi
dir=$HOME/.config/systemd/user
unit=orc-worker-$project.service
mkdir -p "$dir"
cat > "$dir/$unit.new" <<EOF
[Unit]
Description=Orc worker for $project
StartLimitIntervalSec=0

[Service]
WorkingDirectory=${repo//%/%%}
Environment=PATH=$PATH
Environment=ORC_MIN_DISK_MIB=2048 ORC_MIN_FREE_MIB=1024
Environment=ORC_MAX_LOAD=$(nproc)
Environment=TERM=xterm-256color
UMask=0077
ExecStart=$HOME/.local/bin/orc worker --project $project $connect --name $(machine_name) --chats --agent $agents $tags --concurrency 3 --machine-slots 9 --gpu-slots 1 -- /usr/bin/env bash $job
Restart=always
RestartSec=10
TimeoutStopSec=60
KillMode=mixed

[Install]
WantedBy=default.target
EOF
mv "$dir/$unit.new" "$dir/$unit"
systemctl --user daemon-reload
systemctl --user enable --now "$unit"
