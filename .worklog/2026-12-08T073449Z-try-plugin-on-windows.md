# try-plugin would not start on Windows

- **Their words:**
  > it says seelct an app to open try-plugin

- **What I did:**
  - I explained why: `try-plugin` is a bash script with no file extension, so outside Git Bash Windows asks which app should open it. My earlier instruction should have said to open Git Bash first, or given a PowerShell command.
  - I gave them one PowerShell line that does what `try-plugin` does (the same two environment variables and the same flags), to run from inside their own project.
  - I changed no code. The full regression is still running in the background.

- **Files changed:** none (only this log entry).

- **Where it stands:** waiting for them to try the plugin interactively. The regression has not reported yet.
