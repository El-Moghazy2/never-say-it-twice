"""The project's instruction files: CLAUDE.md, AGENTS.md, .claude/rules, and a folder's own CLAUDE.md.

The plugin owns one block in the main instruction file (between two HTML comment markers) and the
rule files named memory-*.md. Everything else in those files belongs to the project: the plugin
reads it to find duplicates and outdated lines, and only removes a line when a newer statement
from the person replaces it.
"""
from __future__ import annotations

import difflib
import os
import re

from . import util

MARK_BEGIN = ("<!-- never-say-it-twice:begin (kept by the never-say-it-twice plugin; "
              "to change a line, tell Claude, do not edit it by hand) -->")
MARK_END = "<!-- never-say-it-twice:end -->"
_BEGIN_RE = re.compile(r"<!--\s*never-say-it-twice:begin\b[^>]*-->")
_END_RE = re.compile(r"<!--\s*never-say-it-twice:end\s*-->")

RULES_DIR = ".claude/rules"
OVERFLOW_RULE = ".claude/rules/project-memory.md"
OWN_RULE = re.compile(r"^memory-m\d+\.md$")

_STOPWORDS = set("""a an the and or of to in on for with by at from is are be it this that as we our you your
do does not no all any every always never use using used should must will can may when if then so because
before after into than each per via please make sure also just only""".split())


# ---------------------------------------------------------------- similarity

def tokens(s):
    words = re.findall(r"[a-z0-9][a-z0-9_./+-]*", (s or "").lower())
    out = []
    for w in words:
        w = w.strip("./-")
        if not w or w in _STOPWORDS:
            continue
        out.append(w[:-1] if len(w) > 4 and w.endswith("s") else w)
        if "/" in w:
            for part in re.split(r"[/.]", w):
                if len(part) >= 3 and part not in _STOPWORDS and part not in out:
                    out.append(part)
    return out


def norm(s):
    return " ".join(tokens(s))


def similarity(a, b):
    """0..1: how much two instruction lines say the same thing (word overlap and character ratio)."""
    ta, tb = set(tokens(a)), set(tokens(b))
    if not ta or not tb:
        return 0.0
    jac = len(ta & tb) / float(len(ta | tb))
    ratio = difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()
    if len(ta & tb) < 2:
        return min(jac, 0.4)
    return max(jac, ratio * 0.9)


# ---------------------------------------------------------------- which files

def carrier(root):
    """The file that holds the always-on block. Returns (relative path, exists)."""
    for rel in ("CLAUDE.md", ".claude/CLAUDE.md"):
        if os.path.isfile(os.path.join(root, rel)):
            return rel, True
    return "CLAUDE.md", False


def instruction_files(root):
    """Relative paths of every instruction file the project has, the plugin's own rule files excluded."""
    out = []
    for rel in ("CLAUDE.md", ".claude/CLAUDE.md", "AGENTS.md"):
        if os.path.isfile(os.path.join(root, rel)):
            out.append(rel)
    rules = os.path.join(root, RULES_DIR)
    try:
        for cur, dirs, files in os.walk(rules):
            dirs.sort()
            for name in sorted(files):
                if name.endswith(".md") and not OWN_RULE.match(name) and name != "project-memory.md":
                    out.append(os.path.relpath(os.path.join(cur, name), root).replace("\\", "/"))
            if len(out) > 60:
                break
    except Exception:
        pass
    for rel in _nested_files(root):
        if len(out) > 60:
            break
        if rel not in out:
            out.append(rel)
    return out


_NESTED = {}


def _nested_files(root):
    """A folder's own CLAUDE.md or AGENTS.md (src/api/CLAUDE.md): Claude Code loads it when working there.

    Found with git, so ignored folders (node_modules) are never walked. One git call per hook run;
    a project that has none, or is not a git repository, gets an empty list.
    """
    if root not in _NESTED:
        found = []
        r = util.git(root, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"], timeout=3.0)
        for f in (r.out.split("\0") if r.ok else []):
            if folder_of(f) and "node_modules/" not in f and os.path.isfile(os.path.join(root, f)):
                found.append(f)
        _NESTED[root] = sorted(found)[:40]
    return _NESTED[root]


def folder_of(rel):
    """The folder a nested instruction file speaks for ("src/api/CLAUDE.md" -> "src/api"), "" for any other file."""
    rel = (rel or "").replace("\\", "/")
    if "/" not in rel or rel.startswith("."):
        return ""
    folder, name = rel.rsplit("/", 1)
    return folder if name in ("CLAUDE.md", "AGENTS.md") else ""


# ---------------------------------------------------------------- the managed block

def split_block(text):
    """(before, block body or None, after) for a file's text."""
    mb = _BEGIN_RE.search(text or "")
    if not mb:
        return text or "", None, ""
    me = _END_RE.search(text, mb.end())
    if not me:
        return text[:mb.start()], text[mb.end():], ""
    return text[:mb.start()], text[mb.end():me.start()], text[me.end():]


def with_block(text, body_lines):
    """`text` with the managed block set to `body_lines` (removed when empty)."""
    before, _old, after = split_block(text)
    before = before.rstrip("\n")
    after = after.strip("\n")
    parts = []
    if before:
        parts.append(before)
    if body_lines:
        parts.append("\n".join([MARK_BEGIN] + body_lines + [MARK_END]))
    if after:
        parts.append(after)
    out = "\n\n".join(parts)
    return out + "\n" if out else ""


# ---------------------------------------------------------------- lines that are not the plugin's

def foreign_lines(root, files=None):
    """Instruction lines the project wrote itself: [{"file", "n" (0-based), "text"}].

    Skipped: headings, blank lines, code fences, comments, frontmatter, imports, the managed block,
    and any region marked DO NOT EDIT.
    """
    out = []
    for rel in (files or instruction_files(root)):
        txt = util.read_text(os.path.join(root, rel))
        if not txt:
            continue
        lines = txt.split("\n")[:2000]
        in_fence = in_block = in_front = in_locked = False
        locked_tag = ""
        for n, raw in enumerate(lines):
            line = raw.strip()
            if n == 0 and line == "---":
                in_front = True
                continue
            if in_front:
                if line == "---":
                    in_front = False
                continue
            if _BEGIN_RE.search(line):
                in_block = True
                continue
            if _END_RE.search(line):
                in_block = False
                continue
            if in_block:
                continue
            if line.startswith("```") or line.startswith("~~~"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            m = re.match(r"^<([A-Za-z][\w-]*)>$", line)
            if m and not in_locked:
                nxt = " ".join(l.strip() for l in lines[n + 1:n + 3])
                if "DO NOT EDIT" in nxt.upper():
                    in_locked, locked_tag = True, m.group(1)
                continue
            if in_locked:
                if line == "</%s>" % locked_tag:
                    in_locked = False
                continue
            if not line or line.startswith("#") or line.startswith("<!--") or line.startswith("@") \
                    or line.startswith("|") or line.startswith("<"):
                continue
            text = re.sub(r"^([-*+]|\d+[.)])\s+", "", line)
            if len(tokens(text)) < 2:
                continue
            out.append({"file": rel, "n": n, "text": text})
    return out


def remove_line(root, rel, n, expect_text):
    """Delete line `n` of file `rel` if it still holds `expect_text`. Returns True when removed."""
    path = os.path.join(root, rel)
    txt = util.read_text(path)
    if txt is None:
        return False
    lines = txt.split("\n")
    if n >= len(lines) or expect_text not in lines[n]:
        return False
    del lines[n]
    # do not leave two blank lines where one line was
    if 0 < n < len(lines) and not lines[n].strip() and not lines[n - 1].strip():
        del lines[n]
    return util.write_text(path, "\n".join(lines))


def find_line(root, quoted):
    """The project line that `quoted` refers to, or None when no single line clearly matches.

    Order: a line that contains the quote and is mostly that quote; else the one line that is at
    least 0.8 similar and clearly ahead of the runner-up. Never a guess. The project-wide files are
    asked first; a folder's own file (src/api/CLAUDE.md) only when they hold no match.
    """
    q = (quoted or "").strip().strip("\"'`").strip()
    q = re.sub(r"^([-*+]|\d+[.)])\s+", "", q)
    if len(q) < 6:
        return None
    lines = foreign_lines(root)
    wide = [l for l in lines if not folder_of(l["file"])]
    hit = _pick_line(q, wide)
    if hit or len(wide) == len(lines):
        return hit
    return _pick_line(q, lines)


def _pick_line(q, lines):
    exact = [l for l in lines if q.lower() in l["text"].lower()]
    whole = [l for l in exact if len(q) >= 0.7 * len(l["text"])]
    if len(whole) == 1:
        return whole[0]
    if len(exact) == 1 and len(tokens(q)) >= 0.6 * len(tokens(exact[0]["text"])):
        return exact[0]
    scored = sorted(((similarity(q, l["text"]), l) for l in lines), key=lambda x: -x[0])
    if scored and scored[0][0] >= 0.8 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.1):
        return scored[0][1]
    return None
