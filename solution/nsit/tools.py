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
    r"not found in path|executable file not found|enoent|no module named|"
    # the project's own way of saying it: a missing setting, a port in use, a step that has to come first
    # ("Environment variables loaded from .env" is a line Prisma prints on every run, failing or not).
    # A failing test says such things in plain words ("total must be set before checkout", "failed at
    # first error"), so the setting must be an ALL_CAPS name and the step to run first must be quoted.
    r"(?-i:\b[A-Z][A-Z0-9_]{2,}\b)[\"'`]? (?:is not set|must be set)|refusing to run|"
    r"environment variable(?!s loaded)|unsupported engine|eaddrinuse|address already in use|docker daemon|"
    r"command \"[^\"]+\" not found|does not contain recipe|file or directory not found|"
    r"\brun [`'\"][^`'\"\n]{1,60}[`'\"] first\b", re.I)
TRANSIENT = re.compile(r"etimedout|econnreset|eai_again|\b429\b|\b502\b|\b503\b|index\.lock|timed out|"
                       r"temporary failure|network is unreachable", re.I)
_SHELL_TOOLS = ("Bash", "PowerShell")
# Names that say nothing by themselves. As a matcher they would catch far too much (enforce._CORE is
# the same list, without the last three), and as a word they sit inside other words: "sh" in "push".
_BARE = set("git cd ls cat echo rm cp mv sh bash zsh python python3 node make docker curl sed grep find "
            "ruby deno bun".split())


def _first_real(segs):
    for s in segs:
        argv = s.get("argv") or []
        if argv and argv[0] not in ("cd", "pushd", "export", "set", "source", "."):
            return argv
    return []


def _safe_head(argv, root, sdir, data):
    """shell.head_of, cut back to the program name when a later word is a value the secret filter knows.

    Returns (head, whether it was cut). The words are tested as they were typed: head_of lower-cases,
    and a mixed-case value from .env would not be recognised afterwards.
    """
    head = shell.head_of(argv, root=root)
    extra = len(head.split()) - 1
    if extra > 0:
        typed = " ".join([str(t) for t in argv[1:] if not str(t).startswith("-")][:extra])
        cleaned, hits = sanitize.clean(typed, root, sdir, data, command=True)
        if hits or cleaned != typed:
            return head.split()[0], True
    return head, False


def _no_dot(words):
    return [w[2:] if w.startswith("./") else w for w in words]


def _told(root, head, argv):
    """The instruction line that tells to run the command that just failed: a list of one, or [].

    A program name is weak evidence, and a bare one is none: "sh" is inside "push", "node" inside
    "node_modules". So the line must hold a head of two words ("npm test", "sh scripts/run-tests.sh"),
    or a one-word head as a word of its own when it is no core tool ("pytest", "run-tests.sh"), or the
    command itself in backticks.
    """
    words = _no_dot(head.split())
    ran = _no_dot(argv)
    for l in instr.foreign_lines(root):
        text = l["text"].replace("`./", "`").replace(" ./", " ")
        if len(words) > 1 and " ".join(words) in text:
            return [l]
        if len(words) == 1 and words[0] not in _BARE and re.search(
                r"(?<![A-Za-z0-9_-])%s(?![A-Za-z0-9_-]|\.[A-Za-z0-9])" % re.escape(words[0]), text):
            return [l]
        for span in re.findall(r"`([^`\n]{1,120})`", text):
            if not ran or ran[0] not in span:
                continue                      # another program: not worth parsing
            said = _no_dot(_first_real(shell.parse(span)))
            if said and (said == ran or (len(said) > 1 and ran[:len(said)] == said)):
                return [l]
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
        head, _cut = _safe_head(_first_real(segs), root, sdir, data)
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
    head, cut = _safe_head(argv, root, sdir, data)
    if not head or shell.is_read_only(argv):
        return
    util.debug("post_fail head=%s error=%r" % (head, error[:160]))
    transient = bool(TRANSIENT.search(error))
    env = bool(ENV_FAILURE.search(error)) or bool(re.match(r"^Exit code (126|127)\b", error))
    # A head that was cut is a bare program name. "sh" or "git" is never taken as a matcher, so nothing
    # is lost. "npm" would be: the hint would offer it, a lesson would turn every npm command away, and
    # any line that names npm would be called the one that failed. So no lesson is asked for.
    if cut and head not in enforce._CORE:
        env = False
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
    for l in _told(root, head, argv):
        lines.append("%s line %d tells to run `%s`, and it just failed: \"%s\" Once the command that works is "
                     "found, the memory block's replaces: is a copy of that line." % (
                         l["file"], l["n"] + 1, head, l["text"][:140]))
    if not known:
        # a bare core tool is never offered as the thing to forbid: it would be refused as a matcher anyway
        forbid = "" if head in _BARE else " forbid: %s," % head
        lines.append("`%s` failed in a way that suggests this is not how this project is run. Once the command "
                     "that works is found, the reply ends with a memory block: kind: lesson, rule: how to do it "
                     "here, why: what failed,%s instead: the command that works. "
                     "If it was a one-off (network, typo), the verdict is memory: none." % (head, forbid))
    util.emit_json(util.context_json("PostToolUseFailure", "\n".join(lines)))
