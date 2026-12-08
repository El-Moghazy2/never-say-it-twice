# Claude was started in the preview folder

**Their words:**

> cd "[removed]"; $env:NSIT_DEBUG="$env:TEMP\nsit-demo-debug.log"; $env:CLAUDE_CODE_DISABLE_AUTO_MEMORY='1'; $env:ENABLE_CLAUDEAI_MCP_SERVERS='false'; claude --model haiku --setting-sources project,local --plugin-dir [removed]

(They interrupted that message, then sent the next one.)

[image, no text: a screenshot of Claude Code next to the dashboard. Claude had answered the first demo line and ended with "memory: none", and the dashboard still showed nothing remembered.]

**What I did:**

- I read the two together: the start command they pasted goes into the preview's throwaway folder, not the demo project, and the screenshot shows Claude running in that folder while the dashboard watches the demo project. That is why the dashboard stayed empty.
- I checked the running processes and the demo project: the real viewer was running on the demo project, and the demo project was untouched.
- The command came from the steps page of the preview, which filled in the preview's folder. I changed that page (outside this repo) so that in a preview it says it is a preview, shows no start command, and names the project it belongs to. I checked the flag and the notice on a private copy.
- I told them how to exit that session and start Claude in the demo project.
- I changed nothing in the repo apart from adding this entry.

**Files changed:** none in this repo. Outside it, in the viewer folder: `viewer.py`, `preview.py`, `steps.html`.

**Where it stands:** waiting for them to start Claude in the right folder and try again.
