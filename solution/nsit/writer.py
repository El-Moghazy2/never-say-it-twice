"""Applies memory operations to the state. The only code that changes what the plugin keeps.

Claude's reply carries small operations (add, update, end, strike); this module checks every field,
strips secrets, decides whether an item is new, a repeat, or a replacement of something already
written, and then lets render.py write the files. The model never rewrites a file: it only says
what changed, and code merges it. That is what keeps the instruction files short and free of
duplicates and contradictions.
"""
from __future__ import annotations

import re

from . import enforce, instr, render, sanitize, scope, store, until, util

_OP = re.compile(r"^(add|update|replace|change|end|remove|forget|delete|lift|drop|strike|relax)\b[\s:]*\[?(m\d+)?\]?", re.I)
_PERSON = re.compile(r"^(the\s+)?(user|person|human|me|you|i|author|developer|dev|owner)(\s+in\s+this\s+session)?$", re.I)
_EVERYWHERE = re.compile(r"^(everywhere|all|always|global|repo[- ]?wide|whole (repo|project)|the (whole )?(repo|project)|any|n/?a|none)?\.?$", re.I)


# ---------------------------------------------------------------- fields

def _one_line(s, cap):
    s = re.sub(r"\s+", " ", (s or "")).strip()
    return s[:cap].rstrip()


def _clean(root, sdir, data, raw, cap, command=False):
    text, hits = sanitize.clean(_one_line(raw, cap * 2), root, sdir, data, command=command)
    return _one_line(text, cap), hits


def _who(raw):
    w = _one_line(raw, 60).strip("\"'`.")
    w = re.sub(r"\S+@\S+", "", w).strip()                       # never an email address
    w = re.sub(r"[^\w\s.'-]", "", w, flags=re.UNICODE)
    w = re.sub(r"\d", "", w).strip()
    if not w or _PERSON.match(w) or len(w) < 2:
        return "the person"
    return w[:40]


def parse_scope(raw):
    """applies: everywhere | paths: a, b | command: git commit | task: migrations, release."""
    scope = {"paths": [], "commands": [], "triggers": []}
    val = _one_line(raw, 400)
    if _EVERYWHERE.match(val):
        return scope
    for seg in re.split(r"\s*;\s*|\s+\|\s+", val):
        m = re.match(r"^(paths?|files?|folders?|dirs?|directory|commands?|cmds?|tasks?|triggers?|when|moment)\s*[:=]\s*(.*)$", seg, re.I)
        kind, body = (m.group(1).lower(), m.group(2)) if m else ("", seg)
        parts = [p.strip().strip("`\"'") for p in body.split(",") if p.strip().strip("`\"'")]
        for p in parts:
            if kind.startswith(("path", "file", "folder", "dir")):
                scope["paths"].append(p)
            elif kind.startswith(("command", "cmd")):
                scope["commands"].append(p)
            elif kind.startswith(("task", "trigger", "when", "moment")):
                scope["triggers"].append(p)
            elif _EVERYWHERE.match(p):
                continue
            elif "/" in p or "*" in p or re.search(r"\.[A-Za-z0-9]{1,5}$", p):
                scope["paths"].append(p)
            else:
                scope["triggers"].append(p)
    scope["paths"] = [g for g in (_glob(p) for p in scope["paths"]) if g][:5]
    scope["commands"] = [c for c in (_command(p) for p in scope["commands"]) if c][:3]
    scope["triggers"] = [t for t in (_trigger(p) for p in scope["triggers"]) if t][:6]
    return scope


def _glob(p):
    p = p.replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    if not p or p.startswith(("/", "~", "..")) or "\n" in p or len(p) > 80 or re.match(r"^[A-Za-z]:", p):
        return None
    if p.count("[") != p.count("]"):
        return None
    return p


def _command(p):
    p = re.sub(r"\s+", " ", p).strip()
    p = p.split("=")[0] if re.match(r"^[A-Z_]+=", p) else p
    toks = p.split(" ")[:3]
    if not toks or not all(re.fullmatch(r"[A-Za-z0-9_.:/@+-]+", t) for t in toks):
        return None
    return " ".join(toks)[:60]


_GENERIC = set("add fix update change make code file files project work thing things task tasks do use run".split())


def _trigger(p):
    p = re.sub(r"[^A-Za-z0-9 -]", "", p).strip().lower()
    if not (3 <= len(p) <= 32) or p in _GENERIC:
        return None
    return p


# ---------------------------------------------------------------- applying

def apply(root, data, sdir, raw_items, one_off=False, ctx=None):
    """Apply the memory items of one reply. Returns notes for Claude (shown with the next prompt)."""
    notes = []
    if not raw_items:
        return notes
    if one_off:
        return notes            # a one-off request stores nothing and changes no stored item
    st = store.load(root)
    changed = False
    for raw in raw_items:
        try:
            did, note = _apply_one(root, data, sdir, st, raw, ctx or {})
        except Exception as exc:
            util.debug("apply failed: %s" % type(exc).__name__)
            did, note = False, None
        changed = changed or did
        if note:
            notes.append(note)
    if changed:
        store.save(root, st)
        render.render_all(root, st)
    return notes


def _apply_one(root, data, sdir, st, raw, ctx):
    m = _OP.match((raw.get("op") or "add").strip())
    verb = (m.group(1).lower() if m else "add")
    target = store.find(st, m.group(2)) if (m and m.group(2)) else None
    if verb in ("replace", "change"):
        verb = "update"
    if verb in ("remove", "forget", "delete", "lift", "drop"):
        verb = "end"

    if verb == "end":
        if not target or target["status"] not in ("active", "suspect"):
            quoted = raw.get("rule") or raw.get("replaces") or ""
            target = _closest_item(st, quoted, 0.6) if quoted else None
            if not target:
                # a line the project wrote itself that no longer applies: take it out, keep it in the archive
                line = instr.find_line(root, quoted) if quoted else None
                if line and instr.remove_line(root, line["file"], line["n"], line["text"][:20]):
                    was, _ = _clean(root, sdir, data, line["text"], 160)
                    st.setdefault("removed_lines", []).append({"date": util.today(), "was": was, "file": line["file"],
                                                               "note": "the person said it no longer applies"})
                    st["removed_lines"] = st["removed_lines"][-40:]
                    return True, None
                return False, "No active memory item matched `%s`; nothing was ended." % _one_line(raw.get("op"), 40)
        why, _ = _clean(root, sdir, data, raw.get("why"), 160)
        store.end_item(target, "the person said it no longer applies", why if why.lower() != "not stated" else "")
        return True, None

    if verb in ("strike", "relax"):
        return enforce.strike(root, data, sdir, st, target, raw, relax=(verb == "relax"))

    text, hits = _clean(root, sdir, data, raw.get("rule"), 200)
    if raw.get("rule") and sanitize.lost_too_much(_one_line(raw.get("rule"), 400), text):
        return False, ("A memory block held what looks like a secret value, so it was not saved. "
                       "Write it again naming the variable or file that holds the value, not the value.")
    why, _ = _clean(root, sdir, data, raw.get("why"), 200)
    why = why or "not stated"

    if verb == "update":
        if not target:
            return _add(root, data, sdir, st, raw, text, why, ctx)
        return _update(root, data, sdir, st, target, raw, text, why, ctx), None

    return _add(root, data, sdir, st, raw, text, why, ctx)


def _fields(root, data, sdir, raw, it, text, why, ctx):
    """Set the fields a block may carry on item `it` (only those it actually gave)."""
    if text:
        it["text"] = text
    if raw.get("why") and why:
        it["why"] = why
    if raw.get("who"):
        it["who"] = _who(raw.get("who"))
    kind = (raw.get("kind") or "").strip().lower()
    if kind in store.KINDS:
        it["kind"] = kind
    if raw.get("applies") is not None:
        scope_text, _ = _clean(root, sdir, data, raw.get("applies"), 400)
        it["scope"] = parse_scope(scope_text)
    if raw.get("until") is not None:
        until_text, _ = _clean(root, sdir, data, raw.get("until"), 160)
        it["until"] = until.from_text(root, until_text, it)
    if it["until"].get("type") == "none" and ctx.get("until") and ctx.get("single"):
        # the person said "until ..." and the block left it out: a temporary rule must not become permanent
        it["until"] = until.from_text(root, ctx["until"], it)
    if it["scope"]["paths"]:
        files = scope.tracked_files(root)
        it["scope"]["paths"] = [scope.fix_glob(root, g, files) for g in it["scope"]["paths"]]
    enforce.configure(root, data, sdir, it, raw, ctx=ctx)
    if ctx.get("repeat") and it["enforce"].get("mode") == "forbid":
        # the person was saying it happened again: this is not a first reminder
        it["enforce"]["breaches"] = max(int(it["enforce"].get("breaches") or 0), 2)
        it["enforce"]["level"] = "block"
        ctx["struck"] = True


def _update(root, data, sdir, st, it, raw, text, why, ctx):
    if text and instr.norm(text) != instr.norm(it["text"]):
        it["history"].append({"date": util.today(), "was": it["text"], "note": "replaced by a newer statement"})
        it["history"] = it["history"][-5:]
        # what the old wording forbade may be exactly what the new wording asks for
        it["enforce"].update({"level": "text", "mode": "", "run": [], "paths": [], "instead": ""})
    _fields(root, data, sdir, raw, it, text, why, ctx)
    it["date"] = util.today()
    it["session"] = util.short_session(data)
    if it["status"] == "suspect":
        it["status"] = "active"
        it.pop("suspect", None)
    return True


def _add(root, data, sdir, st, raw, text, why, ctx):
    if len(text) < 8:
        return False, None
    replaces = _one_line(raw.get("replaces"), 300).strip("\"'`")
    target = None
    removed = None
    if replaces and replaces.lower() not in ("none", "no", "nothing", "n/a", "-"):
        target = store.find(st, replaces)
        lead = re.match(r"^\[?(m\d+)\]?(?=\s|:|$)", replaces)
        if not target and lead:
            target = store.find(st, lead.group(1))        # "[m3] the old wording"
        if not target:
            best = _closest_item(st, replaces, 0.6)
            target = best
        if not target:
            line = _line_by_handle(root, replaces) or instr.find_line(root, replaces)
            if line and instr.remove_line(root, line["file"], line["n"], line["text"][:20]):
                removed = line
    if target and target["status"] in ("active", "suspect"):
        return _update(root, data, sdir, st, target, raw, text, why, ctx), None

    # Said before? An identical line is a no-op; a near match is a replacement where the newer wins.
    dup = _closest_item(st, text, 0.6)
    if dup:
        if instr.norm(dup["text"]) == instr.norm(text):
            new_scope = parse_scope(sanitize.clean(_one_line(raw.get("applies"), 400), root, sdir, data)[0]) \
                if raw.get("applies") is not None else None
            if new_scope and new_scope["paths"] and dup["scope"]["paths"] and \
                    set(new_scope["paths"]) - set(dup["scope"]["paths"]):
                dup["scope"]["paths"] = sorted(set(dup["scope"]["paths"]) | set(new_scope["paths"]))[:5]
                return True, None
            return False, None
        return _update(root, data, sdir, st, dup, raw, text, why, ctx), None

    if not removed:
        for line in instr.foreign_lines(root):
            sim = instr.similarity(text, line["text"])
            if instr.norm(line["text"]) == instr.norm(text):
                return False, None                 # the project's own file already says exactly this
            if sim >= 0.7 and removed is None:
                if instr.remove_line(root, line["file"], line["n"], line["text"][:20]):
                    removed = line
                break

    it = store.new_item(st, text=text, why=why, who=_who(raw.get("who")), date=util.today(),
                        session=util.short_session(data))
    kind = (raw.get("kind") or "").strip().lower()
    it["kind"] = kind if kind in store.KINDS else "decision"
    _fields(root, data, sdir, raw, it, text, why, ctx)
    if removed:
        was, _ = _clean(root, sdir, data, removed["text"], 160)
        st.setdefault("removed_lines", []).append({"date": util.today(), "was": was, "file": removed["file"],
                                                   "note": "replaced by [%s]" % it["id"]})
        st["removed_lines"] = st["removed_lines"][-40:]
        it["origin"] = removed["file"]
    return True, None


def _line_by_handle(root, quoted):
    """A project line named the way the plugin shows it: "[CLAUDE.md line 5] Run tests with ..."."""
    m = re.match(r"^\[([^\]]{1,120}?) line (\d+)\]\s*(.*)$", quoted or "")
    if not m:
        return None
    rel, n, rest = m.group(1).strip(), int(m.group(2)) - 1, m.group(3).strip()
    for line in instr.foreign_lines(root, [rel]):
        if line["n"] == n and (not rest or instr.similarity(rest, line["text"]) >= 0.5):
            return line
    return instr.find_line(root, rest) if rest else None


def _closest_item(st, text, floor):
    best, score = None, floor
    for it in store.active(st):
        s = instr.similarity(text, it["text"])
        if s >= score:
            best, score = it, s
    return best
