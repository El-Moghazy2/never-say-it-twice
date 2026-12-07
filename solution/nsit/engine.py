"""The hook handlers: what happens at session start, on each prompt, and when Claude finishes a reply.

Only these three turn-boundary events write project files. They never run at the same time as each
other, so no lock is needed; the tool hooks (see tools.py) only read, and append to session scratch.
"""
from __future__ import annotations

import re

from . import capture, instr, render, sanitize, store, texts, util, writer

ONE_OFF = re.compile(
    r"\b(just\s+)?(this|for this)\s+(once|time|pr|pull request|commit|task|one|branch|ticket)\b|\bjust once\b|"
    r"\bone[- ]off\b|\bonly (for )?(now|today)\b|\btoday only\b|\bthis once\b|\bas an exception\b", re.I)
LASTING = re.compile(
    r"\bfrom now on\b|\bgoing forward\b|\bfrom here on\b|\balways\b|\bnever\b|\bdon'?t\b|\bdo not\b|\buntil\b|"
    r"\bwe (have )?(agreed|decided|use|prefer|switched|moved|settled)\b|\bremember\b|\bmake sure\b|\binstead of\b|"
    r"\bstop (doing|using|running|editing)\b|\b(rule|policy|convention|decision)\b|\bmust( not|n'?t)?\b|"
    r"\bshould(n'?t| not)?\b|\bprefer\b|\bnote that\b|\bno longer\b|\bnot allowed\b|\bleave .{1,40} alone\b|"
    r"\bkeep it that way\b", re.I)
STRONG = re.compile(r"\bfrom now on\b|\bgoing forward\b|\bfrom here on\b|\bwe (have )?(agreed|decided)\b|"
                    r"\buntil\b|\bremember (that|this)\b|\bno longer\b", re.I)


# ---------------------------------------------------------------- session start

def bootstrap_text(root, st):
    """What Claude is told at the start of a session: how the memory works and what is always on."""
    lines = [texts.HEADER, texts.PROTOCOL]
    always = store.always_on(st)
    scoped = [it for it in store.active(st) if not store.is_everywhere(it)]
    if always:
        lines.append("Always on in this project:")
        lines += texts.always_on_list(always)
    if scoped:
        lines.append("%d more item%s apply only in their own folder, command or task and appear there. "
                     "Full records: .claude/memory/ledger.md" % (len(scoped), "" if len(scoped) == 1 else "s"))
    return "\n".join(lines)


def session_start(data):
    root = util.project_root(data)
    sdir = util.scratch_dir(data, root)
    st = store.load(root)
    notes = _catch_up(root, data, sdir)
    if st["items"]:
        render.render_all(root, st)          # heal the carriers after a checkout, stash or hand edit
    sc = util.load_scratch(sdir)
    sc["started"] = True
    if data.get("source") in ("compact", "clear"):
        sc["delivered"] = []
    util.save_scratch(sdir, sc)
    util.sweep_old_scratch()
    util.emit_text("\n".join([bootstrap_text(root, store.load(root))] + notes))


# ---------------------------------------------------------------- each prompt

def user_prompt(data):
    root = util.project_root(data)
    sdir = util.scratch_dir(data, root)
    prompt = str(data.get("prompt") or "")
    sc = util.load_scratch(sdir)
    parts = []
    notes = _catch_up(root, data, sdir, sc)
    st = store.load(root)
    if not sc.get("started"):                 # the SessionStart hook did not run (it can be skipped on old versions)
        parts.append(bootstrap_text(root, st))
        sc["started"] = True
    else:
        parts.append("never-say-it-twice project memory:")
    sanitize.remember_seen(sdir, root, data, prompt)

    one_off = bool(ONE_OFF.search(prompt)) and not STRONG.search(prompt)
    lasting = bool(LASTING.search(prompt))
    sc["seq"] = int(sc.get("seq") or 0) + 1
    sc["p"] = {"id": str(data.get("prompt_id") or sc["seq"]), "one_off": one_off, "lasting": lasting,
               "forced": False, "open": True}
    parts += notes + (sc.pop("notes", None) or [])
    if one_off:
        parts.append(texts.ONE_OFF_NOTE)
    else:
        if lasting:
            cands = _closest_lines(root, st, prompt)
            if cands:
                parts.append("Closest existing lines (shown so a change updates a line instead of adding one):")
                parts += cands
                parts.append("If the message changes one of these, use op: update <id>, or copy the line into "
                             "replaces. If it only repeats one, the verdict is memory: none.")
        parts.append(texts.REMINDER)
    util.save_scratch(sdir, sc)
    util.emit_text("\n".join(parts))


def _closest_lines(root, st, prompt, limit=3):
    """Existing lines the person's message may be about: stored items by id, project lines by file."""
    want = set(instr.tokens(prompt))
    if len(want) < 2:
        return []
    scored = []
    for it in store.active(st):
        have = set(instr.tokens(it["text"]))
        if have and len(have & want) >= 2 and len(have & want) / float(len(have)) >= 0.5:
            scope = "" if store.is_everywhere(it) else " (applies only: %s)" % render.describe_scope(it)
            scored.append((len(have & want) / float(len(have)), "[%s] %s%s" % (it["id"], it["text"], scope)))
    for line in instr.foreign_lines(root):
        have = set(instr.tokens(line["text"]))
        if have and len(have & want) >= 2 and len(have & want) / float(len(have)) >= 0.5:
            scored.append((len(have & want) / float(len(have)) - 0.01,
                           "[%s line %d] %s" % (line["file"], line["n"] + 1, line["text"][:160])))
    scored.sort(key=lambda x: -x[0])
    return [s[1] for s in scored[:limit]]


# ---------------------------------------------------------------- end of a reply

def stop(data):
    root = util.project_root(data)
    sdir = util.scratch_dir(data, root)
    sc = util.load_scratch(sdir)
    p = sc.get("p") or {}
    last = str(data.get("last_assistant_message") or "")
    text = last
    if not capture.has_verdict(last):
        # the block may have been written before the last tool call: look at the whole turn
        whole = capture.assistant_text_since_last_prompt(str(data.get("transcript_path") or ""))
        if whole and capture.has_verdict(whole):
            text = whole + "\n" + last
    verdict = capture.has_verdict(text)
    notes = _apply_blocks(root, data, sdir, sc, text, bool(p.get("one_off")))
    if notes:
        sc["notes"] = (sc.get("notes") or []) + notes
    p["open"] = False
    force = (not verdict and not data.get("stop_hook_active") and not p.get("forced") and bool(sc.get("p")))
    if force:
        p["forced"] = True
        p["open"] = True
    sc["p"] = p
    saved = util.save_scratch(sdir, sc) or not force
    if force and saved and util.load_scratch(sdir).get("p", {}).get("forced"):
        util.emit_json({"decision": "block", "reason": texts.STOP_REASON})


def _apply_blocks(root, data, sdir, sc, text, one_off):
    items = capture.parse(text)
    done = set(sc.get("applied") or [])
    fresh = []
    for it in items:
        d = capture.digest(it)
        if d not in done:
            done.add(d)
            fresh.append(it)
    sc["applied"] = sorted(done)[-200:]
    if not fresh:
        return []
    return writer.apply(root, data, sdir, fresh, one_off=one_off)


def _catch_up(root, data, sdir, sc=None):
    """Apply blocks from a turn that ended without the Stop hook (an interrupt, an error, a killed run)."""
    own = sc is None
    if own:
        sc = util.load_scratch(sdir)
    p = sc.get("p") or {}
    if not p.get("open"):
        return []
    whole = capture.assistant_text_since_last_prompt(str(data.get("transcript_path") or ""))
    notes = _apply_blocks(root, data, sdir, sc, whole, bool(p.get("one_off"))) if whole else []
    p["open"] = False
    sc["p"] = p
    if own:
        util.save_scratch(sdir, sc)
    return notes
