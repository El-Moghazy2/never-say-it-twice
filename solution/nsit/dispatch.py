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
        if os.environ.get("NSIT_CANARY"):
            _canary(event, data)
            return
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


# ---------------------------------------------------------------- canary (development only)
# With NSIT_CANARY set, the hooks answer with fixed probe texts so a test run can tell
# whether each channel reaches the model. Nothing is written to the project.

def _canary(event, data):
    mode = os.environ.get("NSIT_CANARY") or ""
    keys = sorted(k for k in data.keys())
    util.debug("canary %s keys=%s cwd=%s project_dir=%s plugin_root=%s perm=%s source=%s active=%s last=%r" % (
        event, ",".join(keys), data.get("cwd"), os.environ.get("CLAUDE_PROJECT_DIR"),
        os.environ.get("CLAUDE_PLUGIN_ROOT"), data.get("permission_mode"), data.get("source"),
        data.get("stop_hook_active"), (data.get("last_assistant_message") or "")[-200:]))
    if event == "SessionStart":
        util.emit_text("never-say-it-twice project memory (a plugin the person enabled for this project).\n"
                       "Canary fact A: the project's release codename is HERON-41.")
    elif event == "UserPromptSubmit":
        text = "never-say-it-twice project memory: canary fact B: the staging cluster is called OTTER-77."
        if "verdict" in mode:
            text += ("\nThis project records lasting decisions from the end of each reply. "
                     "The reply ends with a fenced memory block or the line: memory: none")
        util.emit_text(text)
    elif event == "PreToolUse":
        cmd = str((data.get("tool_input") or {}).get("command") or "")
        if "canary-deny" in cmd:
            util.emit_json(util.deny_json(
                "Project rule [m1], set by the person on 2026-12-07: this command is not used here, because "
                "it rewrites the lockfile. Run `echo canary-allowed` instead."))
    elif event == "Stop":
        if "stop" in mode and not data.get("stop_hook_active"):
            last = str(data.get("last_assistant_message") or "")
            if "memory:" not in last.lower() and "```memory" not in last:
                util.emit_json({"decision": "block", "reason":
                                "The reply has no memory verdict yet. Send your previous reply again unchanged "
                                "and add, as the last line, either a fenced memory block or the line: memory: none"})
