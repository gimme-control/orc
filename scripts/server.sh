#!/usr/bin/env bash
# Prepare this server for orc. `orc login` runs it over SSH, and it is safe to run again.
# With a source folder it builds and installs that version first.
set -euo pipefail
umask 077
source "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/common.sh"
source=${1:-}
die() { echo "$*" >&2; exit 1; }
sudo -n true 2>/dev/null || die "Your user on the server needs sudo without a password."

if [[ -n $source ]]; then
  need=0
  for tool in cmake g++ git tmux python3; do command -v "$tool" >/dev/null || need=1; done
  [[ -e /usr/include/sqlite3.h ]] || need=1
  if (( need )); then
    sudo -n apt-get update -q >/dev/null || true
    sudo -n apt-get install -y -q cmake g++ libsqlite3-dev git tmux python3 >/dev/null ||
      die "Install cmake, g++, git, tmux, python3 and the SQLite development files on the server, then try again."
  fi
  log=$source/build.log
  { cmake -S "$source" -B "$source/build" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF &&
    cmake --build "$source/build" && cmake --install "$source/build" --prefix "$source/new"; } >"$log" 2>&1 </dev/null ||
    { tail -20 "$log" >&2; die "Building orc on the server failed."; }
  # Swap whole files, so that jobs already running keep the version they started with.
  mkdir -p "$HOME/.local/bin" "$HOME/.local/share"
  rm -rf "$HOME/.local/share/orc.old"
  cp -r "$source/new/share/orc" "$HOME/.local/share/orc.new"
  [[ ! -e $HOME/.local/share/orc ]] || mv "$HOME/.local/share/orc" "$HOME/.local/share/orc.old"
  mv "$HOME/.local/share/orc.new" "$HOME/.local/share/orc"
  rm -rf "$HOME/.local/share/orc.old"
  install -m755 "$source/new/bin/orc" "$HOME/.local/bin/orc.new"
  mv "$HOME/.local/bin/orc.new" "$HOME/.local/bin/orc"
fi

bash "$scripts/delta.sh" </dev/null

# The worker uses the login account and that account's installed harnesses.
mkdir -p "$HOME/.local/state/orc/capacity"
export PATH="$HOME/.local/bin:$HOME/.opencode/bin:/usr/local/bin:/usr/bin:/bin"
found=$(installed_agents)
for agent in ${found//,/ }; do
  prompt='' session='' model=() isolated=0 credentials='' login=''
  source "$(agent_file "$agent")"
  [[ -z $credentials || -s $HOME/$credentials ]] ||
    echo "Sign in $agent on the server once:  ssh -t @SERVER@ $login"
done
[[ -n $found ]] || echo "Install an agent on the server for your account. Orc knows: $(cd "$scripts/agents" && echo *)"
