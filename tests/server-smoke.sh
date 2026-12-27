#!/usr/bin/env bash
# One job through the real isolation, on a server that `orc login` has set up. It uses a
# throwaway project, and a program instead of an agent.
#   server-smoke.sh [ORC]
set -euo pipefail
umask 077
unset ORC_PROJECT ORC_CONNECT ORC_MAIL
root=$(cd "$(dirname "$0")/.." && pwd)
orc=$(realpath "${1:-$HOME/.local/bin/orc}")
base=$(mktemp -d "$HOME/.local/state/orc-smoke.XXXXXXXX")
echo "smoke directory $base"
export ORC_HOME=$base/state
git init -qb main "$base/repo"
cd "$base/repo"
git config user.name "Orc smoke"
git config user.email test@example.invalid
git commit --allow-empty -qm test
git clone -q --bare . "$base/origin.git"
git remote add origin "$base/origin.git"
"$orc" init smoke --local
cp -r "$root/scripts" "$base/"
cat > "$base/scripts/agents/smoke" <<EOF
job=(bash -ec 'test -z "\${ORC_MAIL:-}"; test ! -r $HOME/.ssh/authorized_keys; test ! -w ../..; cat >/dev/null; echo checked > smoke.txt; echo passed')
EOF
"$orc" run "server smoke"
unit=orc-smoke-$(basename "$base" | tr . -)
sudo -n systemd-run --quiet --wait --pipe --collect --unit="$unit" \
  --uid="$(id -un)" --working-directory="$PWD" \
  --setenv=ORC_HOME="$ORC_HOME" --setenv=ORC_UNIT="$unit.service" \
  --setenv=HOME="$HOME" --setenv=PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin" \
  "$orc" worker --agent smoke --drain --push --timeout 90 --save "bash $base/scripts/isolated.sh --save" \
  -- bash "$base/scripts/job.sh" bash "$base/scripts/isolated.sh"
"$orc" show 1
branch=$("$orc" --json show 1 | python3 -c 'import json,sys; x=json.load(sys.stdin)[0];assert x["status"]=="review" and x["memo"]=="passed" and "pushed" in x["detail"],x;print(x["branch"])')
test "$(git -C "$base/origin.git" show "$branch:smoke.txt")" = checked
test "$(git -C "$base/origin.git" log -1 --format=%B "$branch" | grep -c '^passed$')" = 1
test "$(git -C "$base/origin.git" rev-parse main)" = "$(git rev-parse main)"
echo "The server smoke passed"
