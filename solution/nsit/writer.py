"""Applies memory operations to the state. The only code that changes what the plugin keeps.

Claude's reply carries small operations (add, update, end, strike); this module checks every field,
strips secrets, decides whether an item is new, a repeat, or a replacement of something already
written, and then lets render.py write the files. The model never rewrites a file: it only says
what changed, and code merges it. That is what keeps the instruction files short and free of
duplicates and contradictions.
"""
from __future__ import annotations

import os
import re

from . import enforce, instr, render, sanitize, scope, stale, store, until, util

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


def _who(raw, root=None, sdir=None, data=None):
    whole = _one_line(raw, 400)
    cleaned, hits = sanitize.clean(whole, root, sdir, data)
    if hits or cleaned != whole:
        return "the person"                                     # a value where a name belongs: no part of it is kept
    w = _one_line(whole, 60).strip("\"'`.")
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


_PLACE_NOISE = set("the a an our all any of in for and code folder folders file files dir directory part side".split())


def _folder_named(words, files):
    """The one top-level or second-level folder whose name is one of `words`, as a glob. None when no folder or several."""
    want = set(w.lower() for w in words) - _PLACE_NOISE
    dirs = set()
    for f in files or []:
        parts = f.split("/")
        for k in (1, 2):
            if len(parts) > k and parts[k - 1].lower() in want and not parts[0].startswith("."):
                dirs.add("/".join(parts[:k]))
    dirs = set(d for d in dirs if not any(o.startswith(d + "/") for o in dirs))     # "src api" means src/api
    return dirs.pop() + "/**" if len(dirs) == 1 else None


def _real_paths(root, globs):
    """Path scopes made usable: a folder becomes `folder/**`, a bare file name its real path.

    A place named in words ("the web frontend", "API code") is not a glob. Kept as one it matches
    nothing, and the rule would be delivered nowhere. It becomes the one folder that a word of it
    names; when no single folder does it is dropped, and a rule with no other scope applies everywhere.
    """
    if not globs:
        return []
    files = scope.tracked_files(root)
    out = []
    for g in globs:
        fixed = scope.fix_glob(root, g, files)
        if not any(c in fixed for c in "*?[{") and not os.path.exists(os.path.join(root, fixed)):
            in_words = " " in fixed
            if in_words or not re.search(r"[/.]", fixed):
                named = _folder_named(re.findall(r"[A-Za-z0-9_-]{2,}", fixed), files)
                fixed = named or ("" if in_words else fixed)
        if fixed and fixed not in out:
            out.append(fixed)
    return out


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
        _release_adopted(root, target)      # the flag stays, so the archive still names the project's file as the source
        store.end_item(target, "the person said it no longer applies", why if why.lower() != "not stated" else "")
        return True, None

    unmatched = None
    if verb in ("strike", "relax"):
        did, note = enforce.strike(root, data, sdir, st, target, raw, relax=(verb == "relax"))
        if did or verb == "relax" or len(_one_line(raw.get("rule"), 400)) < 8:
            return did, note
        # A complaint about a rule that is written nowhere yet, or quoted too loosely to find:
        # it is kept now as a new rule, enforced from the start, instead of being dropped.
        ctx = dict(ctx, repeat=True)
        raw = dict(raw, kind=raw.get("kind") or "rule")
        unmatched = note            # said after all when the rule cannot be kept as a new one either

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

    did, note = _add(root, data, sdir, st, raw, text, why, ctx)
    if not did and not note:
        note = unmatched
    return did, note


def _fields(root, data, sdir, raw, it, text, why, ctx):
    """Set the fields a block may carry on item `it` (only those it actually gave)."""
    if text:
        it["text"] = text
    if raw.get("why") and why:
        it["why"] = why
    if raw.get("who"):
        it["who"] = _who(raw.get("who"), root, sdir, data)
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
    it["scope"]["paths"] = _real_paths(root, it["scope"]["paths"])
    enforce.configure(root, data, sdir, it, raw, ctx=ctx)
    if ctx.get("repeat") and it["enforce"].get("mode") == "forbid":
        # the person was saying it happened again: this is not a first reminder
        it["enforce"]["breaches"] = max(int(it["enforce"].get("breaches") or 0), 2)
        it["enforce"]["level"] = "block"
        ctx["struck"] = True


def _update(root, data, sdir, st, it, raw, text, why, ctx):
    if text and instr.norm(text) != instr.norm(it["text"]):
        # the archive keeps why the old wording existed and where it came from
        it["history"].append({"date": util.today(), "was": it["text"], "note": "replaced by a newer statement",
                              "why": it.get("why") or "not stated", "source": render.source_line(it)})
        it["history"] = it["history"][-5:]
        if _release_adopted(root, it):
            # from here on the plugin carries the wording itself, as what the person said
            it.pop("external", None)
            it["who"] = "the person"
            it["enforce"]["breaches"] = 0          # they were counted against the old wording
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
    # A near match about another folder is neither: "in src/api use zod" and "in src/web use yup" are two rules.
    new_paths = _block_paths(root, data, sdir, raw)
    # a freeze often names its file in forbid: only, with no path scope ("forbid: src/web/pricing.html")
    place = new_paths or [scope.fix_glob(root, f) for f in enforce._split_list(raw.get("forbid"))
                          if enforce._looks_like_path(root, f)]
    dup = _closest_item(st, text, 0.6, skip=lambda old: instr.norm(old["text"]) != instr.norm(text)
                        and _elsewhere(root, place, old["scope"]["paths"] or old["enforce"].get("paths") or []))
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
            if not _speaks_here(line, new_paths):
                continue
            sim = instr.similarity(text, line["text"])
            if instr.norm(line["text"]) == instr.norm(text):
                return False, None                 # the project's own file already says exactly this
            if sim >= 0.7 and removed is None:
                if instr.remove_line(root, line["file"], line["n"], line["text"][:20]):
                    removed = line
                break

    it = store.new_item(st, text=text, why=why, who=_who(raw.get("who"), root, sdir, data), date=util.today(),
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
        if it.get("who") == "the person":
            # A corrected line with nobody named: when the plugin's own check of the project's files
            # shows what was wrong with the old line, that check is the source, and the reason too
            # when the block gave none.
            found, _ = _clean(root, sdir, data, stale.why_wrong(root, removed["text"]), 200)
            if found:
                it["found"] = True
                if (it.get("why") or "not stated").lower() == "not stated":
                    it["why"] = found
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


def _release_adopted(root, it):
    """A project line taken on for a block ends or changes: its old wording leaves the project's file.

    Returns True for an adopted item. No archive row is added: the item's own CHANGED or ENDED row records it.
    """
    if not it.get("external"):
        return False
    line = instr.find_line(root, it["text"])
    if line:
        instr.remove_line(root, line["file"], line["n"], line["text"][:20])
    return True


def _block_paths(root, data, sdir, raw):
    """The path scope a block asks for, as the globs it would be stored with."""
    if raw.get("applies") is None:
        return []
    scope_text, _ = _clean(root, sdir, data, raw.get("applies"), 400)
    return _real_paths(root, parse_scope(scope_text)["paths"])


def _elsewhere(root, new_paths, old_paths):
    """True when two path scopes name different places.

    Both must be set, no folder or file of one may lie inside the other, and every place of the old
    scope must still exist: a rule about a file that has moved is replaced by the newer statement,
    not kept next to it.
    """
    if not new_paths or not old_paths:
        return False
    new = [scope.literal_prefix(g).rstrip("/") for g in new_paths]
    old = [scope.literal_prefix(g).rstrip("/") for g in old_paths]
    if not all(y and os.path.exists(os.path.join(root, y)) for y in old):
        return False
    return not any(not x or x == y or x.startswith(y + "/") or y.startswith(x + "/") for x in new for y in old)


def _speaks_here(line, new_paths):
    """A line in a folder's own file (src/api/CLAUDE.md) holds for that folder only.

    It is weighed against a new rule only when that rule is scoped to the same folder. Lines of the
    project-wide files always count.
    """
    folder = instr.folder_of(line["file"])
    if not folder:
        return True
    places = [scope.literal_prefix(g).rstrip("/") for g in new_paths]
    return bool(places) and all(p == folder or p.startswith(folder + "/") for p in places)


def _closest_item(st, text, floor, skip=None):
    best, score = None, floor
    for it in store.active(st):
        if skip and skip(it):
            continue
        s = instr.similarity(text, it["text"])
        if s >= score:
            best, score = it, s
    return best
