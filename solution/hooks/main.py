# Entry point for every hook. Started by run.sh as: python -I -B main.py <Event>
# It must never fail loudly: any error here would otherwise reach Claude Code as a hook failure.
# The real work is in the nsit package next to this folder.
import os
import sys


def _main():
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    if root not in sys.path:
        sys.path.insert(0, root)
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    from nsit import dispatch
    dispatch.run(event)


if __name__ == "__main__":
    try:
        _main()
    except BaseException:  # noqa: B902  (also SystemExit: the exit code is always 0)
        pass
    try:
        sys.stdout.flush()
    except Exception:
        pass
    os._exit(0)
