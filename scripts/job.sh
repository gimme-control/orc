#!/usr/bin/env bash
# One session of an agent. Orc runs this in the session's worktree: a job that works alone,
# or with ORC_CHAT=1 a terminal for a person. agents/NAME says how to run each agent.
#   job.sh [PREFIX...]   PREFIX goes in front of the agent's command, such as: bash isolated.sh
# Without one the agent runs as you, with its usual settings.
set -euo pipefail
source "$(dirname "$(realpath "${BASH_SOURCE[0]}")")/common.sh"
out=${ORC_RUN_DIR:-$(dirname "$PWD")} # a chat can also be in the project folder itself
isolated=$# prompt=$ORC_PROMPT model=() session=
if [[ -n ${ORC_MODEL:-} ]]; then model=(--model "$ORC_MODEL"); fi
if [[ -s $out/session ]]; then session=$(<"$out/session"); fi
if [[ ${ORC_CHAT:-0} != 1 ]]; then prompt+="

---
You are running unattended in your own Git checkout. Read AGENTS.md and relevant
repository docs. For concurrent work, check orc status for shared assignments if
available. If a shared interface or decision needs clarification, flag it in your
report. Document lasting project decisions when relevant. Nobody is watching for
approval requests. If something is refused, do not work around it, say so. Orc
commits your file changes when you exit, so do not commit or push. Your final message is
your report, and goes into that commit: plain text, what you did, the evidence, and any
open question."; fi
file=$(agent_file "$ORC_AGENT")
busy='' ready='' topic='' # see agents/claude
source "$file"
if [[ ${ORC_CHAT:-0} == 1 ]]; then printf '%s\n' "$busy" "$ready" "$topic" > "$out/title"; fi
printf %s "$session" > "$out/session" # before the start, so that a stopped job can be opened too
if [[ ${ORC_CHAT:-0} == 1 ]]; then exec "$@" "${chat[@]}"; fi
exec python3 "$scripts/agent-log.py" "$out" "$@" "${job[@]}" <<<"$prompt"
