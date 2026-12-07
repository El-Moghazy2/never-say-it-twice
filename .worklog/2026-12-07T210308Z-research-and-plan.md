# Research, red-team review and the approved plan

This entry covers several replies. Plan mode was on for all of them and blocked file writes, so I could not add an entry after each one.

- **Their words:**
  > so what is the best way to address all the points? is it memory based? I want you to make a deep search of the literature to check the best solutions in research or even in tools that have been implemented before and tell me the best way to solve all the points to win the hackathon.

  (They also ran the `/workflow-authoring` command with this message.)

  > [pasted: screenshot of a Slack thread asking which model plugins are run with, about 10 lines] I want you also to check this from the slack q and a

  > Constantin is an organizer so check what he mentioned

  > you can also score with Opus no problem

  > what is remaining now?

  (To two questions I asked, they picked "Create it for me" for the hand-in repo and "Not said, design for both" for how scored sessions are run.)

  > still running?

  (They then approved the plan.)

- **What I did:**
  - I checked the local setup with read-only commands: Claude Code 2.1.323, Docker Desktop installed but stopped, `python` 3.13 but no working `python3`, no `jq`.
  - I ran a research workflow. Seventeen helper agents read the official Claude Code docs, the organisers' public guide and toolkit, the research literature on agent memory, and existing memory tools. Three of them re-checked the Claude Code facts against the docs. They reported back to me; I read their findings.
  - I drafted a design and ran a second workflow in which six helper agents attacked it (hidden scenarios per job, platform correctness, feasibility, secrets and false blocks). I folded their fixes into the design.
  - I took the Slack screenshot into account: an organiser said plugins run on "haiku to sonnet", so the design targets Haiku as the weakest case. They told me Opus runs are fine for our own tests.
  - I answered their status questions and asked the two questions noted above.
  - I wrote the plan to the plan file (outside this repo) and they approved it.
  - During plan mode I saved one extract of the research output to a temporary scratch file outside the repo so I could read it.
  - Nothing was run against a live Claude session. The design's reliance on hook text reaching the model is still untested.

- **Files changed:** none in the repo before this entry.

- **Where it stands:** not finished. The plan is approved and the build is starting: work log, hygiene files, the user's own public repo, then the plugin skeleton and a canary test.
