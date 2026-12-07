"""The hooks around tool calls. They run in parallel with each other, so they never write project
files: they read the state, answer, and append short lines to the session scratch. The next
turn-boundary hook (see engine.py) folds those lines into the state.
"""
from __future__ import annotations

import os
import re

from . import enforce, instr, render, sanitize, scope, shell, store, util

# A failure that says "this is not how this project is run", as opposed to a failing test or a network blip.
ENV_FAILURE = re.compile(
    r"command not found|not recognized as (an internal|the name)|missing script|no such file or directory|"
    r"cannot find module|module not found|no rule to make target|unknown (option|command|flag|argument)|"
    r"unrecognized (option|argument|command)|is not a (npm|git|valid) command|permission denied|"
    r"could not find a (package\.json|version)|no such command|econnrefused|connection refused|"
    r"not found in path|executable file not found|enoent|no module named", re.I)
TRANSIENT = re.compile(r"etimedout|econnreset|eai_again|\b429\b|\b502\b|\b503\b|index\.lock|timed out|"
                       r"temporary failure|network is unreachable", re.I)
_SHELL_TOOLS = ("Bash", "PowerShell")


def _first_real(segs):
    for s in segs:
        argv = s.get("argv") or []
        if argv and argv[0] not in ("cd", "pushd", "export", "set", "source", "."):
            return argv
    return []


def pre_tool(data):
    root = util.project_root(data)
    st = store.load(root)
    if not st["items"]:
        return
    sdir = util.scratch_dir(data, root)
    sc = util.load_scratch(sdir)
    item, text = enforce.check(root, data, sdir, st, sc)
    if item:
        util.debug("deny %s %s" % (item["id"], item["enforce"].get("mode")))
        util.emit_json(util.deny_json(text))


def post_tool(data):
    root = util.project_root(data)
    sdir = util.scratch_dir(data, root)
    tool = str(data.get("tool_name") or "")
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    resp = data.get("tool_response")
    if tool in _SHELL_TOOLS + ("Read",) and resp:
        sanitize.remember_seen(sdir, root, data, resp if isinstance(resp, str) else str(resp))
    rels = []
    if tool in _SHELL_TOOLS:
        cmd = str(tool_input.get("command") or "")
        sanitize.remember_seen(sdir, root, data, cmd)
        segs = shell.parse(cmd)
        head = shell.head_of(_first_real(segs))
        if head:
            util.append_event(sdir, "OK %s" % head)
        if any((s.get("argv") or [""])[0] in ("mv", "rm", "git") and
               any(t in ("mv", "rm") for t in (s.get("argv") or [])[:2]) for s in segs):
            util.append_event(sdir, "MOVED")
        cwd = data.get("cwd") or root
        for s in segs:
            for tok in shell.path_tokens(s):
                rel = util.rel_path(root, tok, cwd)
                if rel:
                    rels.append(rel)
    else:
        rel = util.rel_path(root, str(tool_input.get("file_path") or ""), data.get("cwd"))
        if rel:
            rels.append(rel)
            if tool in ("Edit", "Write"):
                util.debug("wrote %s" % rel)
    if not rels:
        return
    st = store.load(root)
    out = []
    for it in store.path_scoped(st):
        if any(scope.matches(it["scope"]["paths"], r) for r in rels):
            if enforce._marker(sdir, "d-%s" % it["id"], 0) is False:
                out.append(scoped_line(it))
    if out:
        util.emit_json(util.context_json("PostToolUse", "never-say-it-twice project memory:\n" + "\n".join(out[:3])))


def scoped_line(it):
    """How a scoped item is put in front of Claude: where it applies, who set it, the rule, the reason."""
    why = (it.get("why") or "").strip().rstrip(".")
    because = (", because %s" % why) if why and why.lower() != "not stated" else ""
    return "[%s] applies only to %s; set by %s on %s: %s%s. For work outside that scope it does not apply." % (
        it["id"], render.describe_scope(it), it.get("who") or "the person", it.get("date") or "",
        it["text"].rstrip("."), because)


def post_fail(data):
    root = util.project_root(data)
    sdir = util.scratch_dir(data, root)
    tool = str(data.get("tool_name") or "")
    if tool not in _SHELL_TOOLS or data.get("is_interrupt"):
        return
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    cmd = str(tool_input.get("command") or "")
    error = str(data.get("error") or "")
    sanitize.remember_seen(sdir, root, data, error + "\n" + cmd)
    segs = shell.parse(cmd)
    argv = _first_real(segs)
    head = shell.head_of(argv)
    if not head or shell.is_read_only(argv):
        return
    util.debug("post_fail head=%s error=%r" % (head, error[:160]))
    transient = bool(TRANSIENT.search(error))
    env = bool(ENV_FAILURE.search(error)) or bool(re.match(r"^Exit code (126|127)\b", error))
    kind = "transient" if transient else ("env" if env else "other")
    util.append_event(sdir, "FAIL %s %s" % (kind, head))
    util.debug("fail %s %s" % (kind, head))
    if kind != "env":
        return
    st = store.load(root)
    known = [it for it in store.active(st) if it["kind"] == "lesson" and any(
        shell.starts_with(argv, r) for r in it["enforce"].get("run") or [])]
    lines = ["never-say-it-twice project memory:"]
    for it in known[:2]:
        instead = it["enforce"].get("instead")
        lines.append("Known lesson [%s] for `%s`: %s%s" % (it["id"], head, it["text"].rstrip(".") + ".",
                                                           (" Run instead: %s" % instead) if instead else ""))
    told = [l for l in instr.foreign_lines(root) if head in l["text"]][:1]
    for l in told:
        lines.append("%s line %d tells to run `%s`, and it just failed: \"%s\" Once the command that works is "
                     "found, the memory block's replaces: is a copy of that line." % (
                         l["file"], l["n"] + 1, head, l["text"][:140]))
    if not known:
        lines.append("`%s` failed in a way that suggests this is not how this project is run. Once the command "
                     "that works is found, the reply ends with a memory block: kind: lesson, rule: how to do it "
                     "here, why: what failed, forbid: %s, instead: the command that works. "
                     "If it was a one-off (network, typo), the verdict is memory: none." % (head, head))
    util.emit_json(util.context_json("PostToolUseFailure", "\n".join(lines)))
