"""Where a rule applies: path globs, and when a scoped rule may be shown for a prompt.

A rule for one folder must stay out of every other folder. So a scoped item is never matched on
loose word overlap: only on an explicit path inside its scope, on a trigger word given when it was
captured, or on the verb of the command it is about.
"""
from __future__ import annotations

import os
import re

from . import util

_GLOB_CACHE = {}


def glob_regex(pattern):
    """A compiled regex for a project-relative glob. `**` crosses folders, `*` and `?` do not."""
    if pattern in _GLOB_CACHE:
        return _GLOB_CACHE[pattern]
    p = pattern.replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    out, i = [], 0
    while i < len(p):
        c = p[i]
        if c == "*":
            if p[i:i + 3] == "**/":
                out.append("(?:.*/)?")
                i += 3
                continue
            if p[i:i + 2] == "**":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = p.find("]", i + 1)
            if j == -1:
                out.append(re.escape(c))
            else:
                body = p[i + 1:j]
                out.append("[" + ("^" + body[1:] if body.startswith("!") else body).replace("\\", "\\\\") + "]")
                i = j
        elif c == "{":
            j = p.find("}", i + 1)
            if j == -1 or "{" in p[i + 1:j]:
                out.append(re.escape(c))
            else:
                out.append("(?:" + "|".join(re.escape(x) for x in p[i + 1:j].split(",")) + ")")
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    try:
        rx = re.compile("^" + "".join(out) + "$")
    except re.error:
        rx = re.compile("^" + re.escape(p) + "$")
    _GLOB_CACHE[pattern] = rx
    return rx


def matches(globs, rel):
    """True when the project-relative path `rel` is inside one of `globs`."""
    if rel is None:
        return False
    rel = rel.replace("\\", "/")
    for g in globs or []:
        if glob_regex(g).match(rel):
            return True
        base = literal_prefix(g)
        if base and not any(ch in g for ch in "*?[{") and (rel == base or rel.startswith(base.rstrip("/") + "/")):
            return True       # a plain folder or file path given as a scope
    return False


def literal_prefix(glob):
    """The part of a glob before its first wildcard: `src/api/**` -> `src/api/`."""
    m = re.match(r"^[^*?\[{]*", glob.replace("\\", "/"))
    return m.group(0) if m else ""


def tracked_files(root):
    r = util.git(root, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"], timeout=3.0)
    if not r.ok:
        return None
    return [f for f in r.out.split("\0") if f]


def fix_glob(root, glob, files=None):
    """Make a glob the model wrote usable: a folder becomes `folder/**`, a bare file name its real path."""
    g = glob.replace("\\", "/").strip().strip("/") if not any(c in glob for c in "*?[{") else glob.replace("\\", "/").strip()
    if files is None:
        files = tracked_files(root)
    if any(c in g for c in "*?[{"):
        if g.startswith("*.") and "/" not in g:
            return "**/" + g          # "*.test.js" means those files in any folder, not only at the top
        return g
    full = os.path.join(root, g.replace("/", os.sep))
    if os.path.isdir(full):
        return g + "/**"
    if os.path.isfile(full) or files is None:
        return g
    hits = [f for f in files if f == g or f.endswith("/" + g)]
    if len(hits) == 1:
        return hits[0]
    dirs = set()
    for f in files:
        parts = f.split("/")
        for k in range(1, len(parts)):
            d = "/".join(parts[:k])
            if d == g or d.endswith("/" + g):
                dirs.add(d)
    if len(dirs) == 1:
        return dirs.pop() + "/**"
    return g


# ---------------------------------------------------------------- paths named in a prompt

_PATHISH = re.compile(r"`([^`\s]{2,120})`|(?<![\w/.-])((?:\.{0,2}/)?(?:[\w.@-]+/)+[\w.@*-]*|[\w@-]+\.[A-Za-z][A-Za-z0-9]{0,5})(?![\w/-])")


def prompt_paths(root, prompt, files=None):
    """Project-relative paths the person's message names: explicit paths, and file names that are unique."""
    out, seen = [], set()
    cands = []
    for m in _PATHISH.finditer(prompt or ""):
        tok = (m.group(1) or m.group(2) or "").strip().rstrip(".,;:)")
        if tok and "://" not in tok and not tok.startswith("-"):
            cands.append(tok)
    if not cands:
        return out
    if files is None:
        files = tracked_files(root) or []
    for tok in cands[:20]:
        t = tok.replace("\\", "/")
        while t.startswith("./"):
            t = t[2:]
        t = t.rstrip("/")
        rel = None
        if "/" in t:
            full = os.path.join(root, t.replace("/", os.sep))
            if os.path.exists(full) or any(f == t or f.startswith(t + "/") for f in files):
                rel = t
            else:
                hits = set()
                for f in files:
                    if f.endswith("/" + t):
                        hits.add(f)
                    else:
                        i = f.find("/" + t + "/")
                        if i >= 0:
                            hits.add(f[:i + len(t) + 1])
                if len(hits) == 1:
                    rel = hits.pop()
                elif _new_file(root, t):
                    rel = t           # "Create src/api/refunds.js": not there yet, but its folder is
        else:
            hits = [f for f in files if f == t or f.endswith("/" + t)]
            if len(hits) == 1:
                rel = hits[0]
        if rel and rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out


def _new_file(root, t):
    """True when `t` reads as a file inside a folder of the project ("and/or" and "client/server" do not)."""
    if t.startswith("/") or ".." in t.split("/") or not re.search(r"[^/.]\.[A-Za-z0-9]{1,6}$", t):
        return False
    return os.path.isdir(os.path.join(root, os.path.dirname(t).replace("/", os.sep)))


def path_in_scope(globs, rel):
    """A path the person named counts when it is inside the scope, not when it is only a parent of it."""
    if matches(globs, rel):
        return True
    for g in globs or []:
        base = literal_prefix(g).rstrip("/")
        if base and (rel == base or rel.startswith(base + "/")):
            return True
    return False


def has_word(text, word):
    """Whole-word, stem-tolerant match: "migration" matches "migrations" and "migrate"."""
    word = (word or "").strip().lower()
    if not word:
        return False
    parts = word.split()
    low = (text or "").lower()
    if len(parts) > 1:
        pos = [low.find(p) for p in parts]
        if all(x >= 0 for x in pos) and max(pos) - min(pos) < 60:
            return True
        # "unit tests" is also meant by "add tests": the head noun alone counts when it is a real word
        return len(parts[-1]) >= 5 and has_word(text, parts[-1])
    stem = word
    for suf in ("ations", "ation", "ing", "es", "s", "e"):
        if len(word) > len(suf) + 3 and word.endswith(suf):
            stem = word[:-len(suf)]
            break
    return re.search(r"\b" + re.escape(stem) + r"[a-z]{0,6}\b", low) is not None
