# Shared by the scripts that start agents.
scripts=$(dirname "$(realpath "${BASH_SOURCE[0]}")")

# An agent is a file named like its program, which says how to run it. See agents/claude.
# Your own go in ~/.config/orc/agents, and win over the ones here.
agent_file() {
  local file
  for file in "$HOME/.config/orc/agents/$1" "$scripts/agents/$1"; do
    if [[ $1 != */* && -f $file ]]; then echo "$file"; return; fi
  done
  echo "Unknown agent $1" >&2
  return 2
}

# The ones installed here, or those named in ORC_AGENTS, with commas between them.
installed_agents() {
  local file name found=()
  read -ra found <<<"${ORC_AGENTS:-}"
  if (( ! ${#found[@]} )); then
    for file in "$scripts"/agents/* "$HOME"/.config/orc/agents/*; do
      name=${file##*/}
      if [[ " ${found[*]} " != *" $name "* ]] && command -v "$name" >/dev/null; then found+=("$name"); fi
    done
  fi
  (IFS=,; echo "${found[*]}")
}

# What this computer is called in orc.
machine_name() { cat "$HOME/.local/state/orc/name" 2>/dev/null || hostname -s; }
