#!/usr/bin/env bash
# Prepares the locked box in which the agent runs code (harness/sandbox.py) on
# an Ubuntu or Debian server. Safe to run again: it only does what is missing.
# Without it everything else works and the agent simply runs no code.
set -euo pipefail
home=/opt/fiberarticle-box
here="$(cd "$(dirname "$0")" && pwd)"
as_root() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi; }

# A small server gets room on disk to fall back on, so that a heavy job slows
# it down for a moment instead of ending the database or the website.
if [ "$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)" -lt 3500 ] \
  && [ "$(awk '/SwapTotal/{print $2}' /proc/meminfo)" = 0 ] && [ ! -e /swapfile ]; then
  as_root fallocate -l 3G /swapfile
  as_root chmod 600 /swapfile
  as_root mkswap -q /swapfile
  as_root swapon /swapfile
  echo '/swapfile none swap sw 0 0' | as_root tee -a /etc/fstab >/dev/null
fi

if ! command -v bwrap >/dev/null; then
  as_root apt-get update -qq
  as_root apt-get install -y -qq bubblewrap fonts-dejavu-core
fi
bwrap --help | grep -q -- --disable-userns || {
  echo "This bubblewrap is too old (0.8 or newer is needed), so no code will run."; exit 1; }

# Ubuntu 23.10 and newer stop programs from making boxes unless a profile allows it.
if [ "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null || echo 0)" = 1 ] \
  && [ ! -e /etc/apparmor.d/bwrap ]; then
  printf '%s\n' 'abi <abi/4.0>,' 'include <tunables/global>' \
    'profile bwrap /usr/bin/bwrap flags=(unconfined) {' '  userns,' '  include if exists <local/bwrap>' '}' \
    | as_root tee /etc/apparmor.d/bwrap >/dev/null
  as_root apparmor_parser -r /etc/apparmor.d/bwrap
fi

as_root mkdir -p "$home"
as_root chown "$(id -u):$(id -g)" "$home"

# Its own Python, with the libraries for data and figures. The interpreter must
# lie under /usr, the only system folder the box sees.
if ! cmp -s "$here/box-requirements.txt" "$home/installed.txt"; then
  python="$(readlink -f "$(command -v python3)")"
  case "$python" in /usr/*) ;; *) python=/usr/bin/python3 ;; esac
  rm -rf "$home/python"
  "$python" -m venv "$home/python"
  "$home/python/bin/pip" install -q --no-cache-dir -r "$here/box-requirements.txt"
  cp "$here/box-requirements.txt" "$home/installed.txt"
fi

version=v22.24.0
if [ "$("$home/node/bin/node" --version 2>/dev/null || true)" != "$version" ]; then
  case "$(uname -m)" in x86_64) arch=x64 ;; aarch64) arch=arm64 ;; *) echo "No Node for this machine"; exit 1 ;; esac
  file="node-$version-linux-$arch.tar.xz"
  cd "$(mktemp -d)"
  curl -fsSLO "https://nodejs.org/dist/$version/$file"
  curl -fsSL "https://nodejs.org/dist/$version/SHASUMS256.txt" | grep " $file\$" | sha256sum -c -
  rm -rf "$home/node"
  mkdir -p "$home/node"
  tar -xJf "$file" --strip-components=1 -C "$home/node"
fi
echo "The box is ready."
