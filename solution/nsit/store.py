"""The plugin's state: one JSON file in the project, the source of truth for every item.

.claude/memory/state.json holds the items with their machine fields. ledger.md, archive.md, the
CLAUDE.md block and the .claude/rules files are all rendered from it (see render.py), so a hand
edit or a git checkout that damages one of them heals at the next session start.

An item:
  id        "m7" (assigned here; never a slug, see sanitize.py for why)
  kind      decision | rule | lesson
  text      the instruction, one line
  why       the reason, or "not stated"
  who       who said it
  date      UTC date it was recorded
  session   first 8 characters of the session id
  scope     {"paths": [globs], "commands": [prefixes], "triggers": [words]}   (all empty = everywhere)
  until     {"type": none|date|merged|released|gone|exists|said, "arg": "...", "text": "...", "base": {...}}
  enforce   {"level": text|notice|block, "run": [...], "paths": [...], "instead": "...", "breaches": 0}
  status    active | suspect | ended | superseded
  ended     {"date": "...", "reason": "...", "evidence": "..."}        (when status is ended or superseded)
  history   [{"date": "...", "was": "old text", "note": "..."}]        (earlier wordings, shown in the archive)
"""
from __future__ import annotations

import json
import os

from . import util

VERSION = 1
KINDS = ("decision", "rule", "lesson")


def state_path(root):
    return os.path.join(root, util.STORE_DIR.replace("/", os.sep), "state.json")


def empty():
    return {"version": VERSION, "next_id": 1, "items": []}


def load(root):
    """The state, or an empty one. A damaged file is never fatal: what parses is kept."""
    txt = util.read_text(state_path(root))
    if not txt:
        return empty()
    try:
        st = json.loads(txt)
    except Exception:
        return empty()
    if not isinstance(st, dict) or not isinstance(st.get("items"), list):
        return empty()
    items = []
    for it in st["items"]:
        if isinstance(it, dict) and it.get("id") and it.get("text"):
            items.append(normalise(it))
    st["items"] = items
    try:
        st["next_id"] = max(int(st.get("next_id") or 1), 1 + max([_num(i["id"]) for i in items] or [0]))
    except Exception:
        st["next_id"] = 1 + len(items)
    st["version"] = VERSION
    return st


def save(root, st):
    """Write the state. It passes the same last sweep as every other kept file.

    Every field was filtered when it came in; this is the backstop for a value that reached the
    state by another road. A replaced value sits inside a JSON string, so the file stays valid;
    if it ever did not, the unswept text is NOT written: nothing is better than a leak.
    """
    from . import sanitize
    text = json.dumps(st, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    swept = sanitize.sweep(text, root)
    if swept != text:
        try:
            json.loads(swept)
        except Exception:
            return False
    return util.write_text(state_path(root), swept)


def _num(item_id):
    try:
        return int(str(item_id).lstrip("m"))
    except Exception:
        return 0


def normalise(it):
    """Fill in every field an item may lack, so the rest of the code never checks for missing keys."""
    it.setdefault("kind", "decision")
    if it["kind"] not in KINDS:
        it["kind"] = "decision"
    it.setdefault("why", "not stated")
    it.setdefault("who", "the person")
    it.setdefault("date", util.today())
    it.setdefault("session", "")
    sc = it.get("scope") if isinstance(it.get("scope"), dict) else {}
    it["scope"] = {"paths": list(sc.get("paths") or []), "commands": list(sc.get("commands") or []),
                   "triggers": list(sc.get("triggers") or [])}
    un = it.get("until") if isinstance(it.get("until"), dict) else {}
    un.setdefault("type", "none")
    un.setdefault("arg", "")
    un.setdefault("text", "")
    un.setdefault("base", {})
    it["until"] = un
    en = it.get("enforce") if isinstance(it.get("enforce"), dict) else {}
    en.setdefault("level", "text")
    en.setdefault("run", [])
    en.setdefault("paths", [])
    en.setdefault("instead", "")
    en.setdefault("breaches", 0)
    it["enforce"] = en
    it.setdefault("status", "active")
    it.setdefault("history", [])
    return it


def new_item(st, **fields):
    it = dict(fields)
    it["id"] = "m%d" % st["next_id"]
    st["next_id"] += 1
    normalise(it)
    st["items"].append(it)
    return it


def find(st, item_id):
    item_id = str(item_id or "").strip().strip("[]").lower()
    for it in st["items"]:
        if it["id"].lower() == item_id:
            return it
    return None


def active(st):
    """Items that still apply (a suspect item applies until it is fixed or ended)."""
    return [it for it in st["items"] if it.get("status") in ("active", "suspect")]


def is_everywhere(it):
    sc = it["scope"]
    return not (sc["paths"] or sc["commands"] or sc["triggers"])


def always_on(st):
    """Items carried as a line in the main instruction file.

    An adopted line (one the project wrote itself, now under the plugin's care) stays where it is:
    rendering it again would duplicate it.
    """
    return [it for it in active(st) if is_everywhere(it) and not it.get("external")]


def path_scoped(st):
    return [it for it in active(st) if it["scope"]["paths"]]


def end_item(it, reason, evidence="", status="ended"):
    it["status"] = status
    it["ended"] = {"date": util.today(), "reason": reason, "evidence": evidence}
