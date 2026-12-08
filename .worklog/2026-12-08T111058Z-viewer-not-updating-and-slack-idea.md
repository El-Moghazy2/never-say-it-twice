# Viewer page did not seem to update; idea of optional features such as Slack

**Their words:**

> I don't see how this html operates, it doesn't seem to be updating

> what if we added other features that can be enabled or disable, like monitoring a slack channel for incomming rules.

**What I did:**

- I looked for why the live viewer page (a helper for the demo video, kept outside this repo) looked frozen. I found two causes. The page started behind a dark intro screen that only went away on a key press, and a copy of the page opened as a file instead of through its local address cannot fetch any data, so it never changes.
- I changed the viewer page so it opens on the dashboard, with the intro played only on Space, and put the key hints in its header.
- I started the viewer on a throwaway copy of the demo project and played the six demo steps through the plugin's real hooks to watch the page react. The app's browser pane was not visible at the time, so I only saw it catch up to the first step there.
- I wrote a one-command preview script next to the viewer. It builds a throwaway project, starts the viewer, opens the browser and plays the six steps a few seconds apart with scripted replies standing in for Claude. I ran it in a test mode without the browser: all six steps ran, the kept files held what I expected (two lines in the managed block, the scoped rule ended after the merge, two denies in the plugin log).
- I updated the run sheet for the video: a section for the preview command, and step 3 now says to type the address and what the page shows before anything is stored.
- I stopped the test servers, deleted the throwaway projects and the debug log, and rebuilt the demo project clean.
- On the Slack idea I did not build anything. I answered that I advise against adding it before the deadline, and why (in the reply).
- The audit of the entry against the judging criteria, started earlier by me as a workflow of helper agents, was still running when I wrote this; I have not reported its results yet.

**Files changed:** none in this repo besides this entry. Outside the repo: the viewer page, a new preview script and the run sheet in the viewer folder.

**Where it stands:** The viewer question is answered and the preview is ready for them to run. The Slack idea is waiting for them: my advice is not to build it now. The audit results are still to come.
