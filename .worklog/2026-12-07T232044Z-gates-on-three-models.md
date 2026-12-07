# Gates on Haiku, Sonnet and Opus; install test; version 1.0.0

Written at the end of a long reply. The person has not written since they told me to keep working through the night.

- **Their words:** (none since the last entry)

- **What I did:**
  - I ran the scripted scenarios against real sessions, read every failure, and fixed what was a plugin bug. Bugs found this way and fixed: a reversal kept the old block (the rule said "use Vitest" while `npx vitest` stayed forbidden); "after all" was read as an end condition; free text in `forbid` was accepted as a command and a path; a reason was printed twice; a two-word task trigger did not match a prompt with only its head noun; a line named by the label the plugin shows (`[CLAUDE.md line 5] ...`) was not found, so the outdated line stayed; asking "what are the rules?" did not surface scoped items.
  - Several failures were mistakes in my own checks (for example a regex where "because Jest" matched "use Jest"); I corrected those checks and said so in the commit messages.
  - Results as observed, all headless with the organisers' flags:
    - Haiku, last full regression (23 scenarios, twice each): 44 of 46. The two failures were the handle bug above (fixed afterwards, then 5 of 5 on that scenario) and a check of mine that was too strict (Claude rebuilt and ran the generator, which the rule asks for).
    - Sonnet: 14 of 16 on the first eight scenarios (both failures were one outdated check), and the long project once: passed.
    - Opus: 16 of 17 (the failure was my runner not allowing the PowerShell tool; passed after that), including the long project.
    - The long four-session project: 3 of 3 on Haiku.
  - I tested the harshest setup I know of: `CLAUDE.md` loading off, no shell tool, no edit permission. A decision was captured in one turn and recalled in the next session with who, when and why.
  - I installed the plugin from the public GitHub repo with one command into a scratch project, ran a session with the installed copy (it recorded a decision), then uninstalled it and removed the marketplace entry from their Claude Code config.
  - Docker gates on the final commit: Python 3.8 on Linux (399 checks) and a container with no Python and no git. Both pass. `./check` from a fresh clone of the public repo: "All good."
  - I set the plugin version to 1.0.0 and pushed everything to `main`.

- **Files changed:** `README.md`, `solution/.claude-plugin/plugin.json`, `solution/nsit/*`, `solution/tests/*`.

- **Where it stands:** the plugin is built, pushed and passes `./check`. Waiting for them for the parts only they can do: the demo video and the submission form. Not verified by me: an interactive session (every run was headless `claude -p`), and macOS (Linux was tested in Docker, Windows natively). I have not seen a full regression with zero failures in a single pass; the fixes after the last one were re-run only on the scenarios they touch.
