# Planned Slack and email sources added to the README

**Their words:**

> Yes, add it

(sent together with the `/workflow-authoring` command)

> and also extenfd ghe ide to email

**What I did:**

- I added a section "Planned, not part of this entry" at the end of `README.md`. It describes optional sources, off by default, that would propose rules from a Slack channel or an email inbox, with the person in the session confirming before anything is kept. It says plainly that none of this is built and that the plugin as handed in makes no network call.
- I first wrote the section for Slack only; when they asked for email as well, I rewrote it to cover both.
- While in the README I corrected the number of hook-level checks from "about 350" to "about 440". I ran `solution/tests/test_flow.py` to confirm: 444 checks, 0 failed.
- I ran `./check`: no FAIL, 1 WARN (the same earlier work log entry that quotes a personal path).
- I did this by myself, without helper agents, because it was a small text edit. No plugin code was changed.

**Files changed:** `README.md`

**Where it stands:** Done. The Slack and email idea is written down as planned work only; nothing was built. Still open from before: the audit results have not come back, and the repo is private and has to be public before the deadline.
