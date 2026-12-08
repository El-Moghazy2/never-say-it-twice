# How Linux and macOS were tested

**Their words:**

> Linux on Python 3.8, and CI on macOS and Ubuntu how was the testing on linux and macos done?

**What I did:**

- I read the CI workflow and the Docker test script in the repo, and checked the results of three CI runs on GitHub.
- I explained the two ways: on this machine in Docker (a Linux image with Python 3.8, and a second one with no Python at all), and on GitHub's own macOS and Ubuntu machines on every push.
- I said plainly what was not tested: no real Claude Code session was ever run on Linux or macOS. The scenario runs with Claude on Haiku were all on Windows.
- I confirmed the last commit that changed the plugin passed on both macOS and Ubuntu, and that the recent red runs are a macOS machine that GitHub could not provide, not a failing test.
- I suggested one clearer sentence for the description in the submission draft. I did not change the draft.
- I changed nothing in the repo apart from adding this entry.

**Files changed:** none

**Where it stands:** waiting for them. They decide whether to change the sentence in the draft.
