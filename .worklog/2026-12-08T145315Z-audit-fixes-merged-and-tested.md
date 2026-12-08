# Audit fixes merged and tested

**Their words:**

(No new message from them since the last entry. This entry follows the fix run finishing in the background.)

**What I did:**

- The fix run I had started earlier finished. It was fifteen helper agents: five wrote the fixes for the confirmed audit findings, one group of modules each, in separate worktrees; five reviewed those patches and reported 47 defects (11 marked must fix); five repaired them. Each told me that the unit checks and the hook tests passed in its own worktree. None of them ran a real Claude session.
- I merged the five repaired patches into one tree. The two test files were changed by all five, so I merged those by hand and checked that every test of every group is in the result once. Three checks failed where two patches met; I read each and changed the expectation (the behaviour was the intended one in all three).
- I ran the tests on the merged code: unit checks pass; 1,352 hook checks pass on Windows and on Python 3.8 in Linux (Docker); the no-Python gate passes.
- I replayed all 23 scenarios on Haiku twice: 46 of 46 passed. The before-commit scenario passed 3 of 3 headless and once in a real interactive session. For the interactive run I used the demo folder in their home folder, which the runner wipes, and rebuilt it afterwards with the reset script.
- I measured the experimental "second look" question on Haiku with a reviewer's scenario (a rule given as the first message): kept in 5 of 13 runs with it and 3 of 13 without. That is not a clear gain for an extra turn, so I switched it off; the code stays, behind one constant.
- I corrected the README where the audit found it untrue: what is written where (the project's own instruction lines, a CLAUDE.md in a sub-folder, what the temp scratch holds, the launcher's cache file), when a rule is enforced, the debug switch, three more limits, the test count, and the wording of two extension bullets.
- I removed the 13 worktrees the fix run left in the repo and their local branches.
- I committed and pushed this as 6b3ecae. CI passed on macOS and Ubuntu.
- Reading what the Haiku runs had kept, I found two more things and fixed them myself: (1) when the plugin's own check reports an outdated instruction line and Claude corrects it, the ledger often said "why: not stated" and "the person via chat" for something nobody said; it now records the reason and the source "found by checking the project's files"; (2) a memory block with the same key twice ("replaces: the old line", then "replaces: none") left the outdated line in CLAUDE.md. I added tests for both, ran the hook tests again (1,372 pass on Windows and on Python 3.8 in Linux), replayed the lesson, decision, reversal and replace scenarios on Haiku (all passed), and committed and pushed it as c177a31. CI passed on macOS and Ubuntu, and both Docker gates pass on that commit.
- I updated my own memory note about the state of the entry. It is outside the repo.

Not fixed, and known:

- A rule given as the first message together with work to do now is kept by Haiku in fewer than half the runs; Haiku reads it as a task.
- The reviewers' open notes that the repair agents left alone on purpose, for example: a fourth English word in a forbid entry gives a matcher that never matches; the second command of a quoted forbidden list is not blocked; a slash-separated made-up value is read as a path by the secret filter.
- The audit findings I had already decided to leave alone (listed in the entry "what the audit found").

**Files changed:**

- README.md
- solution/nsit/capture.py, enforce.py, engine.py, instr.py, render.py, sanitize.py, scope.py, shell.py, stale.py, store.py, texts.py, tools.py, until.py, util.py, writer.py
- solution/tests/test_flow.py, solution/tests/test_units.py
- .worklog/2026-12-08T145315Z-audit-fixes-merged-and-tested.md
- Outside the repo: the demo folder was wiped and rebuilt; my memory note was updated.

**Where it stands:**

Done: the audit fixes are on `main`, pushed and tested. Waiting for them: the repo is still private and has to be made public before Wednesday 9 December 09:00 CET; the demo video and the hand-in form are theirs. `./check` shows no FAIL and one WARN, a personal path quoted in an earlier work-log entry, which I may not edit.
