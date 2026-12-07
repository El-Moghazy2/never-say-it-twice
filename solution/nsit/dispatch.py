"""Routes one hook event to its handler. Called by hooks/main.py; never raises."""
from __future__ import annotations

import os

from . import util


def run(event):
    data = util.read_input()
    if not event:
        event = str(data.get("hook_event_name") or "")
    try:
        if os.environ.get("NSIT_DEBUG"):
            util.debug("event %s tool=%s" % (event, data.get("tool_name") or ""))
        handler = _HANDLERS.get(event)
        if handler:
            handler(data)
    except Exception as exc:  # fail open: a broken hook must never block Claude
        util.debug("error in %s: %s line %s" % (event, type(exc).__name__, getattr(exc.__traceback__, "tb_lineno", "?")))


def _session_start(data):
    from . import engine
    engine.session_start(data)


def _user_prompt(data):
    from . import engine
    engine.user_prompt(data)


def _stop(data):
    from . import engine
    engine.stop(data)


def _pre_tool(data):
    from . import tools
    tools.pre_tool(data)


def _post_tool(data):
    from . import tools
    tools.post_tool(data)


def _post_fail(data):
    from . import tools
    tools.post_fail(data)


_HANDLERS = {
    "SessionStart": _session_start,
    "UserPromptSubmit": _user_prompt,
    "PreToolUse": _pre_tool,
    "PostToolUse": _post_tool,
    "PostToolUseFailure": _post_fail,
    "Stop": _stop,
}
