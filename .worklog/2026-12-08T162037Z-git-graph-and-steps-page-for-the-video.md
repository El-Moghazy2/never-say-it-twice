# Git graph and steps page for the video

**Their words:**

> how about besides scenario we also add a git flow chart or something like that to show the status of the repo while doing the changes??

> give me a set of instructions to present for the use case, so I will open three windows the local host webpage, the terminal and the steps to perform in the demo so that I can copy and paste in the terminal directly

**What I did:**

- I changed the recording viewer, which lives in a folder outside this repo. I kept a copy of the earlier version next to it first.
- I added a repository panel to the viewer page: branches and commits, what is not committed, and which rule waits for which merge. The server reads this with read-only git commands.
- I added the next line to type as a strip on the page, and a separate steps page that lists the start command, the eight lines and the two closing commands, each with a copy button. The lines come from one scenario file.
- I added an optional flag that puts each next line on the Windows clipboard, an optional layout that leaves the left half of the screen free for the terminal, and a denser layout so the dashboard fits on half a screen.
- I played the six demo steps through the plugin's real hooks with scripted replies and looked at the page in the browser at several sizes. I did not run a real Claude session against the new viewer.
- While testing the clipboard I overwrote what was on their clipboard. I told them.
- I started three reviewer agents on the viewer code, each finding to be checked by another agent. They were still running when I replied.
- I rewrote the run sheet next to the viewer and gave them the instructions for the three windows.
- I changed nothing in the plugin or anywhere else in this repo apart from adding this entry.

**Files changed:** none in this repo. Outside it, in the viewer folder: `viewer.py`, `viewer.html`, `preview.py`, `RUN-SHEET.md` changed; `scenario.json`, `steps.html` and a backup folder added.

**Where it stands:** not finished. The viewer works in the scripted preview. The review is still running, and I will fix what it confirms.
