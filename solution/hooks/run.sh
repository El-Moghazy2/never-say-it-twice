#!/bin/sh
# Launcher for every hook of the never-say-it-twice plugin.
# Called as: sh "<plugin>/hooks/run.sh" <Event>   (hook input arrives as JSON on stdin)
#
# It finds a Python 3.8+, hands the event to main.py, and ALWAYS exits 0. A hook that exits 2 blocks
# the tool call or the prompt, so a broken launcher must never do that: every block this plugin makes
# is JSON printed by main.py.
#
# Finding Python is done once and remembered. A candidate is only trusted after it has actually run:
# on Windows "python3" can be a Store stub that prints a message, or even stalls for minutes, so
# there "python" is tried first and a candidate under WindowsApps is tried last.
ev="$1"
dir=$(cd "$(dirname "$0")" 2>/dev/null && pwd) || exit 0

works() {
  "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' </dev/null >/dev/null 2>&1
}

cache="${TMPDIR:-/tmp}/nsit-python-$(id -u 2>/dev/null || echo 0)"
py=""
if [ -f "$cache" ] && [ -O "$cache" ]; then
  read -r py < "$cache" 2>/dev/null || py=""
  [ -n "$py" ] && [ -x "$py" ] || py=""
fi

if [ -z "$py" ]; then
  case "$(uname -s 2>/dev/null)" in
    MINGW*|MSYS*|CYGWIN*) order="python python3" ;;
    *) order="python3 python" ;;
  esac
  later=""
  for name in $order; do
    cand=$(command -v "$name" 2>/dev/null) || continue
    case "$cand" in
      */WindowsApps/*) later="$later $cand"; continue ;;
    esac
    if works "$cand"; then py="$cand"; break; fi
  done
  if [ -z "$py" ]; then
    for cand in $later; do
      if works "$cand"; then py="$cand"; break; fi
    done
  fi
  [ -n "$py" ] && printf '%s\n' "$py" > "$cache" 2>/dev/null
fi

if [ -n "$py" ]; then
  # -I: ignore PYTHON* variables and the user's site folder. -B: write no __pycache__ into the plugin.
  "$py" -I -B "$dir/main.py" "$ev"
  exit 0
fi

# No usable Python on this machine. The CLAUDE.md lines and .claude/rules files this plugin wrote
# earlier still load by themselves; tell Claude once per session that nothing new will be recorded.
if [ "$ev" = "SessionStart" ] && [ -f "$dir/no-python.txt" ]; then
  cat "$dir/no-python.txt"
fi
exit 0
