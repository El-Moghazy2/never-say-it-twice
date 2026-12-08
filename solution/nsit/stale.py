"""Notices when an instruction has gone stale because the code moved.

An instruction that names `scripts/seed-db.sh` is wrong the day that script is renamed, and a
stale instruction usually wins over the code in front of the model. So at session start, and
after a move or delete, every path named by a stored item or by a line of the instruction files
is checked against the repository:

  - a path counts as stale only if it is missing now and existed before (git history), so an
    example path that never existed is not reported;
  - when git shows exactly one place it moved to, the path is rewritten in place and the change
    is recorded in the archive (the person accepts every change the plugin makes);
  - otherwise the item is marked for review and Claude is asked to fix or drop that line.

At most three reports per sweep.
"""
from __future__ import annotations

import json
import os
import re

from . import instr, scope, store, util

_TICK = re.compile(r"`([^`\s]{2,120})`")
_PATH = re.compile(r"(?<![\w/.-])((?:\.{0,1}/)?(?:[\w.@-]+/)+[\w.@-]*[\w@-]|[\w@-]+\.(?:sh|js|ts|tsx|jsx|py|rb|go|rs|java|json|ya?ml|toml|md|sql|html|css))(?![\w/-])")
_NPM_RUN = re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+([A-Za-z0-9:_-]{1,40})|(test|start|build|lint)\b)")
_MAKE = re.compile(r"\bmake\s+([A-Za-z0-9:_-]{1,40})")
_OLD_DATE = re.compile(r"\b(?:until|through|till|before|by|ends?(?: on)?)\s*:?\s*(20\d\d-\d\d-\d\d)\b", re.I)


_FIX = ("The person accepts corrections to outdated instruction lines, so this is fixed without asking: once it "
        "is clear what works instead, the reply ends with a memory block whose replaces: is a copy of that line "
        "and whose rule: is the corrected instruction. Its why: says what was wrong with the old line.")


def why_wrong(root, text):
    """What this module's own check finds wrong with an instruction line, as a reason to keep, or "".

    Used when a corrected line arrives without a reason: the check that reported the line already
    knows why it was wrong, so the record does not have to say "not stated".
    """
    m = _NPM_RUN.search(text or "")
    if m:
        scripts = _package_scripts(root)
        if scripts is not None and (m.group(1) or m.group(2)) not in scripts:
            return "`%s` is not a script in package.json" % m.group(0)
    mk = _MAKE.search(text or "")
    if mk and not any(os.path.isfile(os.path.join(root, n)) for n in ("Makefile", "makefile", "GNUmakefile")):
        return "`%s` cannot run, this project has no Makefile" % mk.group(0)
    return ""


def _path_tokens(text):
    out = []
    for m in _TICK.finditer(text or ""):
        t = m.group(1).strip().rstrip(".,;:")
        if ("/" in t or re.search(r"\.[A-Za-z0-9]{1,5}$", t)) and "://" not in t and " " not in t and "*" not in t \
                and not t.startswith(("-", "$", "@", "http")):
            out.append(t)
    for m in _PATH.finditer(text or ""):
        t = m.group(1).rstrip(".,;:")
        if "://" not in t and t not in out and not t.startswith(("-", "$", "@")):
            out.append(t)
    clean = []
    for t in out:
        t = t.replace("\\", "/")
        while t.startswith("./"):
            t = t[2:]
        t = t.rstrip("/")
        if t and not t.startswith(("/", "~", "..")) and t not in clean:
            clean.append(t)
    return clean[:8]


def _exists(root, rel):
    return os.path.exists(os.path.join(root, rel.replace("/", os.sep)))


def _existed(root, rel):
    """True when git knows this path from before (tracked in HEAD, or in the history)."""
    if util.git(root, ["cat-file", "-e", "HEAD:" + rel]).ok:
        return True
    r = util.git(root, ["log", "-1", "--format=%h", "--", rel], timeout=3.0)
    return bool(r.ok and r.out.strip())


def _renames(root):
    """{old path: new path} from committed, staged and plain (unstaged) moves."""
    out = {}
    r = util.git(root, ["log", "-M", "--diff-filter=R", "--name-status", "--format=", "-n", "200"], timeout=4.0)
    if r.ok:
        for line in r.out.split("\n"):
            parts = line.split("\t")
            if len(parts) == 3 and parts[0].startswith("R") and parts[1] not in out:
                out[parts[1]] = parts[2]
    r = util.git(root, ["diff", "--cached", "-M", "--name-status", "--diff-filter=R"])
    if r.ok:
        for line in r.out.split("\n"):
            parts = line.split("\t")
            if len(parts) == 3:
                out[parts[1]] = parts[2]
    gone = util.git(root, ["ls-files", "--deleted"])
    new = util.git(root, ["ls-files", "--others", "--exclude-standard"])
    if gone.ok and new.ok:
        news = [n for n in new.out.split("\n") if n.strip()]
        for old in [g for g in gone.out.split("\n") if g.strip()]:
            hits = [n for n in news if os.path.basename(n) == os.path.basename(old)]
            if len(hits) == 1:
                out[old] = hits[0]
    return out


def _moved_to(root, rel, renames):
    """Where a missing path went, or None when git gives no single answer."""
    seen = set()
    cur = rel
    while cur in renames and cur not in seen:
        seen.add(cur)
        cur = renames[cur]
    if cur != rel and _exists(root, cur):
        return cur
    prefix = rel.rstrip("/") + "/"                  # a folder: every file under it moved to the same new folder
    targets = set()
    for old, new in renames.items():
        if old.startswith(prefix):
            tail = old[len(prefix):]
            if new.endswith("/" + tail):
                targets.add(new[:-len(tail) - 1])
            else:
                targets.add(None)
    targets.discard(None)
    if len(targets) == 1:
        t = targets.pop()
        if _exists(root, t):
            return t
    return None


def _replace_path(text, old, new):
    return re.sub(r"(?<![\w/.-])" + re.escape(old) + r"(?![\w-])", lambda _m: new, text)


def sweep(root, data, sdir, st):
    """Check every named path. Returns (notes for Claude, whether the state changed)."""
    notes, changed, reports = [], False, 0
    if not util.git(root, ["rev-parse", "--git-dir"]).ok:
        return notes, changed
    renames = None

    for it in store.active(st):
        globs = it["scope"]["paths"] + (it["enforce"].get("paths") or [])
        named = _path_tokens(it["text"]) + [scope.literal_prefix(g).rstrip("/") for g in globs]
        named = [n for n in dict.fromkeys(named) if n]
        for rel in named:
            if _exists(root, rel) or not _existed(root, rel):
                continue
            if renames is None:
                renames = _renames(root)
            new = _moved_to(root, rel, renames)
            if new:
                old_text = it["text"]
                it["text"] = _replace_path(it["text"], rel, new)
                it["scope"]["paths"] = [_replace_path(g, rel, new) for g in it["scope"]["paths"]]
                it["enforce"]["paths"] = [_replace_path(g, rel, new) for g in it["enforce"].get("paths") or []]
                # "do instead" is shown when a call is denied: it must not point at the old place
                it["enforce"]["instead"] = _replace_path(it["enforce"].get("instead") or "", rel, new)
                if old_text != it["text"]:
                    it["history"].append({"date": util.today(), "was": old_text,
                                          "note": "`%s` moved to `%s`" % (rel, new)})
                if it.get("status") == "suspect":
                    it["status"] = "active"
                    it.pop("suspect", None)
                changed = True
                notes.append("[%s] named `%s`, which moved to `%s`; the item was updated to the new path." % (
                    it["id"], rel, new))
            elif it.get("status") != "suspect" and reports < 3:
                it["status"] = "suspect"
                it["suspect"] = "`%s` no longer exists" % rel
                changed = True
                reports += 1
                notes.append("[%s] names `%s`, which no longer exists: %s If the rule should point somewhere else "
                             "or is no longer needed, the reply ends with a memory block: op: update %s (with the "
                             "new wording) or op: end %s." % (it["id"], rel, it["text"].rstrip(".") + ".",
                                                               it["id"], it["id"]))

    scripts = None
    for line in instr.foreign_lines(root):
        if reports >= 3:
            break
        text, where = line["text"], "%s line %d" % (line["file"], line["n"] + 1)
        folder = instr.folder_of(line["file"])
        for rel in _path_tokens(text):
            if folder and _exists(root, folder + "/" + rel):
                continue                 # a folder's own file names paths from that folder
            if _exists(root, rel) or not _existed(root, rel):
                continue
            if renames is None:
                renames = _renames(root)
            new = _moved_to(root, rel, renames)
            if new and _rewrite_line(root, line, rel, new):
                st.setdefault("removed_lines", []).append(
                    {"date": util.today(), "was": text[:160], "file": line["file"],
                     "note": "`%s` moved to `%s`; the line was updated" % (rel, new)})
                changed = True
                notes.append("%s named `%s`, which moved to `%s`; the line was updated." % (where, rel, new))
            else:
                reports += 1
                notes.append("%s names `%s`, which no longer exists: \"%s\" If a change made that line wrong, the "
                             "reply ends with a memory block whose replaces: is a copy of that line and whose rule: "
                             "is the corrected instruction." % (where, rel, text[:140]))
            break
        # a folder's own file may mean that folder's package.json or Makefile, which is not checked here
        nested = bool(folder)
        m = _NPM_RUN.search(text)
        if m and reports < 3 and not nested:
            if scripts is None:
                scripts = _package_scripts(root)
            name = m.group(1) or m.group(2)
            if scripts is not None and name not in scripts:
                reports += 1
                notes.append("%s tells to run the package script `%s`, which is not in package.json: \"%s\" %s%s" % (
                    where, name, text[:140], _related(root, name), _FIX))
        mk = _MAKE.search(text)
        if mk and reports < 3 and not nested and not any(os.path.isfile(os.path.join(root, n)) for n in ("Makefile", "makefile", "GNUmakefile")):
            reports += 1
            notes.append("%s tells to run `make %s`, but this project has no Makefile: \"%s\" %s%s" % (
                where, mk.group(1), text[:140], _related(root, mk.group(1)), _FIX))
        d = _OLD_DATE.search(text)
        if d and d.group(1) < util.today() and reports < 3:
            reports += 1
            notes.append("%s has a date that has passed (%s): \"%s\" If it no longer applies, the reply ends with a "
                         "memory block: op: end, rule: a copy of that line." % (where, d.group(1), text[:140]))
    return notes, changed


def _related(root, word):
    """Files whose name holds the word of a missing script ("test" -> scripts/run-tests.sh): where to look first."""
    word = (word or "").lower().split(":")[0]
    if len(word) < 3:
        return ""
    hits = [f for f in (scope.tracked_files(root) or [])
            if word in os.path.basename(f).lower() and not f.startswith(("node_modules/", ".git/"))][:3]
    scripts = sorted(_package_scripts(root) or [])[:6]
    out = ""
    if hits:
        out += "Files that may be what is meant: %s. " % ", ".join("`%s`" % h for h in hits)
    if scripts:
        out += "Package scripts that do exist: %s. " % ", ".join(scripts)
    return out


def _rewrite_line(root, line, old, new):
    path = os.path.join(root, line["file"].replace("/", os.sep))
    txt = util.read_text(path)
    if txt is None:
        return False
    lines = txt.split("\n")
    n = line["n"]
    if n >= len(lines) or old not in lines[n]:
        return False
    lines[n] = _replace_path(lines[n], old, new)
    return util.write_text(path, "\n".join(lines))


def _package_scripts(root):
    txt = util.read_text(os.path.join(root, "package.json"))
    if not txt:
        return None
    try:
        return set((json.loads(txt).get("scripts") or {}).keys())
    except Exception:
        return None


def _script_existed(root, name):
    r = util.git(root, ["log", "-1", "--format=%h", "-S", '"%s"' % name, "--", "package.json"], timeout=3.0)
    return bool(r.ok and r.out.strip())
