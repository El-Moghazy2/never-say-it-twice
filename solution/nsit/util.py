"""Shared helpers: hook input and output, the project root, session scratch, git, file writes.

Rules that hold everywhere in this plugin:
- stdin and stdout are bytes, decoded and encoded as UTF-8 here (the platform default may be cp1252);
- nothing raises out of a hook: callers wrap, and helpers return a neutral value on error;
- git is only ever read, with optional locks off and a short timeout; an error means "unknown".
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

PLUGIN = "never-say-it-twice"
STORE_DIR = ".claude/memory"


# ---------------------------------------------------------------- hook input and output

def read_input():
    """The hook's JSON input, or {} when there is none or it does not parse."""
    try:
        raw = sys.stdin.buffer.read()
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def emit_text(text):
    """Plain text on stdout: becomes context for Claude on SessionStart and UserPromptSubmit.

    Claude Code parses stdout as JSON when it starts with "{" and ends with "}", so the text must not.
    """
    text = (text or "").strip()
    if not text:
        return
    if text.startswith("{"):
        text = "Note: " + text
    _write(text + "\n")


def emit_json(obj):
    """One JSON object on stdout, ASCII only, and nothing else."""
    _write(json.dumps(obj, ensure_ascii=True))


def _write(s):
    try:
        sys.stdout.buffer.write(s.encode("utf-8", errors="replace"))
        sys.stdout.buffer.flush()
    except Exception:
        pass


def context_json(event, text):
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def deny_json(reason):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


# ---------------------------------------------------------------- time

def today():
    return time.strftime("%Y-%m-%d", time.gmtime())


def now_stamp():
    return time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime())


# ---------------------------------------------------------------- project root and paths

def _real(p):
    try:
        return os.path.realpath(p)
    except Exception:
        return os.path.abspath(p)


_ROOT_CACHE = {}


def project_root(data):
    """The folder that holds the project's CLAUDE.md and .claude/: never the folder Claude cd'ed into.

    Order: CLAUDE_PROJECT_DIR, then the git top level of the hook's cwd, then the cwd itself.
    """
    cwd = data.get("cwd") or os.getcwd()
    key = (os.environ.get("CLAUDE_PROJECT_DIR") or "", cwd)
    if key in _ROOT_CACHE:
        return _ROOT_CACHE[key]
    root = ""
    env = os.environ.get("CLAUDE_PROJECT_DIR") or ""
    if env and os.path.isdir(env):
        root = env
    if not root:
        top = git(cwd, ["rev-parse", "--show-toplevel"])
        if top.ok and top.out.strip() and os.path.isdir(top.out.strip()):
            root = top.out.strip()
    if not root:
        root = cwd
    root = _real(root)
    _ROOT_CACHE[key] = root
    return root


def rel_path(root, path, cwd=None):
    """`path` relative to the project root, with forward slashes; None when it lies outside the root."""
    if not path:
        return None
    try:
        p = path
        if not os.path.isabs(p):
            p = os.path.join(cwd or root, p)
        p = _real(p)
        r = _real(root)
        rel = os.path.relpath(p, r)
    except Exception:
        return None
    rel = rel.replace("\\", "/")
    if rel == ".." or rel.startswith("../"):
        return None
    if rel == ".":
        return ""
    return rel


# ---------------------------------------------------------------- git (read-only)

class GitResult(object):
    def __init__(self, code, out):
        self.code = code      # 0 or 1 are answers; None means the call failed or timed out
        self.out = out

    @property
    def ok(self):
        return self.code == 0

    @property
    def unknown(self):
        return self.code is None or self.code not in (0, 1)


_GIT_ENV = None


def git(cwd, args, timeout=2.0):
    """Run a read-only git command in `cwd`. Never takes the optional index lock, never prompts."""
    global _GIT_ENV
    if _GIT_ENV is None:
        env = dict(os.environ)
        env.update({"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
        _GIT_ENV = env
    cmd = ["git", "--no-optional-locks", "--no-pager", "-c", "core.quotepath=false", "-C", cwd] + list(args)
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=timeout, env=_GIT_ENV)
        return GitResult(p.returncode, p.stdout.decode("utf-8", errors="replace"))
    except Exception:
        return GitResult(None, "")


# ---------------------------------------------------------------- files

def read_text(path, limit=2_000_000):
    """File text, or None when it is missing or unreadable. Accepts a BOM."""
    try:
        with open(path, "rb") as f:
            raw = f.read(limit)
        return raw.decode("utf-8-sig", errors="replace")
    except Exception:
        return None


def write_text(path, text):
    """Write atomically (temp file in the same folder, then replace). Returns True when the file changed."""
    try:
        old = read_text(path)
        if old is not None and old == text:
            return False
        folder = os.path.dirname(path)
        if folder and not os.path.isdir(folder):
            os.makedirs(folder)
        tmp = path + ".tmp-" + str(os.getpid())
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        for _ in range(3):
            try:
                os.replace(tmp, path)
                return True
            except PermissionError:      # Windows: the target is open in another process
                time.sleep(0.05)
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False
    except Exception:
        return False


def remove_file(path):
    try:
        if os.path.isfile(path):
            os.remove(path)
            return True
    except Exception:
        pass
    return False


# ---------------------------------------------------------------- session scratch (outside the project, never text)

def short_session(data):
    sid = str(data.get("session_id") or "nosession")
    return re.sub(r"[^A-Za-z0-9]", "", sid)[:8] or "nosession"


def scratch_dir(data, root):
    """A per-session folder in the OS temp folder. Holds flags, ids, counts and hashes only."""
    sid = re.sub(r"[^A-Za-z0-9_-]", "", str(data.get("session_id") or "nosession"))[:64] or "nosession"
    tag = hashlib.sha1((root + "|" + sid).encode("utf-8", errors="replace")).hexdigest()[:12]
    d = os.path.join(tempfile.gettempdir(), "nsit-" + tag)
    try:
        if not os.path.isdir(d):
            os.makedirs(d)
    except Exception:
        return None
    return d


def load_scratch(sdir):
    if not sdir:
        return {}
    try:
        with open(os.path.join(sdir, "s.json"), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_scratch(sdir, d):
    if not sdir:
        return False
    return write_text(os.path.join(sdir, "s.json"), json.dumps(d, ensure_ascii=True, sort_keys=True))


def append_event(sdir, line):
    """Tool hooks run in parallel: they only append one short line each, they never rewrite."""
    if not sdir:
        return
    try:
        with open(os.path.join(sdir, "events.log"), "a", encoding="utf-8", newline="\n") as f:
            f.write(line.replace("\n", " ")[:300] + "\n")
    except Exception:
        pass


def read_events(sdir):
    if not sdir:
        return []
    txt = read_text(os.path.join(sdir, "events.log"))
    return [ln for ln in (txt or "").split("\n") if ln]


def clear_events(sdir):
    if sdir:
        remove_file(os.path.join(sdir, "events.log"))


def sweep_old_scratch(max_age_hours=24):
    """Delete this plugin's scratch folders older than a day."""
    try:
        base = tempfile.gettempdir()
        cutoff = time.time() - max_age_hours * 3600
        for name in os.listdir(base):
            if not re.fullmatch(r"nsit-[0-9a-f]{12}", name):     # only what scratch_dir() makes
                continue
            d = os.path.join(base, name)
            try:
                if os.path.isdir(d) and os.path.getmtime(d) < cutoff:
                    for f in os.listdir(d):
                        remove_file(os.path.join(d, f))
                    os.rmdir(d)
            except Exception:
                pass
    except Exception:
        pass


# ---------------------------------------------------------------- debug (off unless NSIT_DEBUG names a file)

def debug(msg):
    """Append one line to the file named by NSIT_DEBUG. Used only while developing; never on by default."""
    path = os.environ.get("NSIT_DEBUG")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(now_stamp() + " " + str(msg).replace("\n", "\\n")[:4000] + "\n")
    except Exception:
        pass
