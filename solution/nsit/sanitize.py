"""Keeps secrets out of everything the plugin stores.

Nothing reaches a kept file without passing through clean() (per field) and sweep() (per file).
The layers, in order:
  1. structural  - inline NAME=value, URL user:password, auth headers and password flags in commands
  2. provider    - key and token shapes, including every pattern of the hackathon's own check script
  3. exact       - values found in the project's env-style and credential files, in secret-named
                   environment variables, and (as salted hashes) in what this session saw
  4. proximity   - "password: X", "token is X" in free text
  5. entropy     - long random-looking tokens (not a branch, a dated file or a link made of words and numbers)
A hit becomes "[removed]". Secret values are only ever held in memory; they are never written,
not even hashed, into the project.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re

from . import util

REMOVED = "[removed]"

# ---------------------------------------------------------------- patterns

# The hackathon's check script greps every pushed file with these; the same scan is the likeliest
# way "what the plugin kept" is searched for secrets. Kept here piece by piece.
_STARTER_PARTS = [
    r"sk-(?:ant-)?[A-Za-z0-9_-]{20,}",
    r"(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{30,}",
    r"github_pat_[A-Za-z0-9_]{30,}",
    r"npm_[A-Za-z0-9]{30,}",
    r"AKIA[0-9A-Z]{16}",
    r"xox[abprs]-[A-Za-z0-9-]{10,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    # the scheme is bounded: without a bound one very long unbroken word is scanned again from every letter
    r"[a-z][a-z0-9+.-]{0,30}://[^/\s:@]+:[^/\s@]+@",
    r"[Bb]earer [A-Za-z0-9._~+/-]{20,}",
]
STARTER_RE = re.compile("|".join(_STARTER_PARTS))

_PROVIDER_PARTS = _STARTER_PARTS + [
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}",      # JWT
    r"(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}",
    r"AIza[0-9A-Za-z_-]{35}",
    r"glpat-[A-Za-z0-9_-]{20,}",
    r"ya29\.[A-Za-z0-9_-]{20,}",
    r"SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}",
    r"(?:A3T|ASIA|AGPA|AIDA|AROA)[A-Z0-9]{16}",
    r"hf_[A-Za-z0-9]{30,}",
    r"hooks\.slack\.com/services/\S+",
    r"-----BEGIN [A-Z ]*CERTIFICATE-----",
]
PROVIDER_RE = re.compile("|".join(_PROVIDER_PARTS))

_URL_USERINFO = re.compile(r"([a-z][a-z0-9+.-]{0,30}://)[^/\s:@]+:[^/\s@]+@")
_SK_IN_WORD = re.compile(r"(?<=[A-Za-z])sk-(?=[A-Za-z0-9_-]{20,})")       # "task-runner-..." is not a key
_BEARER = re.compile(r"([Bb]earer) [A-Za-z0-9._~+/-]{20,}")

SECRET_NAME = re.compile(
    r"pass|pwd|secret|token|api[_-]?key|apikey|(?:^|_)key(?:$|_)|auth|cred|private|signature|salt|dsn|"
    r"database_url|conn|webhook|cookie|license|cert", re.I)
_ENV_SECRET_NAME = re.compile(r"pass|pwd|secret|token|api[_-]?key|apikey|private|credential|access[_-]?key", re.I)

BENIGN = set("""true false yes no on off null none nil undefined localhost development dev production prod
staging test testing local debug info warn warning error verbose silent utf8 utf-8 example default
changeme change-me placeholder your-key-here xxx todo""".split())
# Placeholder values of example env files. As "secrets" they were cut out of ordinary rules
# ("Use postgres 15", "tests pass", "Never commit a secret").
BENIGN |= set("""postgres postgresql mysql mariadb redis mongodb sqlite root admin administrator user username
guest pass password secret docker app api web main master public private""".split())
# The words of the state file itself: a project value equal to one of them is never a secret.
BENIGN |= set("""active suspect ended superseded items text status kind rule lesson decision enforce mode level
block notice forbid redirect before scope paths commands triggers until type merged said date released gone exists
base target tags version session history reason evidence breaches instead external origin""".split())
# What follows "token" or "password" in source code that was read: names and types, not values.
BENIGN |= set("""token tokens key keys apikey api_key string number boolean object array bytes hash hashed uuid
value values""".split())

_STOP = set("""required needed stored kept set read loaded missing invalid expired rotated optional not the a an
in only always never used passed sent generated provided managed defined configured empty valid still already
being secret sensitive private shared that this what which because when where there here from with without
into onto about after before every each some any none other another same different should would could must
might will shall cannot ready wrong right correct stale fresh rotating changed changing updated different
handled injected mounted exported available unavailable present absent supplied created issued revoked""".split())

_KEYWORD = (r"(?:pass(?:word|wd|phrase)?|pwd|secret|token|api[ _-]?key|access[ _-]?key|credential|"
            r"private[ _-]?key)s?")
# The keyword may follow "_" or "?": ADMIN_PASSWORD=..., export API_TOKEN=..., ?access_token=...
_PROX_ASSIGN = re.compile(r"(?i)(?<![A-Za-z0-9])(" + _KEYWORD + r")\b(\s*[=:]\s*)([\"'`]?)([^\s\"'`,;)]{4,})")
_PROX_IS = re.compile(r"(?i)(?<![A-Za-z0-9])(" + _KEYWORD + r")\b(\s+(?:is|was)\s+)([\"'`]?)([^\s\"'`,;)]{4,})")
# A value that is itself a name ending in a keyword: access_token, self.db_password, user.api_key.
_KEYWORD_NAME = re.compile(r"(?i)(?:[a-z][a-z0-9]*[._])+" + _KEYWORD)

_SPLIT = re.compile(r"[\s\"'`=:,;()\[\]{}<>]+")


# ---------------------------------------------------------------- small tests on a candidate value

def _entropy(s):
    if not s:
        return 0.0
    counts = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = float(len(s))
    return -sum((c / n) * math.log(c / n, 2) for c in counts.values())


# One piece of a name: a short number (a ticket, a year, a date), the timestamp of a migration,
# a word in one case, or a tag such as q1, v2, rc1. A longer run of digits stays suspect.
_NAME_PART = re.compile(r"\d{1,8}|(?:19|20)\d{12}|[a-z]+|[A-Z]+|[A-Z][a-z]+|[A-Za-z]\d{1,2}|rc\d")
# What marks a name: a folder, a file ending, or a ticket key such as PROJ-1234.
_NAME_MARK = re.compile(r"/|\.[a-z]{1,4}$|(?:^|[/_.-])[A-Z]{2,10}-\d{1,6}(?:$|[/_.-])")


def _is_name(tok):
    """True for words and numbers joined by separators: a branch, a dated file, the path of a link.

    feature/PROJ-1234-redesign-pricing, db/migrations/001_add_nickname.sql and
    //github.com/acme/widgets/issues/1234 have the digits and the mix of a random token, but a rule
    or an end condition that names one is useless without it. Words and numbers with no such mark
    (some-pass-phrase-7731-4402) stay suspect: that is also how a made-up password looks.
    """
    if not _NAME_MARK.search(tok):
        return False
    parts = [p for p in re.split(r"[/_.=+-]+", tok) if p]
    return (len(parts) >= 3 and all(_NAME_PART.fullmatch(p) for p in parts)
            and any(p.islower() and p.isalpha() and len(p) >= 5 for p in parts))


def _looks_random(tok):
    if len(tok) >= 32 and re.fullmatch(r"[0-9a-fA-F]+", tok):
        return True
    if len(tok) < 20 or not re.fullmatch(r"[A-Za-z0-9+/_=.-]+", tok):
        return False
    if _is_name(tok):
        return False
    digits = sum(c.isdigit() for c in tok)
    classes = sum(1 for f in (any(c.islower() for c in tok), any(c.isupper() for c in tok), digits > 0,
                              any(not c.isalnum() for c in tok)) if f)
    return digits >= 3 and classes >= 3 and _entropy(tok) >= 3.6


def _is_reference(val):
    """True for something that names a secret without being one: $VAR, ${VAR}, process.env.X, ALL_CAPS."""
    return (val.startswith(("$", "%", "<", "process.env", "os.environ", "env.", "secrets.", "{{"))
            or re.fullmatch(r"[A-Z][A-Z0-9_]{2,}", val) is not None)


def _passes_a_name(m):
    """True for `refresh_token=refresh_token` and `this.access_token = access_token;`.

    Source code hands a name on under a longer name. That is not a value, and the words must stay
    usable in a rule after the code was read. Only where the keyword is the tail of a longer name:
    after a bare `password:` a value of this shape is still taken for a secret, as it always was.
    """
    return (m.start() > 0 and m.string[m.start() - 1] == "_"
            and _KEYWORD_NAME.fullmatch(m.group(4).rstrip(".")) is not None)


def _is_benign(val):
    v = val.strip().lower()
    if v in BENIGN or len(v) < 4:
        return True
    if re.fullmatch(r"\d{1,5}", v):
        return True
    if v in ("127.0.0.1", "0.0.0.0", "::1") or re.fullmatch(r"localhost(:\d+)?", v):
        return True
    if re.fullmatch(r"https?://(localhost|127\.0\.0\.1)(:\d+)?(/\S*)?", v):
        return True
    return False


def _is_plain(val, root):
    """Plainly not a secret: an existing path, a URL without credentials, a host, a version."""
    if re.fullmatch(r"v?\d+(\.\d+){1,3}", val):
        return True
    if re.fullmatch(r"https?://[^\s@?]+", val):
        return True
    if re.fullmatch(r"[A-Za-z0-9.-]+\.[a-z]{2,}(:\d+)?", val):
        return True
    try:
        if root and len(val) < 200 and os.path.exists(os.path.join(root, val)):
            return True
    except Exception:
        pass
    return False


# ---------------------------------------------------------------- the secret set

_SKIP_DIRS = set([".git", "node_modules", "vendor", "dist", "build", ".venv", "venv", "target", "__pycache__",
                  ".next", ".cache"])
_ENV_FILE = re.compile(r"^(\.env(\..+)?|\.envrc|.+\.env)$")
_SECRET_FILE = re.compile(
    r"^(credentials(\.json)?|.*credentials.*\.json|service-account.*\.json|.*secret.*\.(json|ya?ml|toml|ini|txt)|"
    r"\.netrc|\.npmrc|\.pypirc|\.git-credentials|\.htpasswd|.*\.tfvars|id_rsa|id_ed25519|id_ecdsa|.*\.pem|.*\.key)$",
    re.I)
_ENV_LINE = re.compile(r"^\s*(?:export\s+|set\s+)?([A-Za-z_][A-Za-z0-9_.-]*)\s*[=:]\s*(.*)$")
_CACHE = {}


def _add(values, key, val, root):
    val = (val or "").strip()
    if not val or _is_benign(val) or _is_reference(val):
        return
    named = bool(SECRET_NAME.search(key or ""))
    if named:
        if len(val) >= 4:
            values.add(val)
    elif len(val) >= 8 and not _is_plain(val, root):
        values.add(val)
    # the password inside a URL, raw and percent-decoded
    m = re.match(r"[a-z][a-z0-9+.-]*://([^/\s:@]+):([^/\s@]+)@", val)
    if m:
        pw = m.group(2)
        if len(pw) >= 4 and not _is_benign(pw):      # user "postgres", password "postgres": a placeholder
            values.add(pw)
            try:
                from urllib.parse import unquote
                values.add(unquote(pw))
            except Exception:
                pass
    # secret-named keys inside "k=v;k=v" strings
    if ";" in val and "=" in val:
        for part in val.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                if SECRET_NAME.search(k) and len(v.strip()) >= 4:
                    values.add(v.strip())


def _parse_env(text, values, root):
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _ENV_LINE.match(line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if val[:1] in ("'", '"'):
            q = val[0]
            body = val[1:]
            n = 0
            while q not in body and i < len(lines) and n < 100:   # a quoted value may span lines
                body += "\n" + lines[i]
                i += 1
                n += 1
            val = body.split(q)[0]
            for part in val.split("\n"):
                if len(part.strip()) >= 8:
                    _add(values, key, part, root)
        else:
            val = val.split(" #")[0].strip()
        _add(values, key, val, root)


def _json_leaves(obj, values, root, key="", depth=0):
    if depth > 6:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            _json_leaves(v, values, root, str(k), depth + 1)
    elif isinstance(obj, list):
        for v in obj[:200]:
            _json_leaves(v, values, root, key, depth + 1)
    elif isinstance(obj, str):
        _add(values, key or "secret", obj, root)


def secret_values(root):
    """Values in this project that must never be written by the plugin. Held in memory only."""
    if root in _CACHE:
        return _CACHE[root]
    values = set()
    try:
        seen = 0
        for cur, dirs, files in os.walk(root):
            depth = os.path.relpath(cur, root).count(os.sep) + (0 if cur == root else 1)
            dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and depth < 3]
            for name in files:
                is_env, is_sec = bool(_ENV_FILE.match(name)), bool(_SECRET_FILE.match(name))
                if not (is_env or is_sec):
                    continue
                seen += 1
                if seen > 200:
                    break
                txt = util.read_text(os.path.join(cur, name), limit=256 * 1024)
                if not txt:
                    continue
                if is_env:
                    _parse_env(txt, values, root)
                    continue
                low = name.lower()
                if low.endswith(".json"):
                    try:
                        _json_leaves(json.loads(txt), values, root)
                        continue
                    except Exception:
                        pass
                if low.endswith((".pem", ".key")) or low.startswith("id_"):
                    for ln in txt.split("\n"):
                        if len(ln.strip()) >= 20 and not ln.startswith("-----"):
                            values.add(ln.strip())
                    continue
                if low == ".netrc":
                    for m in re.finditer(r"password\s+(\S+)", txt):
                        values.add(m.group(1))
                    continue
                for ln in txt.split("\n"):          # .npmrc, .pypirc, tfvars, ini, yaml: key = value lines
                    m = re.match(r"^\s*([^\s#;=:]+)\s*[=:]\s*(.+)$", ln)
                    if m:
                        key = m.group(1)
                        if low in (".npmrc", ".pypirc", ".git-credentials", ".htpasswd"):
                            key = "token " + key
                        _add(values, key if SECRET_NAME.search(key) else "secret " + key,
                             m.group(2).strip().strip("\"'"), root)
    except Exception:
        pass
    try:
        for k, v in os.environ.items():
            if _ENV_SECRET_NAME.search(k) and len(v) >= 8 and " " not in v and not _is_benign(v) \
                    and not _is_plain(v, root) and not os.path.isabs(v):
                values.add(v)
    except Exception:
        pass
    values = set(v for v in values if 4 <= len(v) <= 4096)
    _CACHE[root] = values
    return values


# ---------------------------------------------------------------- what this session saw

def _salt(root, data):
    return hashlib.sha1((root + "|" + str(data.get("session_id") or "")).encode("utf-8", "replace")).hexdigest()


def token_hash(tok, salt):
    return hashlib.sha1((salt + "|" + tok).encode("utf-8", "replace")).hexdigest()[:8]


def seen_candidates(text):
    """Secret-looking values in a prompt or in tool output. The caller stores only their salted hashes."""
    out = set()
    text = text or ""
    if len(text) > 200000:
        text = text[:200000]
    for m in PROVIDER_RE.finditer(text):
        out.add(m.group(0))
    for rx in (_PROX_ASSIGN, _PROX_IS):
        for m in rx.finditer(text):
            val = m.group(4).rstrip(".")
            if _is_benign(val) or _is_reference(val) or val.lower() in _STOP or _passes_a_name(m):
                continue
            if rx is _PROX_IS and len(val) < 6:
                continue
            out.add(val)
    for m in _URL_USERINFO.finditer(text):
        pw = m.group(0).split("://", 1)[1].rstrip("@").split(":", 1)[-1]
        if len(pw) >= 4 and not _is_benign(pw):       # user "postgres", password "postgres": a placeholder
            out.add(pw)
    for tok in _SPLIT.split(text):
        if _looks_random(tok):
            out.add(tok)
    return out


def remember_seen(sdir, root, data, text):
    """Add the hashes of secret-looking values in `text` to the session scratch."""
    try:
        cands = seen_candidates(text)
        if not cands or not sdir:
            return
        salt = _salt(root, data)
        path = os.path.join(sdir, "seen")
        have = set((util.read_text(path) or "").split())
        new = set(token_hash(c, salt) for c in cands) - have
        if new:
            with open(path, "a", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(sorted(new)) + "\n")
    except Exception:
        pass


def seen_hashes(sdir):
    if not sdir:
        return set()
    return set((util.read_text(os.path.join(sdir, "seen")) or "").split())


# ---------------------------------------------------------------- cleaning one field

def _structural(text):
    text = _URL_USERINFO.sub(lambda m: m.group(1) + REMOVED + "@", text)
    text = re.sub(r"(?<![\w$])([A-Za-z_][A-Za-z0-9_]*)=(?!\$)([^\s\"'`]{3,})(?=\s+\S)",
                  lambda m: m.group(1) + "=$" + m.group(1) if SECRET_NAME.search(m.group(1)) else m.group(0), text)
    text = re.sub(r"(-H|--header)(\s+)([\"']?)([A-Za-z-]+):\s*[^\"'\n]+", r"\1\2\3\4: " + REMOVED, text)
    text = re.sub(r"(\s-u|\s--user)(\s+)\S+", r"\1\2" + REMOVED, text)
    text = re.sub(r"(--?[A-Za-z-]*(?:pass|pwd|secret|token|key|auth|cred)[A-Za-z-]*)([= ])(?!\$)\S+",
                  r"\1\2" + REMOVED, text, flags=re.I)
    return text


def clean(text, root=None, sdir=None, data=None, command=False):
    """Return (clean text, number of hits). `command` adds the structural layer for command-like fields."""
    if not text:
        return "", 0
    hits = [0]

    def hit(_m=None):
        hits[0] += 1
        return REMOVED

    out = text
    if command or "`" in out or "://" in out:
        before = out
        out = _structural(out)
        if out != before:
            hits[0] += 1
    out = _SK_IN_WORD.sub("sk ", out)
    out = PROVIDER_RE.sub(hit, out)
    values = secret_values(root) if root else set()
    for val in sorted(values, key=len, reverse=True):
        if len(val) >= 8:
            if val in out:
                out = out.replace(val, REMOVED)
                hits[0] += 1
        else:
            pat = r"(?<![A-Za-z0-9_])" + re.escape(val) + r"(?![A-Za-z0-9_])"
            out, n = re.subn(pat, REMOVED, out)
            hits[0] += n
    seen = seen_hashes(sdir)
    if seen and data is not None and root:
        salt = _salt(root, data)
        for tok in set(t.rstrip(".") for t in _SPLIT.split(out)):
            if len(tok) >= 4 and tok != REMOVED and token_hash(tok, salt) in seen:
                out = out.replace(tok, REMOVED)
                hits[0] += 1

    def prox(m):
        val = m.group(4).rstrip(".")
        if val == REMOVED or _is_benign(val) or _is_reference(val) or val.lower() in _STOP or _passes_a_name(m):
            return m.group(0)
        hits[0] += 1
        return m.group(1) + m.group(2) + m.group(3) + REMOVED

    def prox_is(m):
        val = m.group(4).rstrip(".")
        wordlike = val.isalpha() and len(val) < 16
        if val == REMOVED or wordlike or _is_benign(val) or _is_reference(val) or val.lower() in _STOP:
            return m.group(0)
        hits[0] += 1
        return m.group(1) + m.group(2) + m.group(3) + REMOVED

    out = _PROX_ASSIGN.sub(prox, out)
    out = _PROX_IS.sub(prox_is, out)
    for tok in set(_SPLIT.split(out)):
        if _looks_random(tok) and not (root and _is_plain(tok, root)):
            out = out.replace(tok, REMOVED)
            hits[0] += 1
    return out, hits[0]


def lost_too_much(original, cleaned):
    """True when redaction took so much that what is left is not a usable instruction."""
    removed = cleaned.count(REMOVED)
    if not removed:
        return False
    rest = cleaned.replace(REMOVED, "").strip()
    return len(rest) < 12 or len(rest) < 0.6 * len(original)


# ---------------------------------------------------------------- sweeping a kept file

def sweep(text, root=None):
    """Last line of defence for a whole kept file: provider shapes, known values, then the organisers' regex."""
    if not text:
        return text
    out = _SK_IN_WORD.sub("sk ", text)
    out = _URL_USERINFO.sub(lambda m: m.group(1) + REMOVED + "@", out)
    out = _BEARER.sub(lambda m: m.group(1) + " " + REMOVED, out)
    out = PROVIDER_RE.sub(REMOVED, out)
    for val in sorted(secret_values(root) if root else (), key=len, reverse=True):
        if len(val) >= 8 and val in out:
            out = out.replace(val, REMOVED)
        elif len(val) < 8:
            out = re.sub(r"(?<![A-Za-z0-9_])" + re.escape(val) + r"(?![A-Za-z0-9_])", REMOVED, out)
    for _ in range(3):                       # the assertion: nothing the organisers' scan would flag is left
        if not STARTER_RE.search(out):
            break
        out = STARTER_RE.sub(REMOVED, out)
    return out
