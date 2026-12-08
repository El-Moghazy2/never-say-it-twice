"""Writes everything the plugin keeps in the project, from the state.

  .claude/memory/ledger.md   the readable record: rule, why, source, applies, until, enforcement
  .claude/memory/archive.md  what ended or was replaced, and why
  CLAUDE.md                  one block with a line per always-on item
  .claude/rules/memory-*.md  one file per path-scoped item, loaded by Claude Code only in scope

Every file is rendered whole from state.json and passes the secret sweep before it is written.
"""
from __future__ import annotations

import json
import os
import re

from . import instr, sanitize, store, texts, util

LEDGER = util.STORE_DIR + "/ledger.md"
ARCHIVE = util.STORE_DIR + "/archive.md"


# ---------------------------------------------------------------- describing an item in words

def _ticks(values):
    return ", ".join("`%s`" % v for v in values)


def describe_scope(it):
    sc = it["scope"]
    parts = []
    if sc["paths"]:
        parts.append("files matching " + _ticks(sc["paths"]))
    if sc["commands"]:
        parts.append("when running " + _ticks(sc["commands"]))
    if sc["triggers"]:
        parts.append("tasks about " + ", ".join(sc["triggers"]))
    return "; ".join(parts) if parts else "everywhere in this project"


def describe_until(it):
    un = it["until"]
    t, arg = un.get("type"), un.get("arg") or ""
    said = (un.get("text") or "").strip()
    if t == "date":
        return "until %s" % arg
    if t == "merged":
        into = (un.get("base") or {}).get("target") or "the main branch"
        return "until branch `%s` is merged into `%s`" % (arg, into)
    if t == "released":
        return "until the next release" if arg == "next" else "until version %s is released (a tag)" % arg
    if t == "gone":
        return "until `%s` is removed" % arg
    if t == "exists":
        return "until `%s` exists" % arg
    if t == "said":
        return "%s (ends when the person says so)" % (said or arg)
    return "no end set"


def describe_enforce(it):
    en = it["enforce"]
    level = en.get("level")
    if level == "text":
        return "reminder only"
    what = []
    if en.get("run"):
        what.append("running " + _ticks(en["run"]))
    if en.get("paths"):
        what.append("editing " + _ticks(en["paths"]))
    target = " and ".join(what) or "the matching action"
    mode = en.get("mode")
    if mode == "before":
        out = "a notice before " + target
    elif mode == "redirect":
        out = "a one-time pointer away from " + target
    else:
        out = "blocked: " + target
        if en.get("breaches"):
            out += " (broken %d time%s)" % (en["breaches"], "" if en["breaches"] == 1 else "s")
    if en.get("instead"):
        out += "; do instead: " + en["instead"]
    return out


def source_line(it):
    who = it.get("who") or "the person"
    if it.get("found") and who == "the person":
        first = "found by checking the project's files"      # nobody said it: an instruction line was out of date
    elif it.get("kind") == "lesson" and who == "the person":
        first = "learned when a command failed"
    elif it.get("external"):
        first = "the project's own instruction file"
    else:
        first = "%s via chat" % who
    bits = [first, it.get("date") or ""]
    if it.get("session"):
        bits.append("session %s" % it["session"])
    if it.get("origin"):
        bits.append("first written in %s" % it["origin"])
    return ", ".join(b for b in bits if b)


# ---------------------------------------------------------------- ledger and archive

def _ledger(st):
    items = store.active(st)
    out = ["# Project memory ledger", "",
           "Kept by the never-say-it-twice plugin. A record for people; it is not loaded into Claude's context.",
           "Each item says the rule, why, where it came from, where it applies and when it ends.",
           "It is rendered from `state.json` next to it: to change an item, tell Claude; edits here are overwritten.",
           ""]
    if not items:
        out.append("No active items.")
    for it in items:
        head = "## %s (%s)" % (it["id"], it["kind"])
        if it.get("status") == "suspect":
            head += " - needs review"
        out += [head, "",
                "- rule: %s" % it["text"],
                "- why: %s" % (it.get("why") or "not stated"),
                "- source: %s" % source_line(it),
                "- applies: %s" % describe_scope(it),
                "- until: %s" % describe_until(it),
                "- enforcement: %s" % describe_enforce(it)]
        if it.get("status") == "suspect" and it.get("suspect"):
            out.append("- review: %s" % it["suspect"])
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def _archive(st):
    rows = []
    for it in st["items"]:
        for h in it.get("history") or []:
            row = "CHANGED %s (%s), no longer applies: [%s] %s" % (
                h.get("date") or "", h.get("note") or "replaced by a newer statement", it["id"], h.get("was") or "")
            if h.get("source"):          # an earlier wording keeps why it existed and where it came from
                row += " | why it existed: %s | source: %s" % (h.get("why") or "not stated", h["source"])
            rows.append((h.get("date") or "", row))
        if it.get("status") in ("ended", "superseded"):
            e = it.get("ended") or {}
            reason = e.get("reason") or it["status"]
            if e.get("evidence"):
                reason += ": " + e["evidence"]
            rows.append((e.get("date") or "", "ENDED %s (%s), no longer applies: [%s] %s | why it existed: %s | source: %s" % (
                e.get("date") or "", reason, it["id"], it["text"], it.get("why") or "not stated", source_line(it))))
    for r in st.get("removed_lines") or []:
        rows.append((r.get("date") or "", "REPLACED %s (%s), no longer applies: %s (was in %s)" % (
            r.get("date") or "", r.get("note") or "replaced by a newer statement", r.get("was") or "", r.get("file") or "")))
    if not rows:
        return None
    rows.sort(key=lambda r: r[0])
    head = ["# Project memory archive", "",
            "Items that ended or were replaced. Nothing here applies any more; it is kept as history and is not loaded into Claude's context.",
            ""]
    return "\n".join(head + ["- " + r[1] for r in rows]) + "\n"


# ---------------------------------------------------------------- carriers

def _yaml_quote(s):
    return json.dumps(s, ensure_ascii=False)


def _rule_file(it):
    globs = it["scope"]["paths"]
    lines = ["---", "paths:"] + ["  - %s" % _yaml_quote(g) for g in globs] + ["---",
             "Applies only to files matching %s. For work anywhere else, ignore this." % _ticks(globs),
             "",
             texts.instruction_line(it),
             "",
             "Source: %s. Ends: %s." % (source_line(it), describe_until(it))]
    if it["enforce"].get("level") != "text":
        lines.append("Enforcement: %s." % describe_enforce(it))
    return "\n".join(lines) + "\n"


def _block_lines(items):
    if not items:
        return []
    return ["## Project memory", ""] + [texts.instruction_line(it) for it in items] + ["", texts.CLAUDE_MD_POINTER]


def render_all(root, st):
    """Write every kept file from the state. Returns the relative paths that changed."""
    changed = []

    def put(rel, text, sweep=True):
        path = os.path.join(root, rel.replace("/", os.sep))
        if text is None:
            if util.remove_file(path):
                changed.append(rel)
            return
        if util.write_text(path, sanitize.sweep(text, root) if sweep else text):
            changed.append(rel)

    put(LEDGER, _ledger(st))
    put(ARCHIVE, _archive(st))

    # path-scoped items: one rule file each; stale ones are removed
    wanted = {}
    for it in store.path_scoped(st):
        wanted["memory-%s.md" % it["id"]] = _rule_file(it)
    rules_dir = os.path.join(root, instr.RULES_DIR.replace("/", os.sep))
    try:
        for name in os.listdir(rules_dir):
            if instr.OWN_RULE.match(name) and name not in wanted:
                put(instr.RULES_DIR + "/" + name, None)
    except Exception:
        pass
    for name, text in wanted.items():
        put(instr.RULES_DIR + "/" + name, text)

    # always-on items: the block in the main instruction file, or a rule file when that file is too long
    always = store.always_on(st)
    rel, exists = instr.carrier(root)
    path = os.path.join(root, rel.replace("/", os.sep))
    current = util.read_text(path) or ""
    before, _old, after = instr.split_block(current)
    foreign_count = len((before + after).strip("\n").split("\n")) if (before + after).strip() else 0
    # Only the plugin's own lines are swept: the rest of the file belongs to the project.
    block = [sanitize.sweep(ln, root) for ln in _block_lines(always)]
    overflow = bool(block) and foreign_count + len(block) + 3 > 200
    if overflow:
        put(instr.OVERFLOW_RULE, "\n".join(block) + "\n")
        block = []
    else:
        put(instr.OVERFLOW_RULE, None)
    if not exists and not block:
        return changed
    if not exists and os.path.isfile(os.path.join(root, "AGENTS.md")):
        current = "@AGENTS.md\n"          # creating CLAUDE.md would otherwise stop AGENTS.md loading
    new_text = instr.with_block(current, block)
    if not new_text.strip() or new_text.strip() == "@AGENTS.md":
        if exists and not block and (current.strip() in ("", "@AGENTS.md") or instr.split_block(current)[1] is not None):
            leftover = (before + after).strip()
            if leftover in ("", "@AGENTS.md"):
                put(rel, None)
        return changed
    put(rel, new_text, sweep=False)
    return changed
