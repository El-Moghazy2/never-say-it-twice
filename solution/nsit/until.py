"""End conditions: when a rule stops applying.

(First version: dates and free-text conditions. Branch, tag and file conditions resolved against
the repository are added in a later step.)
"""
from __future__ import annotations

import re

from . import util

_NONE = re.compile(r"^(none|no|never|n/?a|-|no end( set)?|forever|permanent(ly)?|not stated)?\.?$", re.I)
_DATE = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")


def from_text(root, text, item=None):
    """Turn the `until:` value of a memory block into a stored end condition."""
    text = (text or "").strip()
    if _NONE.match(text):
        return {"type": "none", "arg": "", "text": "", "base": {}}
    m = _DATE.search(text)
    if m:
        return {"type": "date", "arg": m.group(1), "text": text, "base": {}}
    return {"type": "said", "arg": "", "text": text, "base": {}}


def is_met(root, item):
    """(met, evidence). met is True, False, or None when it cannot be told."""
    un = item.get("until") or {}
    if un.get("type") == "date":
        return (util.today() > un.get("arg", "9999"), "the date %s has passed" % un.get("arg"))
    return (False, "")
