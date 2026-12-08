# The video concept, and three plugin bugs found while preparing it

- **Their words:**
  > Hmm the organizer syas "Voiceover is not required; showing the capability working on screen is enough. You can also leave on-screen text comments, if you need to share extra context :slightly_smiling_face:"
  >
  > Think of the best way to do the video that can be catchy, good and not easy to be forgotten

- **What I did:**
  - I dropped the AI presenter idea, since the organiser says a screen recording with on-screen text is enough. Nothing was uploaded to Canva and nothing was generated.
  - I designed the video as one take: Claude on the left, the live viewer on the right. I extended the viewer (outside this repo) with a ten-second animated opening ("Monday, Tuesday, Wednesday" saying the same thing three times, then the title), captions that appear by themselves when the plugin really does something, a strip showing which files were written, and an end card with the count of jobs shown. I rebuilt the demo project so one session can show all six jobs, and wrote a run sheet with the exact lines to type.
  - I checked the viewer by driving the real hooks against a throwaway project and looking at it in the browser pane: the opening, the captions, all six jobs lighting up and the end card worked. I have not seen it next to a real interactive session.
  - I dry-ran the six-job script headless on Haiku. First version: five of six jobs worked and the lesson step failed in both runs, because my demo project left it unclear which command was the real test command. After I made that unambiguous: two of three runs passed every check; in the third Haiku did not run the failing command at all, so there was no lesson. That variation is in the model, and I told them to rehearse.
  - Preparing this exposed three bugs in the plugin, which I fixed, with new tests:
    1. The launcher probed `python3` on every hook. On this Windows machine that name is a Store stub, and today each call to it stalled for more than two minutes, so every hook stalled. The launcher now finds the interpreter once and remembers it, and on Windows tries `python` first.
    2. A repeat complaint recorded automatically could be attached to the wrong stored item (an unrelated lesson that shared some words), so no block was created. A quoted instruction line now means that line. Also, the "do this instead" script named in a rule was being put on the blocked list; it no longer is.
    3. A secret leak path: the short name the plugin notes for a failed command could include the first argument, which can be a password (`deploy.sh <password>`), and from the scratch it could reach a lesson in the kept files. The name is now the program plus a real subcommand only, matchers pass the secret filter, and the state file gets the same final sweep as the other kept files. This one surfaced because a check of mine tripped over scratch files left by the audit agents' own experiments.
  - Results after the fixes: 427 hook checks pass on this machine, in Docker on Python 3.8, with no Python at all, and in CI on macOS and Ubuntu. I have not re-run the real-session scenario set since these fixes.

- **Files changed:** `solution/hooks/run.sh`, `solution/nsit/enforce.py`, `solution/nsit/shell.py`, `solution/nsit/store.py`, `solution/tests/test_flow.py`, `solution/tests/test_units.py`. Outside the repo: the viewer folder and the demo project.

- **Where it stands:** not finished. Open: re-run the real-session scenarios on the fixed code; read the audit's findings when it reports; the repo is still private and must be public before the deadline. Theirs: rehearse and record the video, then submit.
