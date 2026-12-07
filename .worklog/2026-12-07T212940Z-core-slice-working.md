# Skeleton, canary and the core slice

A progress entry written in the middle of a long reply, at a commit point.

- **Their words:**
  (To two questions I asked after the plan was approved, they picked "never-say-it-twice (Recommended)" for the repo name and "Yes, keep going" for working through the night.)

- **What I did:**
  - I added `.gitattributes` (LF everywhere), `.gitignore`, an MIT licence, and set the owner in the marketplace file.
  - I created the public repo `never-say-it-twice` under their GitHub account with `gh`, renamed the old remote to `upstream`, and pushed `main`.
  - I wrote the plugin skeleton: `hooks.json`, a launcher that always exits 0, and a dispatcher.
  - I ran canary sessions on Haiku with the organisers' exact command in headless mode. Observed: text from the plugin's SessionStart and UserPromptSubmit hooks reached the model; 3 of 3 replies ended with a memory verdict; a forced Stop continuation kept the full answer in the result; a PreToolUse deny reason reached the model and the command did not run.
  - I wrote the core slice: protocol texts, memory-block parser, state store, the writer that applies operations, the renderer for the ledger, archive, `CLAUDE.md` block and rule files, and the secret filter.
  - I wrote a scenario runner that plays scripted person lines against the plugin in a fresh toy project, and two scenarios.
  - Scenario results on Haiku, one run each: "replace an outdated line" passed. "Decision in passing" kept the decision with who and why, scoped it to `src/**`, followed it in a later session and recalled who decided it; it failed one check of mine that wrongly expected the line in `CLAUDE.md`, which I corrected. I have not re-run it after that correction.

- **Files changed:** `.gitattributes`, `.gitignore`, `LICENSE`, `.claude-plugin/marketplace.json`, `solution/.claude-plugin/plugin.json`, `solution/hooks/*`, `solution/nsit/*`, `solution/tests/scenario.py`, `solution/tests/scenarios/*`.

- **Where it stands:** not finished. Jobs 1 and 5 work in first runs on Haiku. Still to build: lessons from failures, scoped delivery by hooks, end conditions checked against git, blocks, then repeated runs, Docker tests and the README. `./check` still fails on the README, which is still the brief.
