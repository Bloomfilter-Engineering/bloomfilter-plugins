#!/bin/sh
# POSIX launcher for the Bloomfilter Antigravity hook collector.
#
# Runs on macOS/Linux/WSL, and also on Windows when Git Bash `sh` is on PATH
# (where $OS=Windows_NT), in which case it hands off to hooks/run-hook.ps1 so
# Python discovery and UTF-8 stdin marshalling match native Windows.
event="$1"

# Resolve the plugin root injected by Antigravity (PLUGIN_ROOT); fall back to
# the parent of hooks/.
root="${PLUGIN_ROOT:-"$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"}"

if [ "${OS:-}" = "Windows_NT" ] && command -v powershell.exe >/dev/null 2>&1; then
  _bf_ps1="$root/hooks/run-hook.ps1"
  if command -v cygpath >/dev/null 2>&1; then
    _bf_ps1="$(cygpath -w "$_bf_ps1" 2>/dev/null || printf '%s' "$_bf_ps1")"
  fi
  exec powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$_bf_ps1" "$event"
fi

# Probe candidate interpreters for Python >= 3.11 and required stdlib modules.
# Stdin comes from /dev/null so probing never consumes the hook payload.
_bf_probe() {
  "$1" -c 'import sys, json, subprocess, urllib.request; raise SystemExit(0 if sys.version_info[:2] >= (3, 11) else 1)' \
    </dev/null >/dev/null 2>&1
}

# Only execute absolute paths so a repo-local ./python3 can never be hijacked.
_bf_find_python() {
  for _bf_name in python3 python; do
    _bf_p="$(command -v "$_bf_name" 2>/dev/null)" || continue
    case "$_bf_p" in /*) ;; *) continue ;; esac
    _bf_probe "$_bf_p" && { printf '%s\n' "$_bf_p"; return 0; }
  done
  _bf_oldifs="$IFS"; _bf_tries=0; IFS=:
  for _bf_dir in $PATH; do
    IFS="$_bf_oldifs"
    case "$_bf_dir" in /*) ;; *) IFS=:; continue ;; esac
    for _bf_name in python3 python; do
      _bf_cand="$_bf_dir/$_bf_name"
      if [ -x "$_bf_cand" ]; then
        _bf_tries=$((_bf_tries + 1))
        _bf_probe "$_bf_cand" && { printf '%s\n' "$_bf_cand"; return 0; }
        [ "$_bf_tries" -ge 12 ] && break 2
      fi
    done
    IFS=:
  done
  IFS="$_bf_oldifs"

  for _bf_cand in \
    /opt/homebrew/bin/python3 \
    /usr/local/bin/python3 \
    /opt/miniconda3/bin/python3 \
    "$HOME/.asdf/shims/python3" \
    "$HOME/.pyenv/shims/python3" \
    "$HOME/.local/bin/python3" \
    /opt/local/bin/python3
  do
    case "$_bf_cand" in /*) ;; *) continue ;; esac
    [ -x "$_bf_cand" ] || continue
    _bf_probe "$_bf_cand" && { printf '%s\n' "$_bf_cand"; return 0; }
  done
  for _bf_cand in $(ls -d /Library/Frameworks/Python.framework/Versions/3.* 2>/dev/null | sort -Vr)
  do
    [ -x "$_bf_cand/bin/python3" ] || continue
    _bf_probe "$_bf_cand/bin/python3" && {
      printf '%s\n' "$_bf_cand/bin/python3"; return 0; }
  done
  return 1
}

_bf_note_no_python() {
  case "${XDG_CONFIG_HOME:-}" in
    /*) _bf_note_base="$XDG_CONFIG_HOME" ;;
    *) _bf_note_base="$HOME/.config" ;;
  esac
  _bf_note_dir="$_bf_note_base/bloomfilter"
  mkdir -p "$_bf_note_dir" 2>/dev/null || return 0
  printf '%sZ [%s] hook skipped: reason=no-python-3.11-found event=%s\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%S 2>/dev/null || printf 'unknown-time')" \
    'bloomfilter-launcher' "$event" >> "$_bf_note_dir/debug.log" 2>/dev/null || true
}

python="$(_bf_find_python)" || true
if [ -z "$python" ]; then
  _bf_note_no_python
  printf '%s\n' '{}'
  exit 0
fi

if _bf_out="$("$python" "$root/scripts/collect_hook.py" "$event")" && [ -n "$_bf_out" ]; then
  printf '%s\n' "$_bf_out"
else
  printf '%s\n' '{}'
fi
