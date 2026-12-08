"""Reads a shell command line the way a rule needs to: which programs it runs and which files it touches.

A rule such as "never run npm here" must match `npm install`, `sudo npm ci`, `sh -c "npm i"` and
`cd web && npm install`, and must not match `git commit -m "drop npm install"` or `grep -r npm docs/`.
So a command is cut into segments, wrappers are peeled off, and only the head of each segment is
compared. Anything this parser cannot read is treated as "no match": a block must never fire on a
guess.
"""
from __future__ import annotations

import os
import re
import shlex

_KEYWORDS = set(["if", "then", "else", "elif", "fi", "do", "done", "while", "until", "for", "!", "{", "}", "time",
                 "case", "esac", "in"])
_OPS = set([";", "&&", "||", "|", "|&", "&", "(", ")", ";;"])
_REDIRECT = re.compile(r"^\d*(>>?|<<?|>&|&>>?|<>|>\|)\d*$")
# A number glued to a redirect (the "2" of `2>&1`, `2>/dev/null`) names a stream. It is not an argument.
_STREAM_NUMBER = re.compile(r"(?<!\S)\d{1,2}(?=[<>])")
# Redirect targets that are not files: another stream (`>&1`), closing one (`>&-`), the null device, the terminal.
_NO_FILE = set(["-", "/dev/null", "nul", "$null", "/dev/stderr", "/dev/stdout", "/dev/tty"])
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# wrapper -> how many leading non-flag arguments it takes before the real command
_WRAPPERS = {"sudo": 0, "command": 0, "exec": 0, "nohup": 0, "nice": 0, "stdbuf": 0, "xargs": 0, "time": 0,
             "timeout": 1, "env": 0, "doas": 0, "builtin": 0, "caffeinate": 0}
_SHELLS = set(["sh", "bash", "zsh", "dash", "ksh"])
# runners: the segment is kept, and the tool they run is also looked at as a command of its own
_RUNNERS = {("npx",): 1, ("pnpx",): 1, ("bunx",): 1, ("uvx",): 1, ("pnpm", "dlx"): 2, ("pnpm", "exec"): 2,
            ("yarn", "dlx"): 2, ("npm", "exec"): 2, ("python", "-m"): 2, ("python3", "-m"): 2, ("corepack",): 1}

READ_ONLY = set(["cat", "head", "tail", "less", "more", "wc", "ls", "find", "grep", "egrep", "fgrep", "rg", "ag",
                 "diff", "stat", "file", "tree", "jq", "test", "[", "echo", "printf", "pwd", "which", "type", "du",
                 "sort", "uniq", "cut", "awk", "basename", "dirname", "realpath", "readlink", "md5sum", "sha1sum",
                 "sha256sum", "cmp", "nl", "od", "xxd", "strings", "bat", "fd", "cd", "pushd", "popd",
                 "get-content", "get-childitem", "select-string", "test-path"])
_GIT_READ_ONLY = set(["diff", "log", "show", "status", "blame", "add", "commit", "stash", "restore", "ls-files",
                      "grep", "rev-parse", "branch", "fetch", "describe", "shortlog", "cat-file", "reflog"])


def _strip_heredocs(cmd):
    out, lines, i = [], cmd.split("\n"), 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        m = re.search(r"<<-?\s*([\"']?)([A-Za-z_][A-Za-z0-9_]*)\1", line)
        i += 1
        if m:
            word = m.group(2)
            while i < len(lines) and lines[i].strip() != word:
                i += 1
            i += 1
    return "\n".join(out)


def _substitutions(cmd):
    """Commands inside $( ... ) and backticks, one level deep."""
    found = re.findall(r"\$\(([^()]{1,400})\)", cmd) + re.findall(r"`([^`]{1,400})`", cmd)
    return found[:6]


def _tokens(cmd):
    lex = shlex.shlex(_STREAM_NUMBER.sub("", cmd.replace("\n", " ; ")), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def _split(tokens):
    segs, cur = [], []
    for t in tokens:
        if t in _OPS:
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def _peel(argv, depth, out):
    """Reduce one segment to the command it really runs; append {"argv", "writes"} to `out`."""
    writes = []
    clean = []
    skip = False
    for i, t in enumerate(argv):
        if skip:
            skip = False
            continue
        if _REDIRECT.match(t):
            if ">" in t and i + 1 < len(argv):
                target = argv[i + 1]
                if not (target.isdigit() or target.lower() in _NO_FILE):
                    writes.append(target)
            skip = True
            continue
        clean.append(t)
    argv = clean
    while argv:
        head = argv[0]
        if head in _KEYWORDS or _ASSIGN.match(head):
            argv = argv[1:]
            continue
        base = os.path.basename(head.replace("\\", "/"))
        if base in _WRAPPERS:
            rest = argv[1:]
            need = _WRAPPERS[base]
            while rest and (rest[0].startswith("-") or _ASSIGN.match(rest[0])):
                flag = rest[0]
                rest = rest[1:]
                if base in ("sudo", "nice", "xargs", "timeout", "env") and flag in ("-u", "-n", "-g", "-I", "-s", "-k", "-P", "-L") and rest:
                    rest = rest[1:]
            while need and rest:
                rest = rest[1:]
                need -= 1
            argv = rest
            continue
        if base in _SHELLS and len(argv) >= 3 and re.fullmatch(r"-[a-z]*c", argv[1]) and depth < 3:
            for seg in parse(argv[2], depth + 1):
                out.append(seg)
            return
        break
    if not argv:
        if writes:
            out.append({"argv": [], "writes": writes})
        return
    argv = [os.path.basename(argv[0].replace("\\", "/"))] + argv[1:]
    expanded = []
    for t in argv:
        if t.startswith("--") and "=" in t:
            a, b = t.split("=", 1)
            expanded += [a, b]
        else:
            expanded.append(t)
    out.append({"argv": expanded, "writes": writes})
    for key, n in _RUNNERS.items():
        if tuple(expanded[:len(key)]) == key and len(expanded) > n:
            rest = expanded[n:]
            while rest and rest[0].startswith("-"):
                rest = rest[1:]
            if rest:
                out.append({"argv": [os.path.basename(rest[0])] + rest[1:], "writes": []})
            break


def parse(command, depth=0):
    """Segments of a command line: [{"argv": [...], "writes": [redirect targets]}]. [] when unreadable."""
    try:
        cmd = _strip_heredocs(str(command or ""))
        out = []
        for sub in (_substitutions(cmd) if depth < 2 else []):
            out.extend(parse(sub, depth + 1))
        for seg in _split(_tokens(cmd)):
            _peel(seg, depth, out)
        return out
    except Exception:
        return []


def starts_with(argv, prefix):
    """True when the segment's first tokens are exactly the words of `prefix` ("git push", "npm").

    A prefix that names a flag ("git push --force") also matches when the flag comes later in the
    command: `git push origin main --force` is the same act. `--force-with-lease` is another flag.
    """
    words = prefix.split()
    if not words:
        return False
    if argv[:len(words)] == words:
        return True
    flags = [w for w in words if w.startswith("-")]
    if not flags or words[0].startswith("-"):
        return False
    lead = [w for w in words if not w.startswith("-")]
    return argv[:len(lead)] == lead and all(f in argv[len(lead):] for f in flags)


# Tools whose first argument is a subcommand. For every other program the first argument is data
# (a file, a host, possibly a password), so only the program name is kept.
_SUBCOMMAND_TOOLS = set("""git npm pnpm yarn bun deno npx pnpx docker docker-compose podman kubectl helm cargo go make just
pip pip3 pipx poetry uv conda dotnet gh terraform gradle mvn rake bundle composer brew apt apt-get task nx turbo""".split())
# Interpreters. Their name alone says nothing: what ran is the script named after them.
INTERPRETERS = set("sh bash zsh node python python3 ruby deno bun".split())
_SCRIPT_PATH = re.compile(r"(?:\./)?[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*")
_SCRIPT_EXT = re.compile(r"\.(?:sh|bash|zsh|js|mjs|cjs|ts|py|rb)$")


def _is_script(tok, root):
    """True for a path inside the project that names a script: by its extension, or because the file is there."""
    if len(tok) > 80 or not _SCRIPT_PATH.fullmatch(tok):
        return False
    if _SCRIPT_EXT.search(tok):
        return True
    try:
        return bool(root) and os.path.isfile(os.path.join(root, tok))
    except Exception:
        return False


def head_of(argv, words=2, root=None):
    """A short, value-free name for a command: "npm test", "git push", or just the program name.

    It is written to the session scratch and may end up in a lesson, so it must never carry an
    argument: `deploy.sh hunter2` is "deploy.sh", not "deploy.sh hunter2". The one argument kept
    is the script an interpreter runs ("sh scripts/run-tests.sh"): a path in the project, not a value.
    """
    if not argv:
        return ""
    prog = os.path.basename(str(argv[0]).replace("\\", "/")).lower()
    if not re.fullmatch(r"[a-z][a-z0-9._+-]{0,30}", prog):
        return ""
    out = [prog]
    if prog in _SUBCOMMAND_TOOLS and words > 1:
        for t in argv[1:]:
            t = str(t).lower()
            if t.startswith("-"):
                continue                      # skip flags to reach the subcommand: "git -C x push" stays "git"
            if re.fullmatch(r"[a-z][a-z:-]{1,20}", t):
                out.append(t)
            break
        # "npm run lint": the word after "run" is the name of a package script, which is what matters
        if len(out) == 2 and out[1] in ("run", "run-script") and prog in ("npm", "pnpm", "yarn", "bun"):
            rest = [str(t) for t in argv[1:] if not str(t).startswith("-")]
            if len(rest) >= 2 and re.fullmatch(r"[A-Za-z][A-Za-z0-9:_-]{0,30}", rest[1]) and not re.search(r"\d{2,}", rest[1]):
                out.append(rest[1].lower())
    if len(out) == 1 and prog in INTERPRETERS and words > 1:
        script = next((str(t) for t in argv[1:] if not str(t).startswith("-")), "")
        if _is_script(script, root):
            out.append(script)                # as typed: a path keeps its case
    return " ".join(out)


def is_read_only(argv):
    if not argv:
        return False
    head = argv[0].lower()
    if head == "git":
        sub = next((t for t in argv[1:] if not t.startswith("-")), "")
        if sub == "checkout":
            return "--" in argv
        return sub in _GIT_READ_ONLY
    if head == "sed":
        return not any(t.startswith("-i") or t == "--in-place" for t in argv[1:])
    return head in READ_ONLY


def path_tokens(seg):
    """Tokens of a segment that could name a file or folder, redirect targets included."""
    out = list(seg.get("writes") or [])
    for t in (seg.get("argv") or [])[1:]:
        if t.startswith("-") or "://" in t:
            continue
        if "/" in t or "\\" in t or re.search(r"\.[A-Za-z0-9]{1,6}$", t):
            out.append(t)
    return out


def changed_dir(segs):
    """The folder a command line moves into with a leading `cd`, or None."""
    for seg in segs:
        argv = seg.get("argv") or []
        if argv[:1] == ["cd"] and len(argv) > 1:
            return argv[1]
        if argv:
            return None
    return None
