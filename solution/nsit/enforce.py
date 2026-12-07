"""Enforcement: turning a rule that keeps getting broken into a block.

(First version: records what a block says about forbidden commands and paths. Matching tool calls
and denying them is added in a later step.)
"""
from __future__ import annotations


def configure(root, data, sdir, item, raw):
    """Read forbid / before / instead from a memory block into the item's enforcement fields."""
    return


def strike(root, data, sdir, st, target, raw, relax=False):
    """The person says a rule was broken (or, with relax, that it may be eased)."""
    if not target:
        return False, None
    en = target["enforce"]
    if relax:
        en["level"] = "text"
        en["breaches"] = 0
        return True, None
    en["breaches"] = int(en.get("breaches") or 0) + 1
    return True, None
