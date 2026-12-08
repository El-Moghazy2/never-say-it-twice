# Dashboard starts fresh after a reset

**Their words:**

[image, no text: a screenshot of their terminal next to the dashboard. The demo project had just been reset and the viewer restarted, but all six job boxes were still green on an otherwise empty dashboard.]

**What I did:**

- They sent only the screenshot. I read it as: the six boxes stay green after a reset. The cause was the page, left open from the earlier take, keeping what it had lit.
- I changed the recording viewer (outside this repo) so an open page reloads itself when the viewer is restarted or the project is reset.
- I tested both cases in the browser against a private copy: after a reset the page went back to no boxes lit and line 1 of 8, and after a viewer restart it reloaded.
- I did not re-ask my earlier question about the merge step, since they passed it over.
- I changed nothing in the repo apart from adding this entry.

**Files changed:** none in this repo. Outside it, in the viewer folder: `viewer.py`, `viewer.html`.

**Where it stands:** done. They need to restart the viewer and reload the page once to pick the fix up.
