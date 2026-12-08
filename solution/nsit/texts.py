"""Every piece of text the hooks put in front of Claude.

Written as plain facts about the project, in short direct sentences, with no capitals for emphasis:
the smallest model the plugin is scored on has to follow them, and text that reads like an
out-of-band order can be treated as a prompt injection and ignored.
"""
from __future__ import annotations

import re

HEADER = "never-say-it-twice project memory (a plugin the person enabled for this project)."

PROTOCOL = """\
It keeps what the person decides, so nobody has to say it twice.
How it works: the last lines of every reply are either the line "memory: none" or a fenced block tagged memory. The plugin reads the block, saves it, and updates CLAUDE.md and .claude/rules itself, so those files are not edited by hand for this.
A memory block is for something that holds beyond the current task: a decision, a rule, a correction, or how the project really works after a command failed. A one-off request (this time, this PR, today) is "memory: none" and changes nothing stored.
Format, one key per line:
```memory
op: add
kind: decision
rule: one short instruction in plain words
why: the reason in the person's words, or: not stated
who: the name the person gave, or: the person
applies: everywhere
until: none
replaces: none
```
Other values: op: update m3 / end m3 / strike m3 (strike = the person says rule m3 was broken). kind: rule / lesson. applies: paths: src/api/** or command: git commit or task: migrations, release. until: the condition in the person's own words. replaces: an id, or a copy of the existing instruction line that this makes wrong. A rule that forbids something also names it, so that it can be enforced: forbid: the command that must not be run (forbid: npm, npx) or the file or folder that must not be edited (forbid: src/web/pricing.html), and instead: what to do.
A secret value is never copied into a block: name the variable or the file that holds it.
When a stored item and the code disagree, the code is right and the item gets an update.
When a change or a finding makes a line in CLAUDE.md or a rule file wrong, the reply ends with a memory block whose replaces: is a copy of that line and whose rule: is what holds now."""

REMINDER = ('Memory check: does this message state something that holds beyond the current task? '
            'The reply ends with a memory block or the line: memory: none')

STOP_REASON = ("The reply has no memory verdict yet. Reply once more: first your complete previous answer again, "
               "word for word, then as the last lines either a fenced memory block or the line: memory: none. "
               "A reply that holds only the verdict would lose the answer for the person.")

# asked once when the message named who asked for or decided something and the reply kept nothing
SECOND_LOOK = ("One check before this reply ends. The person's message says who asked for or decided something. "
               "Does that hold for later work in this project, or only for this task? Reply once more: first your "
               "complete previous answer again, word for word, then as the last lines a fenced memory block "
               "(rule, why, who, applies) if it holds for later work, or the line memory: none again if it was "
               "only for this task. A reply that holds only the verdict would lose the answer for the person.")

# shown when the message names a part of the project in words and no path; %s is the project's folders
AREA_HINT = ("If this holds for one part of the project only, applies: is paths: with the folder of that part, "
             "not everywhere. Folders here: %s.")

ONE_OFF_NOTE = ("This message reads as a one-off request (this time, this once). "
                "One-off requests are not stored and change no stored item: the verdict is memory: none.")

CLAUDE_MD_POINTER = ("Who agreed each line and when is in `.claude/memory/ledger.md`. "
                     "Lasting decisions are recorded from the end of a reply: a fenced `memory` block, "
                     "or the line `memory: none`.")


def always_on_list(items):
    """One line per always-on item for the session-start text."""
    lines = []
    for it in items[:30]:
        src = "%s, %s" % (it.get("who") or "the person", it.get("date") or "")
        lines.append("[%s] %s (%s)" % (it["id"], _with_why(it), src.strip(", ")))
    return lines


def _with_why(it):
    text = (it.get("text") or "").rstrip(". ")
    why = (it.get("why") or "").strip().rstrip(". ")
    if why and why.lower() != "not stated":
        if why.lower().startswith("because "):
            why = why[8:]
        said = " ".join(text.lower().split())
        why_words = set(w for w in re.findall(r"[a-z0-9]+", why.lower()) if len(w) > 3)
        text_words = set(re.findall(r"[a-z0-9]+", said))
        if " because " in said or (why_words and len(why_words & text_words) >= 0.6 * len(why_words)):
            return text + "."               # the instruction already carries its reason
        if re.match(r"(The|This|That|These|Those|It|We|There|Our|An?|So|Since|When|In|On)\s", why):
            why = why[0].lower() + why[1:]          # a sentence start, in the middle of a sentence
        return "%s, because %s." % (text, why)
    return text + "."


def instruction_line(it):
    """The line an always-on item gets in CLAUDE.md: instruction, reason, id."""
    return "- %s [%s]" % (_with_why(it), it["id"])
