#!/usr/bin/env bash
# Install delta, which formats diffs, for this account. Keeps a delta that is already there.
# `orc login` runs it on your computer and on the server. Orc works without it.
set -euo pipefail
version=0.25.0
skip() { echo "Diffs stay plain on $(hostname): $*" >&2; exit 0; }
export PATH="$HOME/.local/bin:$PATH"
! command -v delta >/dev/null || exit 0

case $(uname -s)-$(uname -m) in
  Linux-x86_64) build=x86_64-unknown-linux-musl sum=40a419159a6edcc8f8e23cdb68c7cbc6bb3648410e3d0261f680894ce57e9960 ;;
  Linux-aarch64) build=aarch64-unknown-linux-gnu sum=116f1fc17f8eb68a41c2fb80222b6a5ff6c864403b224b7da71eb98264df6db8 ;;
  *) skip "there is no delta build for this machine." ;;
esac
command -v curl >/dev/null || skip "installing delta needs curl."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
name=delta-$version-$build
curl -fsSL --connect-timeout 10 --max-time 120 -o "$tmp/delta.tar.gz" \
  "https://github.com/dandavison/delta/releases/download/$version/$name.tar.gz" || skip "delta could not be downloaded."
echo "$sum  $tmp/delta.tar.gz" | sha256sum -c --status || skip "the delta download has the wrong checksum."
tar -xzf "$tmp/delta.tar.gz" -C "$tmp" "$name/delta" || skip "delta could not be unpacked."
"$tmp/$name/delta" --version >/dev/null 2>&1 || skip "delta does not run here."
{ mkdir -p "$HOME/.local/bin" && install -m755 "$tmp/$name/delta" "$HOME/.local/bin/delta"; } || skip "delta could not be saved."
echo "Installed delta $version on $(hostname) for diffs."
