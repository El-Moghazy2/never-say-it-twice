#!/bin/sh
# Launcher for every hook of the never-say-it-twice plugin.
# Called as: sh "<plugin>/hooks/run.sh" <Event>   (hook input arrives as JSON on stdin)
#
# It finds a Python 3.8+ by running it (on Windows "python3" can be a stub that only prints a message),
# hands the event to main.py, and ALWAYS exits 0. A hook that exits 2 blocks the tool call or the prompt,
# so a broken launcher must never do that: every block this plugin makes is JSON printed by main.py.
ev="$1"
dir=$(cd "$(dirname "$0")" 2>/dev/null && pwd) || exit 0

for py in python3 python; do
  if command -v "$py" >/dev/null 2>&1 &&
     "$py" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' </dev/null >/dev/null 2>&1; then
    # -I: ignore PYTHON* variables and the user's site folder. -B: write no __pycache__ into the plugin.
    "$py" -I -B "$dir/main.py" "$ev"
    exit 0
  fi
done

# No usable Python on this machine. The CLAUDE.md lines and .claude/rules files this plugin wrote
# earlier still load by themselves; tell Claude once per session that nothing new will be recorded.
if [ "$ev" = "SessionStart" ] && [ -f "$dir/no-python.txt" ]; then
  cat "$dir/no-python.txt"
fi
exit 0
