"""End conditions: when a rule stops applying.

"Leave that page alone until the redesign is merged" has to end by itself. Models are poor at
noticing that a deferred condition has come true, so code does it:

  - the condition is resolved against the real repository when the rule is captured
    (which branch is "the redesign"? which tag is "2.3"?), not left as the model's guess;
  - it is armed: a baseline is recorded (target branch tip, branch tip, existing tags), and the
    condition only counts as met by something that happened after that baseline;
  - it is checked with read-only git at every session start, on every prompt and before any block;
  - an error means "unknown", never "met", and an unknown condition never hard-blocks.

Types: none, date, merged <branch>, released <version|next>, gone <path>, exists <path>,
said "<the person's words>" (ends when the person says it happened, or when it can later be
resolved to one of the typed conditions).
"""
from __future__ import annotations

import os
import re

from . import util

_NONE = re.compile(r"^(none|no|never|n/?a|-|no end( set)?|forever|permanent(ly)?|not stated|always)?\.?$", re.I)
_DATE = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
_VERSION = re.compile(r"\bv?(\d+)\.(\d+)(?:\.(\d+))?\b")
_RELEASE_WORD = re.compile(r"\b(releas\w*|tag(ged)?|version|launch\w*)\b", re.I)
_NEXT_RELEASE = re.compile(r"\b(next|the|a|this|upcoming)\s+release\b|\brelease\s+(ships|is out|goes out|is cut|lands)\b", re.I)
_GONE_WORD = re.compile(r"\b(removed|deleted|gone|dropped|retired)\b", re.I)
_EXISTS_WORD = re.compile(r"\b(exists|added|created|lands|is there|in place)\b", re.I)
_PRE = re.compile(r"(-|\.)?(rc|alpha|beta|pre|dev|snapshot)\.?\d*$", re.I)

_FILLER = set("""until once after when while as soon the a an is are was has have been be gets got get it this that
merged merge merges lands landed land in into to branch branches done finished complete completed pr pull request
ships shipped ship released release releases goes out live we they our of on for and or then by with from at
main master trunk develop version tag tagged feature work new old all any""".split())

DONE_WORD = re.compile(r"\b(merged|landed|shipped|released|done|finished|completed?|is in|are in|is live|went out|"
                       r"is out|deployed|closed|gone|removed|deleted|passed|is over|went live|wrapped up|tagged)\b", re.I)
# more ways a person says that it happened ("QA signed off", "the freeze is lifted"). Kept apart from
# DONE_WORD, which also decides how a condition with a version in it is read (see _resolve).
_SAID_DONE = re.compile(r"\b(ended|launched|approved|lifted|signed off)\b", re.I)
_NEGATION = re.compile(r"\b(not|isn'?t|hasn'?t|haven'?t|wasn'?t|never|yet|no)\b", re.I)
_FUTURE = re.compile(r"\b(once|when|after|if|until|as soon as|before|will|going to|should|whether|unless)\b", re.I)
# "almost done", "the merge is planned for Friday": not done yet ("merged, as planned" is done)
_HEDGE = re.compile(r"\b(almost|nearly|not quite|about to|close to|half|partly|mostly|(?<!as )soon|(?<!as )planned|"
                    r"(?<!as )scheduled|pending|waiting)\b", re.I)
_TINY = set("""until till once after when while as soon the an is are was were has have had been be gets got get it its
this that these those in into to we they our my your of on for and or then by with from at all any""".split())


# ---------------------------------------------------------------- git helpers

def _sha(root, ref):
    r = util.git(root, ["rev-parse", "--verify", "--quiet", "--short=12", ref + "^{commit}"])
    return r.out.strip() if r.ok and r.out.strip() else None


def _exists_obj(root, sha):
    return bool(sha) and util.git(root, ["cat-file", "-e", sha + "^{commit}"]).ok


def _ancestor(root, a, b):
    """True/False when git can answer whether `a` is an ancestor of `b`; None when it cannot."""
    r = util.git(root, ["merge-base", "--is-ancestor", a, b])
    if r.code == 0:
        return True
    if r.code == 1:
        return False
    return None


def branches(root):
    r = util.git(root, ["for-each-ref", "--format=%(refname:short)", "refs/heads", "refs/remotes"])
    if not r.ok:
        return []
    names = []
    for n in r.out.split("\n"):
        n = n.strip()
        if not n or n.endswith("/HEAD"):
            continue
        n = re.sub(r"^origin/", "", n)
        if n not in names:
            names.append(n)
    return names


def tags(root):
    r = util.git(root, ["for-each-ref", "--format=%(refname:short)", "refs/tags"])
    return [t.strip() for t in r.out.split("\n") if t.strip()][:500] if r.ok else []


def current_branch(root):
    r = util.git(root, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    return r.out.strip() if r.ok else ""


def target_branch(root, watched=""):
    """The branch a merge lands in: the one checked out (if it is not the watched one), else the default."""
    cands = []
    cur = current_branch(root)
    if cur and cur != watched:
        cands.append(cur)
    r = util.git(root, ["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"])
    if r.ok and r.out.strip():
        cands.append(re.sub(r"^origin/", "", r.out.strip()))
    cands += ["main", "master"]
    r = util.git(root, ["config", "--get", "init.defaultBranch"])
    if r.ok and r.out.strip():
        cands.append(r.out.strip())
    for c in cands:
        if c and c != watched and _sha(root, "refs/heads/" + c):
            return c
    return ""


def _version(text):
    m = _VERSION.search(text or "")
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def keywords(text):
    """The distinctive words of a condition: what is left after the filler ("until the ... is merged")."""
    out = []
    for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9._/-]*", (text or "").lower()):
        w = w.strip("./-")
        if len(w) >= 3 and w not in _FILLER and w not in out:
            out.append(w)
    return out


# ---------------------------------------------------------------- capture

def from_text(root, text, item=None):
    """Turn the words of an end condition into a stored, armed condition."""
    text = re.sub(r"\s+", " ", (text or "")).strip().strip("\"'")
    if _NONE.match(text):
        return {"type": "none", "arg": "", "text": "", "base": {}}
    m = _DATE.search(text)
    if m:
        return {"type": "date", "arg": m.group(1), "text": text, "base": {}}
    resolved = _resolve(root, text)
    if resolved:
        return resolved
    target = target_branch(root)
    return {"type": "said", "arg": "", "text": text,
            "base": {"target": target, "base": _sha(root, "refs/heads/" + target) if target else None,
                     "tags": tags(root)}}


def _resolve(root, text):
    """A typed condition for `text`, or None when the repository gives no single clear answer."""
    words = keywords(text)
    low = text.lower()
    # an explicit form: "merged <branch>", "branch-merged <branch>", "released 2.3", "gone <path>"
    m = re.match(r"^(?:branch[- ])?merged[: ]+(\S+)$", low)
    names = branches(root)
    if m and m.group(1) in [n.lower() for n in names]:
        return _merged(root, [n for n in names if n.lower() == m.group(1)][0], text)
    # a branch whose name holds a distinctive word of the condition
    hits = []
    for n in names:
        nl = n.lower()
        if any(w == nl or w in re.split(r"[/_.-]", nl) or (len(w) >= 5 and w in nl) for w in words):
            hits.append(n)
    cur = current_branch(root)
    default = target_branch(root)
    hits = [h for h in hits if h not in (default,) or h == cur]
    if len(hits) == 1 and hits[0] != default:
        return _merged(root, hits[0], text)
    # a version or "the next release"
    ver = _version(text)
    if ver and (_RELEASE_WORD.search(text) or DONE_WORD.search(text) or re.search(r"\bships?\b", low)):
        return {"type": "released", "arg": "%d.%d.%d" % ver if ver[2] else "%d.%d" % ver[:2], "text": text,
                "base": {"tags": tags(root)}}
    if _NEXT_RELEASE.search(text) or (_RELEASE_WORD.search(text) and not hits):
        return {"type": "released", "arg": "next", "text": text, "base": {"tags": tags(root)}}
    # a path that should disappear or appear
    for tok in re.findall(r"`([^`\s]+)`|((?:[\w.@-]+/)+[\w.@-]+|[\w@-]+\.[A-Za-z][A-Za-z0-9]{0,5})", text):
        p = (tok[0] or tok[1]).strip("/")
        full = os.path.join(root, p.replace("/", os.sep))
        if _GONE_WORD.search(text) and os.path.exists(full):
            return {"type": "gone", "arg": p, "text": text, "base": {"existed": True}}
        if _EXISTS_WORD.search(text) and not os.path.exists(full) and "/" in p:
            return {"type": "exists", "arg": p, "text": text, "base": {"absent": True}}
    return None


def _merged(root, ref, text):
    target = target_branch(root, watched=ref)
    tip = _sha(root, "refs/heads/" + ref) or _sha(root, "refs/remotes/origin/" + ref)
    base = _sha(root, "refs/heads/" + target) if target else None
    return {"type": "merged", "arg": ref, "text": text, "base": {"target": target, "base": base, "tip": tip}}


# ---------------------------------------------------------------- evaluation

def refresh(root, item):
    """Re-resolve a free-text condition (the branch may exist by now) and keep a branch tip current.

    Returns True when the item changed and the state should be saved.
    """
    un = item.get("until") or {}
    changed = False
    if un.get("type") == "said" and un.get("text"):
        typed = _resolve(root, un["text"])
        if typed:
            item["until"] = typed
            return True
    if un.get("type") == "merged":
        tip = _sha(root, "refs/heads/" + un["arg"]) or _sha(root, "refs/remotes/origin/" + un["arg"])
        base = un.setdefault("base", {})
        if tip and tip != base.get("tip"):
            # the branch moved on: remember its tip so that it can still be found after it is deleted
            base["tip"] = tip
            changed = True
        if not base.get("target"):
            t = target_branch(root, watched=un["arg"])
            if t:
                base["target"] = t
                base["base"] = _sha(root, "refs/heads/" + t)
                changed = True
    return changed


def is_met(root, item):
    """(met, evidence). met is True, False, or None when git cannot tell."""
    un = item.get("until") or {}
    t, arg, base = un.get("type"), un.get("arg") or "", un.get("base") or {}
    if t in (None, "none", "said"):
        return False, ""
    if t == "date":
        return (util.today() > arg, "the date %s has passed" % arg)
    if t == "gone":
        if not base.get("existed"):
            return False, ""
        return (not os.path.exists(os.path.join(root, arg.replace("/", os.sep))), "`%s` is gone" % arg)
    if t == "exists":
        if not base.get("absent"):
            return False, ""
        return (os.path.exists(os.path.join(root, arg.replace("/", os.sep))), "`%s` now exists" % arg)
    if t == "released":
        now = tags(root)
        new = [x for x in now if x not in (base.get("tags") or []) and not _PRE.search(x)]
        if arg == "next":
            return (bool(new), "tag `%s` was created" % new[0] if new else "")
        want = _version(arg)
        for x in new:
            have = _version(x)
            if have and want and have >= want:
                return True, "tag `%s` was created" % x
        return False, ""
    if t == "merged":
        return _merged_met(root, arg, base)
    return False, ""


def _merged_met(root, ref, base):
    target = base.get("target") or target_branch(root, watched=ref)
    if not target or not _sha(root, "refs/heads/" + target):
        return None, ""
    live = _sha(root, "refs/heads/" + ref) or _sha(root, "refs/remotes/origin/" + ref)
    tip = live or (base.get("tip") if _exists_obj(root, base.get("tip")) else None)
    start = base.get("base") if _exists_obj(root, base.get("base")) else None
    tgt = "refs/heads/" + target
    if tip and start:
        ahead = _ancestor(root, tip, start)
        if ahead is None:
            return None, ""
        if ahead is False:                       # the branch had work that was not in the target at capture
            if _ancestor(root, tip, tgt) is True:
                return True, "branch `%s` is merged into `%s`" % (ref, target)
            # squash, rebase or cherry-pick: every file the branch changed now looks the same in the target
            mb = util.git(root, ["merge-base", tip, start])
            if mb.ok and mb.out.strip():
                files = util.git(root, ["diff", "--name-only", "-z", mb.out.strip(), tip])
                names = [f for f in files.out.split("\0") if f] if files.ok else []
                if 0 < len(names) <= 200:
                    same = util.git(root, ["diff", "--quiet", tip, tgt, "--"] + names, timeout=4.0)
                    if same.code == 0 and _sha(root, tgt) != start:
                        return True, "the changes of branch `%s` are in `%s` (squash merge)" % (ref, target)
    if start:
        subjects = util.git(root, ["log", "--format=%h %s", "-n", "50", start + ".." + tgt])
        if subjects.ok:
            for line in subjects.out.split("\n"):
                low = line.lower()
                if ("merge branch '%s'" % ref.lower()) in low or ("/%s" % ref.lower()) in low and "merge" in low:
                    return True, "commit %s" % line.strip()[:90]
            if not live:
                # the branch is gone and the target moved on: a commit that names it is the merge
                for line in subjects.out.split("\n"):
                    words = [w for w in re.split(r"[/_.-]", ref.lower()) if len(w) >= 4]
                    if line.strip() and words and all(w in line.lower() for w in words):
                        return True, "branch `%s` is gone and commit %s names it" % (ref, line.strip()[:80])
    if not tip:
        return None, ""
    return False, ""


# ---------------------------------------------------------------- the person saying it happened

def asserted(prompt, item):
    """Does the person's message say this item's condition has come true? "strong", "weak" or None.

    Strong: a statement (not a question, not negated, not about the future) with a completion word
    and the distinctive words of the condition. Only a strong match ends a rule without asking.
    """
    un = item.get("until") or {}
    if un.get("type") in (None, "none", "date"):
        return None
    keys = keywords((un.get("text") or "") + " " + (un.get("arg") or ""))
    keys = [k for k in keys if not _VERSION.fullmatch(k)] + (
        [".".join(str(x) for x in _version(un.get("arg") or un.get("text") or "")[:2])]
        if _version(un.get("arg") or un.get("text") or "") else [])
    cond = ((un.get("text") or "") + " " + (un.get("arg") or "")).lower()
    whole = False
    if not keys:
        # "until PR #42 is merged", "until the PR is merged": no distinctive word is left. Then the
        # numbers of the condition are the keys (421 is not 42), or else every word that is not tiny.
        keys = re.findall(r"(?<![\w.])\d+(?![\w.])", cond)
        if not keys:
            keys = [w for w in re.findall(r"[a-z]{2,}", cond) if w not in _TINY]
            if len(keys) < 2:
                return None                      # "until it is done": one common word says nothing
        whole = True
    best = None
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", prompt or ""):
        low = sentence.lower()
        hits = sum(1 for k in keys if (_whole(k, low) if whole else k in low))
        if not hits or (whole and hits < len(keys)):
            continue
        done = DONE_WORD.search(sentence)
        if not done:
            done = _SAID_DONE.search(sentence)
            # "approved" ends "until legal approves", but only hints at the end of "until it is merged"
            if done and not _word_in(done.group(0), cond):
                best = best or "weak"
                continue
        if not done:
            continue
        before = sentence[:done.start()]
        if "?" in sentence or _NEGATION.search(sentence) or _HEDGE.search(sentence) or _FUTURE.search(before):
            best = best or "weak"
            continue
        if hits >= min(2, len(keys)):
            return "strong"
        best = best or "weak"
    return best


def _word_in(done, cond):
    """True when the condition has the completion word itself, in any tense: "signed off" for "until QA
    signs off". As a whole word: "sign" is not in "redesign", "end" is not in "frontend"."""
    stem = re.sub(r"ed( off)?$", "", done.lower())
    return re.search(r"\b%s(e|e?s|ed|ing|al)?\b" % re.escape(stem), cond) is not None


def _whole(key, low):
    """A key as a whole word of the sentence; a longer word also by its stem ("lands": "landed").

    A number counts only as "#42" or after pr / issue / ticket: "42 seconds" is not pull request 42.
    """
    if key.isdigit():
        return re.search(r"(?:#|\b(?:pr|pull request|mr|issue|ticket|bug)\s*#?)%s(?!\d)" % key, low) is not None
    stem = re.sub(r"(ing|ed|es|s|e|d)$", "", key)
    if len(stem) < 4:
        return re.search(r"\b%s\b" % re.escape(key), low) is not None
    return re.search(r"\b%s[a-z]{0,4}\b" % re.escape(stem), low) is not None
