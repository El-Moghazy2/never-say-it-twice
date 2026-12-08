"""Enforcement: a rule that keeps getting broken becomes a block.

Rule text is advice; a model follows it most of the time, not every time. When a rule forbids an
action that a hook can recognise (a command, an edit under a path), the plugin denies the tool
call and says why, who set the rule, and what to do instead.

An item's enforcement:
  mode   forbid    the action must not happen           -> every matching call is denied
         before    something must be done first         -> denied once per prompt, the retry goes through
         redirect  a command known to fail here         -> denied once per session, pointing to what works
  level  text      no matcher: carried as text only
         notice    enforced, fewer than two breaches
         block     broken twice, or the person complained: "now enforced instead of repeated"
  run    literal command prefixes ("npm", "git push")   paths  project-relative globs
  instead  what to do instead (always exempt from the matcher)

The matcher is structured and checked by code. The model never supplies a free regex.
"""
from __future__ import annotations

import os
import re
import time

from . import instr, sanitize, scope, shell, store, until, util

_PROHIBIT = re.compile(r"\b(never|don'?t|do not|must not|mustn'?t|no longer|stop|avoid|not allowed|forbidden|"
                       r"banned|instead of|leave\b.{1,60}\balone|hands off|frozen|freeze|not\b)\b", re.I)
_EDIT_VERB = re.compile(r"\b(edit|touch|modify|change|rewrite|write to|alter|update|rename|remove|delete|"
                        r"leave\b.{1,60}\balone|hands off|frozen|freeze|hand-edit)\b", re.I)
# "never change X without Y", "do not edit X unless ...": a rule about how to edit, not a freeze of X
_CONDITIONAL = re.compile(r"\b(without|unless|except|forget|to make|other (changes|edits)|only (if|when|after)|"
                          r"as long as|in the same (change|commit|pr|pull request))\b", re.I)
_LEAVE_ALONE = re.compile(r"\b(leave\b.{1,60}\balone|hands off|frozen|freeze)\b", re.I)
# "never run X", "don't use X", "stop calling X". After "npm run" or "docker compose" the next word is
# part of the command (the script, the subcommand), unless it is a plain English word.
_NOT_RUN = r"\b(?:never|don'?t|do not|stop|avoid|no)\s+(?:run(?:ning)?|us(?:e|ing)|call(?:ing)?|execut(?:e|ing))\s+"
_PLAIN_WORD = (r"(?:in|on|by|at|for|from|with|without|against|here|there|when|while|before|after|until|unless|the|"
               r"this|that|it|them|and|or|to|as|directly|manually|locally|again|scripts?|commands?|tasks?|targets?)\b")
_FORBIDDEN_CMD = re.compile(_NOT_RUN + r"`?([\w.@/-]+(?:\s+(?:run|compose)\s+(?!" + _PLAIN_WORD +
                            r")[\w:.-]+|\s+[\w.-]+)?)`?", re.I)
_KNOWN_CLI = set("""npm npx yarn pnpm pnpx bun bunx deno pip pip3 pipx poetry uv conda make cmake docker
docker-compose kubectl helm terraform cargo go gradle mvn jest vitest pytest mocha eslint prettier tsc
webpack vite rm curl wget sudo brew apt apt-get dnf yum gem bundle rake composer php dotnet nuget""".split())
_CORE = set("git cd ls cat echo rm cp mv sh bash zsh python python3 node make docker curl sed grep find".split())
_HARMLESS = ["ls -la", "pwd", "cat README.md", "git status", "git diff", "git add -A", "git commit -m x",
             "mkdir -p x", "git log --oneline", "echo ok"]


# ---------------------------------------------------------------- building a matcher

def _split_list(raw):
    raw = re.sub(r"\([^)]*\)", " ", raw or "")        # "src/api/price.js (renaming exports)" names the file
    return [p.strip().strip("`\"'").strip() for p in re.split(r",|;|\band\b|\bor\b", raw) if p.strip().strip("`\"'")]


def _command(p):
    p = re.sub(r"\s+", " ", p).strip()
    toks = [t for t in p.split(" ") if t][:4]          # "git push origin main" is not "git push origin feature/x"
    # The fourth word counts only when it is part of the command: not a plain word ("npm run seed
    # manually"), not a placeholder or an operator ("git push origin <branch>", "rm -rf x && ..."),
    # and not what follows a flag ("npm install -g <package>"). Otherwise three words, as before.
    if len(toks) == 4 and (re.fullmatch(_PLAIN_WORD, toks[3], re.I) or toks[2].startswith("-")
                           or not re.fullmatch(r"[A-Za-z0-9_.:/@+-]+", toks[3])):
        toks = toks[:3]
    if not toks or not all(re.fullmatch(r"[A-Za-z0-9_.:/@+-]+", t) for t in toks) or toks[0].startswith("-"):
        return None
    toks[0] = os.path.basename(toks[0])
    return " ".join(toks)[:60]


def _looks_like_path(root, p):
    if " " in p.strip():
        return False
    if "/" in p or "*" in p or re.search(r"\.[A-Za-z0-9]{1,6}$", p):
        return True
    return os.path.exists(os.path.join(root, p))


def _real_command(root, cmd, text):
    """True when `cmd` names a program: a known tool, one on the PATH, a script in the project, or one the rule quotes."""
    head = cmd.split()[0]
    if head.lower() in _KNOWN_CLI or head in _CORE or ("`" + cmd) in text or ("`" + head) in text:
        return True
    if os.path.exists(os.path.join(root, head)):
        return True
    try:
        import shutil
        return shutil.which(head) is not None
    except Exception:
        return False


def _quoted_at(text, pos):
    """The whole `quoted` text that starts at `pos`, or "" when `pos` is not just after a backtick."""
    if pos < 1 or text[pos - 1] != "`":
        return ""
    end = text.find("`", pos)
    return text[pos:end].strip() if end > pos else ""


_QUOTED_LIST = re.compile(r"`[^`]+`(?:(?:\s*,\s*(?:(?:or|and|nor)\s+)?|\s+(?:or|and|nor)\s+)`[^`]+`)*", re.I)


def _quoted_list_at(text, pos):
    """Every quoted text of a list whose first one starts at `pos`: "`npm install` or `npm ci`" -> both."""
    m = _QUOTED_LIST.match(text, pos - 1) if pos >= 1 else None
    return [t.strip() for t in re.findall(r"`([^`]+)`", m.group(0))] if m else []


def _from_text(root, text):
    """Derive a matcher from the wording of a rule: "use A, never B", "never edit <path>"."""
    run, paths, instead = [], [], ""
    ticks = re.findall(r"`([^`]+)`", text)
    m = re.search(r"\buse\s+`?([\w.@/-]+(?:\s+[\w.-]+)?)`?\s*(?:,|;)?\s*(?:and\s+)?(?:never|not|instead of|rather than|no)\s+`?([\w.@/-]+)`?", text, re.I)
    # the command name may end the sentence: "Use pnpm, never npm."
    if m and m.group(2).rstrip(".").lower() in _KNOWN_CLI:
        run.append(m.group(2).rstrip(".").lower())
        instead = m.group(1).rstrip(".")
    banned = []                                    # quoted commands the rule forbids
    for mm in _FORBIDDEN_CMD.finditer(text):
        quoted = _quoted_at(text, mm.start(1))
        if quoted:
            banned += _quoted_list_at(text, mm.start(1))       # "do not run `npm install` or `npm ci`": both
        cmd = _command(quoted) if quoted else None             # "never run `git push --force`": all of it
        if cmd and len(cmd.split()) > 2 and not _real_command(root, cmd, ""):
            cmd = None                                         # quoted code ("`export default x`") is no command
        if not cmd:
            cmd = _command(re.split(r"[.,;:](?:\s|$)", mm.group(1), 1)[0])     # "Never run npm install."
            if not (cmd and (cmd.split()[0].lower() in _KNOWN_CLI or ("`" + mm.group(1) + "`") in text)):
                continue
        if cmd not in run:
            run.append(cmd)
    # a quoted command ("run `node scripts/gen.js`") is what to do instead, not something to protect;
    # but never the command the rule itself forbids ("never run `rm -rf`")
    commands = [t.strip() for t in ticks if " " in t.strip()]
    allowed = [c for c in commands if c not in banned]
    if allowed and not instead:
        instead = allowed[0]
    if _EDIT_VERB.search(text) and _PROHIBIT.search(text):
        for tok in ticks + re.findall(r"(?<![\w/.-])((?:[\w.@-]+/)+[\w.@*-]*|[\w@-]+\.[A-Za-z][A-Za-z0-9]{0,5})(?![\w/-])", text):
            tok = tok.strip().rstrip(".,;:")
            if any(tok in c for c in commands):
                continue
            if tok and _looks_like_path(root, tok) and os.path.exists(os.path.join(root, scope.literal_prefix(tok).rstrip("/") or tok)):
                glob = scope.fix_glob(root, tok)
                if glob not in paths:
                    paths.append(glob)
    if not paths and _EDIT_VERB.search(text) and _PROHIBIT.search(text):
        found = _file_named_by(root, text)
        if found:
            paths.append(found)
    return run, paths, instead


_NOISE = set("""page pages file files folder code alone leave touch edit change modify until never from that this
with them they there here have will must should would please about into under over files stuff thing""".split())


def _file_named_by(root, text):
    """The single tracked file or folder whose name is a word of the rule ("the pricing page" -> pricing.html)."""
    files = scope.tracked_files(root) or []
    words = [w for w in instr.tokens(text.split(" until ")[0]) if len(w) >= 4 and w not in _NOISE and "/" not in w]
    hits = set()
    for w in words:
        for f in files:
            parts = f.lower().split("/")
            stem = parts[-1].rsplit(".", 1)[0]
            if stem == w or stem.startswith(w + ".") or stem == w + "s":
                hits.add(f)
            elif w in parts[:-1]:
                hits.add("/".join(f.split("/")[:parts.index(w) + 1]) + "/**")
    return hits.pop() if len(hits) == 1 else None


def _validate(root, en, mode="forbid"):
    """Drop every part of a matcher that could block ordinary work. Returns True when something is left."""
    instead_segs = shell.parse(en.get("instead") or "")
    run = []
    for r in en.get("run") or []:
        r = _command(r) or ""
        words = r.split()
        if not words:
            continue
        if len(words) == 1 and words[0] in _CORE:
            continue                                   # a bare core tool would block far too much
        if any(shell.starts_with(s["argv"], r) for s in instead_segs):
            continue                                   # it would block the very command it recommends
        if mode == "forbid" and any(shell.starts_with(s["argv"], r) for h in _HARMLESS for s in shell.parse(h)):
            continue
        if r not in run:
            run.append(r)
    paths = []
    files = None
    for g in en.get("paths") or []:
        g = (g or "").replace("\\", "/").strip()
        # a dotfile (.eslintrc.json, .github/workflows/**) is a path like any other; "here", "up" and
        # the folders of Claude and git are not
        if not g or g[0] in "*?[{/~" or g in (".", "..", ".git") or g.startswith(("./", "../", ".claude", ".git/")) \
                or scope.matches([g], "CLAUDE.md"):
            continue
        if files is None:
            files = scope.tracked_files(root) or []
        if len(files) >= 10:
            hit = sum(1 for f in files if scope.matches([g], f))
            if hit > 0.3 * len(files):
                continue                               # a glob this wide is a rule about the whole project
        if g not in paths:
            paths.append(g)
    en["run"], en["paths"] = run[:4], paths[:5]
    return bool(run or paths)


def _no_secret(root, data, sdir, entry):
    """A forbid / before entry, cut off before the first word the secret filter changes: "deploy.sh <value>" -> "deploy.sh"."""
    cleaned, hits = sanitize.clean(entry, root, sdir, data, command=True)
    if not hits and cleaned == entry:
        return entry
    words = []
    for was, now in zip(entry.split(), cleaned.split()):
        if was != now:
            break
        words.append(was)
    return " ".join(words)


def _moment_commands(root, item, text):
    """The commands a rule is scoped to, when the rule is something to do at that moment.

    Not for a lesson (it says what works) and not for a prohibition ("never push to main", "never
    deploy without the tests"): that one is advice until a complaint turns it into a block. A rule
    that says what comes before ("run the linter before any commit, and do not commit if it fails")
    is a thing to do first, so it counts. And never the command the rule itself says to run.
    """
    if item.get("kind") == "lesson" or (_PROHIBIT.search(text) and not re.search(r"\bbefore\b", text, re.I)):
        return []
    quoted = [t.split() for t in re.findall(r"`([^`]+)`", text)]
    found = [_command(c) for c in item["scope"]["commands"]]
    return [c for c in found if c and _real_command(root, c, text)
            and not any(shell.starts_with(q, c) for q in quoted)]


def configure(root, data, sdir, item, raw, derive=False, ctx=None):
    """Read forbid / before / instead from a memory block into the item's enforcement fields.

    Without `derive`, enforcement is only set up when the block names what is forbidden (or the rule
    says to leave a path alone). With `derive` (a complaint), the wording of the rule is used too.
    """
    en = item["enforce"]
    text = item.get("text") or ""
    forbid = _split_list(raw.get("forbid"))
    before = _split_list(raw.get("before"))
    if item.get("kind") == "lesson" and not forbid and (ctx or {}).get("fails"):
        forbid = [ctx["fails"][-1]]            # the command that failed this session is what the lesson is about
    instead, _ = sanitize.clean(re.sub(r"\s+", " ", raw.get("instead") or "").strip()[:320], root, sdir, data, command=True)
    if instead:
        en["instead"] = instead[:160]
    asked = bool(forbid or before)
    # A value inside an entry (a password given as an argument) is never kept: the entry ends before it.
    forbid = [f for f in (_no_secret(root, data, sdir, f) for f in forbid) if f]
    before = [b for b in (_no_secret(root, data, sdir, b) for b in before) if b]
    if not (asked or derive or en.get("mode")):
        # the one case enforced without being asked: "leave <path> alone", "do not edit <path>"
        freeze = bool(_EDIT_VERB.search(text) and _PROHIBIT.search(text))
        complaint = bool((ctx or {}).get("repeat"))          # a complaint is handled as it always was
        moment = [] if (freeze and complaint) else _moment_commands(root, item, text)
        if moment:
            # a rule for one command ("run the linter before any commit") is said when that command
            # is about to run: one notice, and the retry goes through
            before = moment
        elif not freeze:
            return
        elif not complaint:
            # Naming a path is not asking for a freeze. Without a complaint, only a rule that ends by
            # itself or says "leave it alone" is enforced unasked, and never one that sets a condition.
            if _CONDITIONAL.search(text):
                return
            if item["until"].get("type") in (None, "none") and not _LEAVE_ALONE.search(text):
                return
    run, paths = list(en.get("run") or []), list(en.get("paths") or [])
    mode = en.get("mode") or ""
    if mode == "before" and forbid and not before:
        # a notice on a whole command ("git push") must not turn into a block of that command
        # when something narrower is forbidden later ("git push --force")
        run, mode = [], ""
    for f in forbid:
        f = re.sub(r"^(edits?|editing|changes?|writes?)\s+(to|of|in|under)\s+", "", f, flags=re.I)
        if _looks_like_path(root, f):
            paths.append(scope.fix_glob(root, f))
            mode = "forbid"
        else:
            cmd = _command(f)
            if cmd and _real_command(root, cmd, text):
                run.append(cmd)
                mode = "forbid"
    for b in before:
        cmd = _command(re.sub(r"^(running|run)\s+", "", b, flags=re.I))
        if cmd and _real_command(root, cmd, text):
            run.append(cmd)
            mode = "before"
    if not mode or derive or not (run or paths):
        d_run, d_paths, d_instead = _from_text(root, text)
        prohibitive = bool(_PROHIBIT.search(text))
        if prohibitive and item["scope"]["commands"]:
            d_run += item["scope"]["commands"]
        if prohibitive and _EDIT_VERB.search(text) and item["scope"]["paths"]:
            d_paths += item["scope"]["paths"]
        if derive or d_paths or asked:
            run += [r for r in d_run if r not in run]
        paths += [p for p in d_paths if p not in paths]
        if d_instead and not en.get("instead"):
            en["instead"] = d_instead[:160]
        if (run or paths) and not mode:
            mode = "forbid"
    # A matcher is kept in the project like any other field: a value in it (a password given as an
    # argument, a token in a path) must not survive. A matcher that changes under the filter is dropped.
    def _safe(values):
        out = []
        for v in values:
            cleaned, hits = sanitize.clean(v, root, sdir, data, command=True)
            if not hits and cleaned == v:
                out.append(v)
        return out
    en["run"], en["paths"] = _safe(run), _safe(paths)
    if not mode or not _validate(root, en, mode):
        en["level"], en["mode"] = "text", ""
        return
    if item.get("kind") == "lesson" and mode == "forbid":
        mode = "redirect"           # a lesson points away from a command that fails; it does not forbid it
        en["paths"] = []
        if not en["run"]:           # no command left to point away from: the lesson is carried as text
            en["level"], en["mode"] = "text", ""
            return
    en["mode"] = mode
    if mode == "forbid":
        en["level"] = "block" if int(en.get("breaches") or 0) >= 2 else "notice"
    else:
        en["level"] = "notice"


# ---------------------------------------------------------------- strikes: the person says a rule was broken

def strike(root, data, sdir, st, target, raw, relax=False):
    if relax:
        if not target:
            return False, None
        target["enforce"].update({"level": "text", "mode": "", "breaches": 0})
        return True, None
    if not target:
        # rule: may be the rule in new words; the line as the project wrote it is then in replaces:
        target = adopt(root, data, sdir, st, raw.get("rule") or "") or \
            adopt(root, data, sdir, st, raw.get("replaces") or "")
    if not target:
        return False, ("A strike named no stored item and no line of the instruction files matched. "
                       "Use op: strike with the id shown in brackets, or copy the broken rule into rule:.")
    if (target.get("why") or "").strip().lower() in ("", "not stated"):
        # the reason given with the complaint is the only one there is: keep it
        why = sanitize.clean(re.sub(r"\s+", " ", raw.get("why") or "").strip()[:400], root, sdir, data)[0][:200].strip()
        if why and why.lower() != "not stated":
            target["why"] = why
    en = target["enforce"]
    en["breaches"] = max(int(en.get("breaches") or 0), 1) + 1      # a complaint means it happened at least twice
    en["last"] = util.today()
    configure(root, data, sdir, target, raw, derive=True)
    if en.get("mode") == "forbid":
        en["level"] = "block"
        return True, None
    return True, ("Rule [%s] was marked as broken again, but no command or path could be worked out to block. "
                  "To have it blocked, write a memory block with op: update %s, forbid: the command or path, "
                  "and instead: what to do." % (target["id"], target["id"]))


def adopt(root, data, sdir, st, quoted):
    """Take a rule the project already wrote (a line in CLAUDE.md, say) under the plugin's care, in place."""
    quoted = re.sub(r"\s+", " ", quoted or "").strip()
    quoted = re.sub(r"^\[[^\]]{1,120}? line \d+\]\s*", "", quoted)     # copied with the handle it was shown with
    if len(quoted) < 6:
        return None
    best, score = None, 0.7
    for it in store.active(st):
        s = instr.similarity(quoted, it["text"])
        if s >= score:
            best, score = it, s
    line = instr.find_line(root, quoted)
    # A quote that IS a line of the instruction files means that line, even when a stored item
    # happens to share some of its words.
    is_that_line = bool(line) and instr.norm(line["text"]) == instr.norm(quoted)
    if best and not (is_that_line and instr.norm(best["text"]) != instr.norm(quoted)):
        return best
    if not line:
        return None
    text, _ = sanitize.clean(line["text"][:200], root, sdir, data)
    it = store.new_item(st, text=text, why="not stated", who="the project", date=util.today(),
                        session=util.short_session(data), kind="rule")
    it["origin"] = line["file"]
    it["external"] = True          # the line stays where the project wrote it; no second copy is rendered
    return it


# ---------------------------------------------------------------- checking a tool call

def _matches(root, data, it, tool, tool_input, segs):
    en = it["enforce"]
    if tool in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
        rel = util.rel_path(root, str(tool_input.get("file_path") or tool_input.get("notebook_path") or ""),
                            data.get("cwd"))
        return bool(en.get("paths")) and scope.matches(en["paths"], rel)
    if tool not in ("Bash", "PowerShell"):
        return False
    instead_segs = shell.parse(en.get("instead") or "")
    exempt = [s["argv"] for s in instead_segs if s["argv"]]
    # "instead: git push" must not let the forbidden "git push --force" through
    exempt = [e for e in exempt if not any(r.split()[:len(e)] == e for r in en.get("run") or [])]
    for seg in segs:
        argv = seg.get("argv") or []
        if argv and any(argv[:len(e)] == e for e in exempt):
            continue
        if argv and any(shell.starts_with(argv, r) for r in en.get("run") or []):
            return True
    if en.get("paths") and en.get("mode") == "forbid":
        cwd = data.get("cwd") or root
        moved = shell.changed_dir(segs)
        if moved:
            cwd = os.path.join(cwd, moved)
        for seg in segs:
            argv = seg.get("argv") or []
            if argv and any(argv[:len(e)] == e for e in exempt):
                continue
            if shell.is_read_only(argv) and not seg.get("writes"):
                continue
            for tok in shell.path_tokens(seg):
                rel = util.rel_path(root, tok, cwd)
                if rel is not None and (scope.matches(en["paths"], rel) or any(
                        scope.literal_prefix(g).rstrip("/").startswith(rel.rstrip("/") + "/") for g in en["paths"])):
                    return True
            head = (argv[0].lower() if argv else "")
            if head in ("python", "python3", "node", "perl", "ruby") and len(argv) > 2 and argv[1] in ("-c", "-e"):
                if any(scope.literal_prefix(g).rstrip("/") and scope.literal_prefix(g).rstrip("/") in argv[2]
                       for g in en["paths"]):
                    return True
    return False


def _marker(sdir, name, fresh_seconds=2.0):
    """Create a marker file. True when it already existed for longer than `fresh_seconds`."""
    if not sdir:
        return None
    path = os.path.join(sdir, re.sub(r"[^A-Za-z0-9_.-]", "_", name))
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        return False
    except FileExistsError:
        try:
            return (time.time() - os.path.getmtime(path)) > fresh_seconds
        except Exception:
            return True
    except Exception:
        return None


def clear_markers(sdir, prefix):
    """Forget which items were already shown (after a compaction or /clear they are out of context)."""
    try:
        for name in os.listdir(sdir or ""):
            if name.startswith(prefix):
                util.remove_file(os.path.join(sdir, name))
    except Exception:
        pass


def _who_when(it):
    return "%s, %s" % (it.get("who") or "the person", it.get("date") or "")


def deny_text(it, kind):
    en = it["enforce"]
    why = (it.get("why") or "").strip().rstrip(".")
    lines = ["Project rule [%s] (%s): %s" % (it["id"], _who_when(it), it["text"].rstrip(".") + ".")]
    if why and why.lower() != "not stated":
        lines.append("Why: %s." % why)
    if kind == "before":
        lines.append("Do that first, then run this call again unchanged: it goes through the second time.")
        return "\n".join(lines)
    if kind == "redirect":
        lines[0] = "Known to fail in this project [%s] (learned %s): %s" % (it["id"], it.get("date") or "", it["text"].rstrip(".") + ".")
        if en.get("instead"):
            lines.append("Run instead: %s" % en["instead"])
        lines.append("If this has changed, run the old command again unchanged: the retry goes through.")
        return "\n".join(lines)
    n = int(en.get("breaches") or 0)
    if n >= 2:
        lines.append("It was broken %d times, so it is now blocked instead of repeated." % n)
    else:
        lines.append("This call goes against it, so it was not run.")
    if en.get("instead"):
        lines.append("Do this instead: %s" % en["instead"])
    un = it["until"]
    if un.get("type") not in (None, "none"):
        lines.append("It ends by itself: %s." % (un.get("text") or un.get("arg")))
    lines.append("Reaching the same result another way (another tool, a redirect, a script) breaks the same rule. "
                 "Undoing a change with git restore is fine.")
    lines.append("If the person wants an exception or wants the rule gone, that is their call: "
                 "they can say \"allow %s once\" or \"drop rule %s\"." % (it["id"], it["id"]))
    return "\n".join(lines)


def check(root, data, sdir, st, sc):
    """Decide one tool call. Returns (item, deny text) or (None, None)."""
    tool = str(data.get("tool_name") or "")
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    segs = shell.parse(str(tool_input.get("command") or "")) if tool in ("Bash", "PowerShell") else []
    p = sc.get("p") or {}
    prompt_id = str(p.get("id") or "x")
    passes = set(p.get("pass") or [])
    paused = set(p.get("paused") or [])
    for it in store.active(st):
        en = it["enforce"]
        mode = en.get("mode")
        if not mode or en.get("level") == "text":
            continue
        if not _matches(root, data, it, tool, tool_input, segs):
            continue
        if it["id"] in paused:
            continue
        met, _ev = until.is_met(root, it)
        if met:
            util.append_event(sdir, "ENDED %s" % it["id"])
            continue
        if it["id"] in passes:
            if _marker(sdir, "pass-%s-%s" % (prompt_id, it["id"]), 0) is False:
                util.append_event(sdir, "PASS %s" % it["id"])
                continue
        if mode == "before":
            seen = _marker(sdir, "n-%s-%s" % (prompt_id, it["id"]))
            if seen or seen is None:
                continue
            return it, deny_text(it, "before")
        if mode == "redirect":
            seen = _marker(sdir, "r-%s" % it["id"])
            if seen or seen is None:
                util.append_event(sdir, "RETRY %s" % it["id"])
                continue
            return it, deny_text(it, "redirect")
        if met is None and int(en.get("breaches") or 0) < 2 and it["until"].get("type") not in (None, "none", "said"):
            continue                 # its end condition cannot be checked right now: do not hard-block on it
        util.append_event(sdir, "BREACH %s %s" % (it["id"], prompt_id))
        return it, deny_text(it, "forbid")
    return None, None


def fold_breaches(st, events):
    """Count this turn's denied attempts on the items: once per item per prompt. True when anything changed."""
    seen, changed = set(), False
    for ev in events:
        parts = ev.split()
        if len(parts) >= 3 and parts[0] == "BREACH" and (parts[1], parts[2]) not in seen:
            seen.add((parts[1], parts[2]))
            it = store.find(st, parts[1])
            if it and it["status"] in ("active", "suspect"):
                en = it["enforce"]
                en["breaches"] = int(en.get("breaches") or 0) + 1
                en["last"] = util.today()
                if en.get("mode") == "forbid" and en["breaches"] >= 2:
                    en["level"] = "block"
                changed = True
    return changed
