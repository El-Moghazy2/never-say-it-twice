# A live memory viewer for the demo video

- **Their words:**
  > to make the video, I want to make it cool and make things move around text or whatever, what is the best you can do this?

- **What I did:**
  - I pointed out that the brief asks for a screen recording only, so the motion has to come from something real on the screen, not from an animated explainer.
  - I built a small viewer outside this repo (a folder named `nsit-viewer` in their home folder): a Python script that only reads a project's `state.json`, `CLAUDE.md`, rule files and the plugin's development log, and one page that shows them live. Items slide in as cards, a strip of the six jobs lights up as each is shown, replaced lines and ended rules move to an archive lane, and a blocked tool call shakes its card and raises a red notice. It is not part of the plugin and is not in the hand-in.
  - I tested it by driving the real hooks against a throwaway project and looking at the page in the browser pane: capture, a replaced line, a rule ending after a merge and a block all showed as intended. I moved the notices to the bottom after seeing them cover the job strip. I then stopped the test server and deleted the throwaway project.
  - I did not test it side by side with a real interactive Claude session; they will see that when they rehearse.
  - I gave them the steps to record with it. The audit of the entry is still running in the background.

- **Files changed:** none in this repo (only this log entry). Outside the repo: the viewer folder.

- **Where it stands:** waiting for them to rehearse and record. The audit has not reported yet.
