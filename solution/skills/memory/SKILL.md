---
name: memory
description: Show what the never-say-it-twice project memory keeps for this project - every rule with its reason, who said it, where it applies, when it ends and how it is enforced. Use when the person asks what is remembered, why a rule exists, who decided something, or wants to change or drop a rule.
---

Read `.claude/memory/ledger.md` in the project root and show the person the active items as a short table: id, rule, why, source, applies, until, enforcement.

If they ask what ended or was replaced, read `.claude/memory/archive.md` as well.

If there is no ledger yet, say that nothing has been recorded for this project.

To change or drop an item, do not edit those files: they are rendered by the plugin and a hand edit is overwritten. End your reply with a memory block instead, and the plugin rewrites the files:

- to change an item: `op: update <id>` with the fields that change;
- to drop an item: `op: end <id>` with `why:` the person's reason.
