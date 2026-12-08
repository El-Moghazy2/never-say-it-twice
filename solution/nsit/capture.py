"""Reads memory blocks out of Claude's reply.

A reply ends with either the line "memory: none" or a fenced block tagged memory holding
"key: value" lines. The parser is lenient on purpose: a small model will drift from the format,
and a decision lost to a formatting slip is a decision the person has to say twice.
"""
from __future__ import annotations

import hashlib
import json
import re

_FENCE = re.compile(r"(?ms)^[ \t>]*(```+|~~~+)[ \t]*([A-Za-z_-]*)[^\n]*\n(.*?)^[ \t>]*\1[ \t]*$")
_NONE = re.compile(r"(?im)^[\s>*_`-]*memory\s*:\s*[`*_]*none\b")
_KV = re.compile(r"^[\s>*-]*([A-Za-z][A-Za-z _-]{0,20}?)\s*:\s*(.*)$")
_NOTHING = re.compile(r"^(none|no|nothing|n/?a|-|not stated)?\.?$", re.I)

KEYS = {
    "op": "op", "operation": "op",
    "kind": "kind", "type": "kind",
    "rule": "rule", "text": "rule", "instruction": "rule", "decision": "rule", "lesson": "rule",
    "why": "why", "reason": "why", "because": "why",
    "who": "who", "by": "who", "source": "who",
    "applies": "applies", "scope": "applies", "applies to": "applies", "where": "applies",
    "until": "until", "ends": "until", "ends when": "until", "expires": "until",
    "replaces": "replaces", "supersedes": "replaces",
    "instead": "instead", "do instead": "instead",
    "forbid": "forbid", "forbids": "forbid", "block": "forbid", "blocks": "forbid",
    "before": "before",
}


def says_none(text):
    return bool(_NONE.search(text or ""))


def _parse_body(body, tagged):
    """Items in one block body. A new "op:" line, or a line of dashes, starts the next item."""
    items, cur = [], {}
    loose = []
    for raw in body.split("\n"):
        line = raw.rstrip()
        if not line.strip():
            continue
        if re.fullmatch(r"\s*-{3,}\s*", line):
            if cur:
                items.append(cur)
                cur = {}
            continue
        m = _KV.match(line)
        key = KEYS.get(m.group(1).strip().lower()) if m else None
        if key:
            val = m.group(2).strip()
            if len(val) > 1 and val.startswith("`") and val.endswith("`") and val.count("`") == 2:
                val = val[1:-1].strip()        # a whole value wrapped in backticks, not a command inside it
            val = re.sub(r"\s+\((?:or|e\.g\.)[^)]*\)\s*$", "", val)       # a copied "(or: ...)" hint
            if key == "op" and cur:
                items.append(cur)
                cur = {}
            if key in cur and cur[key]:
                # a key written twice: "replaces: <the old line>" and then "replaces: none". The value
                # that says something stands; two real values are joined as before.
                if _NOTHING.match(val):
                    pass
                elif _NOTHING.match(cur[key]):
                    cur[key] = val
                else:
                    cur[key] += " " + val
            else:
                cur[key] = val
        else:
            loose.append(line.strip())
    if cur:
        items.append(cur)
    if not items and tagged and loose:
        # A memory block written as free text: keep it rather than lose it.
        items.append({"op": "add", "rule": " ".join(loose), "_loose": "1"})
    return items


def parse(text):
    """All memory items found in `text`, in order."""
    text = text or ""
    items = []
    spans = []
    for m in _FENCE.finditer(text):
        lang = (m.group(2) or "").lower()
        body = m.group(3)
        first = next((ln for ln in body.split("\n") if ln.strip()), "")
        tagged = lang == "memory"
        if tagged or re.match(r"^[\s>*-]*op\s*:", first, re.I):
            items.extend(_parse_body(body, tagged))
            spans.append(m.span())
    # an unfenced run of key: value lines that starts with "op:"
    outside = text
    for a, b in reversed(spans):
        outside = outside[:a] + "\n" + outside[b:]
    run, in_run = [], False
    for line in _FENCE.sub("\n", outside).split("\n") + [""]:
        if re.match(r"^[\s>*-]*op\s*:\s*\S", line, re.I):
            if in_run and run:
                items.extend(_parse_body("\n".join(run), False))
            run, in_run = [line], True
        elif in_run and _KV.match(line) and KEYS.get(_KV.match(line).group(1).strip().lower()):
            run.append(line)
        elif in_run:
            items.extend(_parse_body("\n".join(run), False))
            run, in_run = [], False
    out = []
    for it in items:
        op = (it.get("op") or "add").strip().lower()
        if op in ("none", "noop", "no-op", "skip") and not it.get("rule"):
            continue
        it["op"] = op or "add"
        out.append(it)
    return out


def has_verdict(text):
    """True when the reply carries a memory verdict: a block, or "memory: none"."""
    if says_none(text):
        return True
    if parse(text):
        return True
    return bool(re.search(r"(?im)^[ \t>]*(```+|~~~+)[ \t]*memory\b", text or ""))


def digest(item):
    """Stable hash of an item, so the same block is never applied twice in a session."""
    keep = dict((k, v) for k, v in item.items() if not k.startswith("_"))
    return hashlib.sha1(json.dumps(keep, sort_keys=True).encode("utf-8", "replace")).hexdigest()[:12]


# ---------------------------------------------------------------- the transcript, as a fallback source

def assistant_text_since_last_prompt(transcript_path, limit=400000):
    """Text Claude wrote since the person's last message, read from the session transcript.

    Used when the block was written before the last tool call (the hook only receives the final
    message), and when a turn ended without the Stop hook. The transcript format is internal to
    Claude Code and may change: every step here is best effort and returns "" on anything odd.
    """
    try:
        with open(transcript_path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - limit))
            raw = f.read().decode("utf-8", errors="replace")
    except Exception:
        return ""
    texts = []
    for line in raw.split("\n"):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        kind = rec.get("type")
        msg = rec.get("message") if isinstance(rec.get("message"), dict) else None
        if kind == "user" and msg and not rec.get("isMeta") and not rec.get("isSidechain"):
            content = msg.get("content")
            is_prompt = isinstance(content, str) or (
                isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "text" for c in content)
                and not any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content))
            if is_prompt:
                texts = []          # a new message from the person: start over
        elif kind == "assistant" and msg and not rec.get("isSidechain"):
            content = msg.get("content")
            if isinstance(content, list):
                for c in content:
                    if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str):
                        texts.append(c["text"])
            elif isinstance(content, str):
                texts.append(content)
    return "\n".join(texts)
