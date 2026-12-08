"""The hook handlers: what happens at session start, on each prompt, and when Claude finishes a reply.

Only these three turn-boundary events write project files. They never run at the same time as each
other, so no lock is needed; the tool hooks (see tools.py) only read, and append to session scratch.
"""
from __future__ import annotations

import json
import os
import re
import time

from . import capture, enforce, instr, render, sanitize, scope, stale, store, texts, tools, until, util, writer

# "this PR", "this task", "this one" are ordinary words next to a lasting decision ("For this task, just
# tell me ..."), so they only count with "just", "only" or a trailing "only"; "this once/time" always do.
ONE_OFF = re.compile(
    r"\b(this|for this)\s+(once|time)\b|"
    r"\b(just|only)\s+(for\s+|in\s+|on\s+)?this\s+(pr|pull request|commit|task|one|branch|ticket)\b|"
    r"\bthis\s+(pr|pull request|commit|task|one|branch|ticket)\s+only\b|\bjust once\b|"
    r"\bone[- ]off\b|\bonly (for )?(now|today)\b|\btoday only\b|\bas an exception\b", re.I)
# wording that can only mean one time: it stays a one-off next to "again" ("use npm again, just this once").
# Everything in ONE_OFF except "this time", which a complaint also uses ("Again! This time you ran npm ...").
ONCE = re.compile(
    r"\bthis once\b|\bjust once\b|\bone[- ]off\b|\bas an exception\b|\bonly (for )?(now|today)\b|\btoday only\b|"
    r"\b(just|only)\s+(for\s+|in\s+|on\s+)?this\s+(pr|pull request|commit|task|one|branch|ticket)\b|"
    r"\bthis\s+(pr|pull request|commit|task|one|branch|ticket)\s+only\b", re.I)
# "go ahead and", "override" as a plain word and "even though" are everyday request wording, not a permission
EXCEPTION = re.compile(
    r"\ballow \[?m\d+\]? once\b|\bdespite the rule\b|\boverride (the|that|this) rule\b|"
    r"\bit'?s (fine|ok|okay) to\b|\bmake an exception\b", re.I)
LASTING = re.compile(
    r"\bfrom now on\b|\bgoing forward\b|\bfrom here on\b|\balways\b|\bnever\b|\bdon'?t\b|\bdo not\b|\buntil\b|"
    r"\bwe (have )?(agreed|decided|use|prefer|switched|moved|settled)\b|\bremember\b|\bmake sure\b|\binstead of\b|"
    r"\bstop (doing|using|running|editing)\b|\b(rule|policy|convention|decision)\b|\bmust( not|n'?t)?\b|"
    r"\bshould(n'?t| not)?\b|\bprefer\b|\bnote that\b|\bno longer\b|\bnot allowed\b|\bleave .{1,40} alone\b|"
    r"\bkeep it that way\b", re.I)
STRONG = re.compile(r"\bfrom now on\b|\bgoing forward\b|\bfrom here on\b|\bwe (have )?(agreed|decided)\b|"
                    r"\buntil\b|\bremember (that|this)\b|\bno longer\b", re.I)
# wording after which a reply without a memory verdict is worth one more turn (see stop())
FORCE = re.compile(r"\bfrom now on\b|\bgoing forward\b|\bfrom here on\b|\b(agreed|decided|settled)\b|\buntil\b|"
                   r"\bremember (that|this)\b|\bno longer\b|\bleave\b.{1,40}\balone\b|\bnew rule\b|\bthe rule is\b|"
                   r"\bchange of plan\b|\bwe (use|moved|switched)\b", re.I)
REPEAT = re.compile(
    r"\bagain\b|\balready told\b|\btold you\b|\bkeeps? (happening|doing|running|using|editing)\b|\bhow many times\b|"
    r"\bstill (doing|using|running|editing)\b|\bevery time\b|\b(second|third|2nd|3rd|n-?th) time\b|"
    r"\bwe talked about\b|\bi said\b|\bonce more\b|\bblock it\b|\bmake sure (it|this) can'?t\b|"
    r"\bsays? (not )?to\b|\bwhy did you\b", re.I)
FORBID_EDIT = re.compile(r"\bleave\b.{1,60}\balone\b|\b(don'?t|do not|never|stop)\s+(touch|edit|chang|modif)\w*|"
                         r"\bhands off\b|\bfreeze\b|\bfrozen\b", re.I)
OVERVIEW = re.compile(r"\b(what|which|list|show|tell me|remind me|give me)\b.{0,60}\b(rules?|conventions?|decisions?|agreed|remember(ed)?|memory|guidelines|policies)\b|\bwhat do (you|we) (know|remember)\b", re.I)
# a part of the project named in words ("in the web frontend", "API code only"): see names_area()
AREA = re.compile(r"\b(?:for|in|inside|within|on|under)\s+(?:(?:the|our|all|any)\s+)?(?:[\w-]+\s+){0,2}?"
                  r"(?:api|backend|back-end|frontend|front-end|server|client|web|ui|mobile|admin|docs|documentation)\b|"
                  r"\b(?:api|backend|frontend|server|client|web|docs?)\s+(?:code|folder|side|layer|files)\b|"
                  r"\b(?:code|folder|directory|module|package)\s+only\b", re.I)
# Experimental, one switch. When the message named who asked for or decided something and the reply
# ends with "memory: none", the Stop hook asks once whether that holds for later work (texts.SECOND_LOOK).
# With False nothing changes compared with not having it. Off as handed in: on Haiku it kept a rule
# given as a first message in 3 of 5 runs against 2 of 5 without it, which is not worth an extra turn.
SECOND_LOOK = False
# a capitalised word that is not a name: "Just wanted to say ...", "As requested, ...", "Nobody asked for this"
NAMED = re.compile(r"\b(?!(?:You|It|This|That|What|Who|Which|There|Just|As|Having|Never|Nobody|Also|Still|Only)\b)"
                   r"[A-Z][a-z]+(?: and I)? (?:asked|decided|insisted|"
                   r"agreed|settled|wants|wanted|requested|made the call|said)\b")
# a dot before a digit is part of a version ("until v2.3 ships"), not the end of the sentence
UNTIL_CLAUSE = re.compile(r"\b((?:until|till|as soon as|once (?:the|we|it|they|that|this|v?\d))\b"
                          r"(?:[^.!?\n;]|\.(?=\d)){4,90})", re.I)
# what an end condition is about: a merge, a release, a removal, a date
UNTIL_EVENT = re.compile(r"\b(merged?|lands?|landed|ships?|shipped|released?|tagged|deployed|launch(es|ed)?|goes live|"
                         r"is live|is out|removed|deleted|gone|20\d\d-\d\d-\d\d)\b", re.I)


def until_hint(prompt):
    """The end condition a message states for a rule: (clause, whether it names an event), or None.

    "Once that is noted, tell me ..." and "keep going until the tests pass" are not the end of a rule.
    A "once" or "as soon as" clause counts only when it names a project event; an "until" clause also
    when it stands in the sentence that states the rule.
    """
    for m in UNTIL_CLAUSE.finditer(prompt or ""):
        clause = m.group(1).strip()
        if " " in clause.split(": ")[0]:
            clause = clause.split(": ")[0]        # "until v2.3 ships: no changes to ..." ends at the colon
        if UNTIL_EVENT.search(clause):
            return clause, True
        if clause.lower().startswith(("until", "till")):
            before = re.split(r"(?<=[.!?;:])\s+|\n+", prompt[:m.start()])[-1]
            after = clause.split(",", 1)[1] if "," in clause else ""        # "Until Maya is back, don't touch it"
            rule = before + " " + after
            # the rule may also be a plain order: "Use yarn until ...", "Hold off on deploys until ..."
            if LASTING.search(rule) or FORBID_EDIT.search(rule) or re.match(
                    r"\W*(no|use|pin|skip|hold off|pause|stick|stay on|avoid)\b", before, re.I):
                return clause, bool(until.DONE_WORD.search(clause))
    return None


def names_area(prompt):
    """True when the message names a part of the project in words and gives no path for it."""
    return bool(AREA.search(prompt or "")) and not scope._PATHISH.search(prompt or "")


def names_who(prompt):
    """True when the message says who asked for or decided something, and is not only questions."""
    if not NAMED.search(prompt or ""):
        return False
    sentences = [s for s in re.split(r"(?<=[.!?])\s+|\n+", prompt.strip()) if s.strip()]
    return not all(s.rstrip().endswith("?") for s in sentences)


def _folders(root, prompt, cap=8):
    """The project's source folders, two levels deep, with those the message names by a word first."""
    seen = []
    for f in scope.tracked_files(root) or []:
        parts = f.split("/")
        if parts[0].startswith("."):
            continue
        for k in (1, 2):
            d = "/".join(parts[:k])
            if len(parts) > k and d not in seen and re.fullmatch(r"[\w./@-]{1,60}", d):
                seen.append(d)
    deep = [d for d in seen if "/" in d]
    dirs = deep + [d for d in seen if "/" not in d and not any(x.startswith(d + "/") for x in deep)]
    dirs.sort(key=lambda d: not scope.has_word(prompt, d.split("/")[-1]))
    return dirs[:cap]


# ---------------------------------------------------------------- shared

def _boundary(root, data, sdir, sc, st, sweep=False):
    """Fold what the tool hooks noted, and end every item whose condition has come true.

    Returns (notes for Claude, whether the state changed).
    """
    notes, changed = [], False
    events = util.read_events(sdir)
    if events:
        changed = enforce.fold_breaches(st, events) or changed
        fails, oks = list(sc.get("fails") or []), list(sc.get("oks") or [])
        for ev in events:
            parts = ev.split(" ", 2)
            if parts[0] == "FAIL" and len(parts) == 3 and parts[1] == "env":
                fails.append(parts[2])
            elif parts[0] == "OK" and len(parts) >= 2:
                oks.append(ev[3:])
            elif parts[0] == "MOVED":
                sweep = True
        sc["fails"], sc["oks"] = fails[-10:], oks[-30:]
        for it in store.active(st):          # a command a lesson called broken now works again: drop the lesson
            en = it["enforce"]
            if it["kind"] == "lesson" and en.get("mode") == "redirect" and any(
                    ev.startswith("RETRY %s" % it["id"]) for ev in events):
                if any(o == r or o.startswith(r + " ") for o in oks for r in en.get("run") or []):
                    store.end_item(it, "the command it called broken works again")
                    changed = True
        util.clear_events(sdir)
    for it in store.active(st):
        try:
            changed = until.refresh(root, it) or changed
            met, evidence = until.is_met(root, it)
        except Exception:
            met, evidence = False, ""
        if met:
            store.end_item(it, "its end condition was met", evidence)
            util.debug("ended %s: %s" % (it["id"], evidence))
            changed = True
            notes.append("[%s] has ended (%s): %s It no longer applies and its line was removed; "
                         "if it is still in view, it is outdated." % (it["id"], evidence, it["text"].rstrip(".") + "."))
    if sweep:
        try:
            s_notes, s_changed = stale.sweep(root, data, sdir, st)
            notes += s_notes
            changed = changed or s_changed
        except Exception as exc:
            util.debug("stale sweep failed: %s" % type(exc).__name__)
    return notes, changed


def bootstrap_text(root, st):
    """What Claude is told at the start of a session: how the memory works and what is always on."""
    lines = [texts.HEADER, texts.PROTOCOL,
             "Today is %s (%s, UTC)." % (util.today(), time.strftime("%A", time.gmtime()))]
    always = store.always_on(st)
    scoped = [it for it in store.active(st) if not store.is_everywhere(it)]
    if always:
        lines.append("Always on in this project:")
        lines += texts.always_on_list(always)
    if scoped:
        lines.append("%d more item%s apply only in their own folder, command or task and appear there. "
                     "Full records: .claude/memory/ledger.md" % (len(scoped), "" if len(scoped) == 1 else "s"))
    return "\n".join(lines)


# ---------------------------------------------------------------- session start

def session_start(data):
    root = util.project_root(data)
    sdir = util.scratch_dir(data, root)
    sc = util.load_scratch(sdir)
    notes = _catch_up(root, data, sdir, sc)
    st = store.load(root)
    b_notes, changed = _boundary(root, data, sdir, sc, st, sweep=True)
    if changed:
        store.save(root, st)
    if st["items"]:
        render.render_all(root, st)          # also heals the carriers after a checkout, stash or hand edit
    sc["started"] = True
    if data.get("source") in ("compact", "clear"):
        sc["delivered"] = []
        enforce.clear_markers(sdir, "d-")
    util.save_scratch(sdir, sc)
    util.sweep_old_scratch()
    util.emit_text("\n".join([bootstrap_text(root, st)] + notes + b_notes))


# ---------------------------------------------------------------- each prompt

def user_prompt(data):
    root = util.project_root(data)
    sdir = util.scratch_dir(data, root)
    prompt = str(data.get("prompt") or "")
    sc = util.load_scratch(sdir)
    parts = []
    notes = _catch_up(root, data, sdir, sc)
    st = store.load(root)
    first = not sc.get("started")
    b_notes, changed = _boundary(root, data, sdir, sc, st, sweep=first)
    sanitize.remember_seen(sdir, root, data, prompt)

    lasting = bool(LASTING.search(prompt))
    repeat = bool(REPEAT.search(prompt))
    # a complaint ("Again! This time you ran npm ...") is never a one-off, unless it says "once" in so many words
    one_off = (bool(ONE_OFF.search(prompt)) and not STRONG.search(prompt)
               and (not repeat or bool(ONCE.search(prompt))))
    sc["seq"] = int(sc.get("seq") or 0) + 1
    p = {"id": str(data.get("prompt_id") or sc["seq"]), "one_off": one_off, "lasting": lasting,
         "repeat": repeat, "force": bool(FORCE.search(prompt)), "forced": False, "open": True,
         "pass": [], "paused": []}
    if ONE_OFF.search(prompt):
        p["once"] = True        # "again ... this time": Claude may record a strike, the hook does not guess one
    clause = until_hint(prompt)
    if clause:
        p["until"] = sanitize.clean(clause[0][:120], root, sdir, data)[0]
        p["until_event"] = clause[1]

    # the person says a condition has come true: end the rule now, in the same message
    said = []
    for it in store.active(st):
        verdict = until.asserted(prompt, it)
        if verdict == "strong":
            store.end_item(it, "the person said its condition was met")
            changed = True
            said.append("[%s] has ended (the person said its condition was met): %s It no longer applies and its "
                        "line was removed." % (it["id"], it["text"].rstrip(".") + "."))
        elif verdict == "weak":
            p["paused"].append(it["id"])
            said.append("The message may mean that the condition of [%s] (%s) has come true. If it has, the reply "
                        "ends with a memory block: op: end %s. It is not enforced during this message." % (
                            it["id"], it["until"].get("text") or it["until"].get("arg"), it["id"]))

    # who asked is worth a second look at "memory: none", unless the message was about a rule that just ended
    if SECOND_LOOK and not one_off and not said and names_who(prompt):
        p["named"] = True

    # an explicit exception for this message only
    exception = []
    if one_off or EXCEPTION.search(prompt):
        hit = _exception_target(st, prompt)
        if hit:
            p["pass"].append(hit["id"])
            exception.append("The person allowed an exception to [%s] for this message only. The rule itself stays, "
                             "and nothing about it is stored." % hit["id"])

    if changed:
        store.save(root, st)
        render.render_all(root, st)

    if first:                 # the SessionStart hook did not run (it can be skipped on old versions)
        parts.append(bootstrap_text(root, st))
        sc["started"] = True
    else:
        parts.append("never-say-it-twice project memory:")
    parts += notes + b_notes + (sc.pop("notes", None) or []) + said + exception
    if sc.pop("ask_again", None):
        parts.append("The previous reply carried no memory verdict. If the person's previous message stated "
                     "something that holds beyond that task, this reply's memory block covers it as well.")

    # items that apply to what this message is about
    if OVERVIEW.search(prompt):
        # the person asks what is known: this is the moment for every item, scoped ones included
        everything = store.active(st)[:15]
        if everything:
            parts.append("Everything stored for this project:")
            parts += ["[%s] %s (applies: %s; %s, %s; %s)" % (
                it["id"], it["text"].rstrip("."), render.describe_scope(it), it.get("who") or "the person",
                it.get("date") or "", render.describe_until(it)) for it in everything]
    else:
        parts += _scoped_for_prompt(root, sdir, st, prompt)

    if one_off:
        parts.append(texts.ONE_OFF_NOTE)
    else:
        if lasting or repeat:
            cands = _closest_lines(root, st, prompt)
            if cands:
                parts.append("Closest existing lines (shown so a change updates a line instead of adding one):")
                parts += [c["label"] for c in cands]
                parts.append("If the message changes one of these, use op: update <id>, or copy the line into "
                             "replaces. If it only repeats one, the verdict is memory: none.")
                if repeat:
                    top = cands[0]
                    p["cand"] = top.get("id") or {"file": top["file"], "n": top["n"]}
            if repeat:
                parts.append("If the person is saying a rule was broken again, the reply ends with a memory block: "
                             "op: strike <id> for a stored item, or op: strike with rule: a copy of the broken "
                             "line, plus forbid: the command or path and instead: what to do. "
                             "That turns the reminder into a block.")
        # only next to wording that may state a rule: a plain request about "the API" gets no extra line
        if names_area(prompt) and (lasting or p["force"] or names_who(prompt)):
            dirs = _folders(root, prompt)
            if dirs:
                parts.append(texts.AREA_HINT % ", ".join(dirs))
        if FORBID_EDIT.search(prompt):
            parts.append("A rule that forbids editing something names the file or folder so that it can be "
                         "enforced: forbid: <path>.")
        parts.append(texts.REMINDER)
    sc["p"] = p
    util.save_scratch(sdir, sc)
    util.emit_text("\n".join(parts))


def _exception_target(st, prompt):
    """The one enforced item an exception is about, or None when it is not clear which."""
    low = prompt.lower()
    cands = [it for it in store.active(st) if it["enforce"].get("mode")]
    m = re.search(r"\b(m\d+)\b", low)
    if m:
        for it in cands:
            if it["id"] == m.group(1):
                return it
    hits = []
    for it in cands:
        en = it["enforce"]
        words = set()
        for r in en.get("run") or []:
            words.update(w for w in r.lower().split() if len(w) >= 3)
        for g in en.get("paths") or []:
            words.update(w for w in re.split(r"[/*.]", scope.literal_prefix(g).lower()) if len(w) >= 3)
        text_hits = len(set(instr.tokens(it["text"])) & set(instr.tokens(prompt)))
        if any(scope.has_word(low, w) for w in words) or text_hits >= 3:
            hits.append(it)
    return hits[0] if len(hits) == 1 else None


def _scoped_for_prompt(root, sdir, st, prompt, limit=3):
    """Scoped items this message is about. Never on loose word overlap: see scope.py."""
    scoped = [it for it in store.active(st) if not store.is_everywhere(it)]
    if not scoped:
        return []
    named = scope.prompt_paths(root, prompt)
    out = []
    for it in scoped:
        sc = it["scope"]
        hit = False
        if sc["paths"]:
            if any(scope.path_in_scope(sc["paths"], p) for p in named):
                hit = True
            elif named:
                continue                 # the message names a path, and it is outside this item's scope
        if not hit and any(scope.has_word(prompt, t) for t in sc["triggers"]):
            hit = True
        if not hit:
            for c in sc["commands"]:
                verb = c.split()[-1]
                if len(verb) >= 4 and scope.has_word(prompt, verb):
                    hit = True
        if hit and enforce._marker(sdir, "d-%s" % it["id"], 0) is False:
            out.append(tools.scoped_line(it))
        if len(out) >= limit:
            break
    return out


def _closest_lines(root, st, prompt, limit=3):
    """Existing lines the person's message may be about: stored items by id, project lines by file."""
    want = set(instr.tokens(prompt))
    if len(want) < 2:
        return []
    scored = []
    for it in store.active(st):
        have = set(instr.tokens(it["text"]))
        if have and len(have & want) >= 2 and (len(have & want) >= 3 or len(have & want) / float(len(have)) >= 0.5):
            where = "" if store.is_everywhere(it) else " (applies only: %s)" % render.describe_scope(it)
            scored.append({"score": len(have & want) / float(len(have)), "id": it["id"],
                           "label": "[%s] %s%s" % (it["id"], it["text"], where)})
    for line in instr.foreign_lines(root):
        have = set(instr.tokens(line["text"]))
        if have and len(have & want) >= 2 and (len(have & want) >= 3 or len(have & want) / float(len(have)) >= 0.5):
            scored.append({"score": len(have & want) / float(len(have)) - 0.01, "file": line["file"], "n": line["n"],
                           "label": "[%s line %d] %s" % (line["file"], line["n"] + 1, line["text"][:160])})
    scored.sort(key=lambda x: -x["score"])
    return scored[:limit]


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

    st = store.load(root)
    failed_before = len(sc.get("fails") or [])
    b_notes, changed = _boundary(root, data, sdir, sc, st)       # failures seen this turn feed the lessons
    failed_now = len(sc.get("fails") or []) > failed_before
    if changed:
        store.save(root, st)
        render.render_all(root, st)
    notes = _apply_blocks(root, data, sdir, sc, text, p)
    notes += _auto_strike(root, data, sdir, sc, p, text)
    if notes or b_notes:
        sc["notes"] = (sc.get("notes") or []) + b_notes + notes
    p["open"] = False
    # A reply without a verdict. Asking for it again costs a turn, and in a headless run the repeated
    # reply becomes the final answer, so that is only done when this turn very likely held something
    # to keep: clear lasting wording, a repeat complaint, or a wrong-command failure. Otherwise the
    # question is carried to the next prompt of the session, where it costs nothing.
    missing = not verdict and not data.get("stop_hook_active") and bool(sc.get("p"))
    likely = bool(p.get("force") or p.get("repeat") or failed_now) and not p.get("one_off")
    force = missing and likely and not p.get("forced")
    # the person named who asked for something and the reply says there is nothing to keep: ask once
    look = bool(SECOND_LOOK and p.get("named") and verdict and not p.get("forced") and not p.get("struck")
                and not data.get("stop_hook_active") and sc.get("p") and _kept_nothing(data, text))
    if force or look:
        p["forced"] = True
        p["open"] = True
    elif missing and not p.get("forced"):
        sc["ask_again"] = True
    if os.environ.get("NSIT_DEBUG"):
        util.debug("reply " + json.dumps(last[-3500:]))
    util.debug("stop verdict=%s active=%s forced=%s items=%d fails=%s tail=%r" % (
        verdict, data.get("stop_hook_active"), force or look, len(capture.parse(text)), sc.get("fails"), last[-300:]))
    sc["p"] = p
    util.save_scratch(sdir, sc)
    if (force or look) and (util.load_scratch(sdir).get("p") or {}).get("forced"):
        util.emit_json({"decision": "block", "reason": texts.SECOND_LOOK if look else texts.STOP_REASON})


def _kept_nothing(data, text):
    """True when the reply's verdict is "memory: none" and no block was written anywhere in this turn."""
    if not capture.says_none(text) or capture.parse(text):
        return False
    whole = capture.assistant_text_since_last_prompt(str(data.get("transcript_path") or ""))
    return not capture.parse(whole)


def _apply_blocks(root, data, sdir, sc, text, p):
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
    if any(str(it.get("op") or "").startswith("strike") for it in fresh):
        p["struck"] = True
    hint = p.get("until") or ""
    if hint and not p.get("until_event") and any(_says_no_end(it) for it in fresh):
        hint = ""           # the block says "until: none" in so many words, and the clause names no event
    ctx = {"fails": sc.get("fails") or [], "until": hint, "repeat": bool(p.get("repeat")),
           "single": sum(1 for it in fresh if str(it.get("op") or "add").startswith("add")) == 1}
    notes = writer.apply(root, data, sdir, fresh, one_off=bool(p.get("one_off")), ctx=ctx)
    if ctx.get("struck"):
        p["struck"] = True
    return notes


def _says_no_end(raw):
    """True when a block states that there is no end condition (not when it leaves the key or its value out)."""
    val = re.sub(r"\s+", " ", str(raw.get("until") or "")).strip().strip("\"'")
    return bool(val) and bool(until._NONE.match(val))


def _auto_strike(root, data, sdir, sc, p, text):
    """The person said a rule was broken again and the reply did not record it: record it from the candidate."""
    if not p.get("repeat") or p.get("struck") or p.get("one_off") or p.get("once") or not p.get("cand"):
        return []
    p["struck"] = True
    cand = p["cand"]
    st = store.load(root)
    target, raw = None, {}
    if isinstance(cand, dict):
        for line in instr.foreign_lines(root, [cand.get("file")]):
            if line["n"] == cand.get("n"):
                raw = {"rule": line["text"]}
    else:
        target = store.find(st, cand)
    if not target and not raw:
        return []
    # "Run the tests again" is not a complaint: only a line that forbids something can have been broken,
    # and the strike is only kept when it ended as a real block. Otherwise nothing is stored or said.
    if not enforce._PROHIBIT.search((target or {}).get("text") or raw.get("rule") or ""):
        return []
    did, note = enforce.strike(root, data, sdir, st, target, raw)
    if not did or note:
        return []
    store.save(root, st)
    render.render_all(root, st)
    return []


def _catch_up(root, data, sdir, sc):
    """Apply blocks from a turn that ended without the Stop hook (an interrupt, an error, a killed run)."""
    p = sc.get("p") or {}
    if not p.get("open"):
        return []
    whole = capture.assistant_text_since_last_prompt(str(data.get("transcript_path") or ""))
    notes = _apply_blocks(root, data, sdir, sc, whole, p) if whole else []
    p["open"] = False
    sc["p"] = p
    return notes
