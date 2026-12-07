#!/bin/sh
# Checks the plugin as it will arrive on a Linux machine, without a Claude login.
#
#   sh solution/tests/docker.sh
#
# It tests what is COMMITTED (git archive HEAD), not the working copy: the plugin is written on
# Windows, and a bind mount would show CRLF line endings and wrong file modes that a clone never has.
#
#   gate 1  python:3.8  unit checks and the hook flow tests, in a folder whose name has a space
#   gate 2  busybox     no Python and no git at all: every hook must exit 0 and stay silent,
#                       except SessionStart, which says once that the plugin is inactive
set -eu
cd "$(git rev-parse --show-toplevel)"
export MSYS_NO_PATHCONV=1

echo "== gate 1: Python 3.8 on Linux =="
git archive HEAD solution | docker run --rm -i -e LC_ALL=C python:3.8 sh -c '
  set -e
  mkdir "/p x" && tar -x -C "/p x" && cd "/p x"
  git config --global init.defaultBranch main
  python --version
  python -m compileall -q solution/nsit solution/hooks >/dev/null
  python solution/tests/test_units.py
  python solution/tests/test_flow.py
'

echo "== gate 2: no Python, no git =="
git archive HEAD solution | docker run --rm -i busybox sh -c '
  set -e
  mkdir "/p x" && tar -x -C "/p x" && cd "/p x"
  for ev in SessionStart UserPromptSubmit PreToolUse PostToolUse PostToolUseFailure Stop; do
    out=$(printf "{\"session_id\":\"s\",\"cwd\":\"/tmp\",\"prompt\":\"hi\"}" | sh solution/hooks/run.sh "$ev") || { echo "FAIL $ev exited non-zero"; exit 1; }
    if [ "$ev" = SessionStart ]; then
      case "$out" in *inactive*) ;; *) echo "FAIL SessionStart fallback missing"; exit 1 ;; esac
    elif [ -n "$out" ]; then
      echo "FAIL $ev printed: $out"; exit 1
    fi
  done
  echo "all events exit 0 without Python"
'
echo "both gates passed"
