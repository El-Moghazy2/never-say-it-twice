# never-say-it-twice

A Claude Code plugin that gives Claude a project memory. It keeps what you decide and why, ends a rule when its condition is met, brings a rule up only where it belongs, learns from commands that fail, keeps your instruction files short, and blocks an action when the reminder keeps being ignored.

It is not a memory database. It is a small ledger of typed, scoped, expiring items in plain files in your project, delivered through Claude Code's own instruction loading and kept true by hooks. Claude only fills in a few plain fields; code does everything mechanical.

## Install

In a Claude Code session:

```
/plugin install never-say-it-twice --marketplace El-Moghazy2/never-say-it-twice
```

Or from a shell, in the project you want it in:

```bash
claude plugin install never-say-it-twice --marketplace El-Moghazy2/never-say-it-twice --scope project
```

Or load it for one session from a checkout of this repo:

```bash
claude --plugin-dir /full/path/to/this-repo/solution
```

It needs Python 3.8 or newer on the PATH (`python3` or `python`), standard library only, and git for the checks that look at branches and tags. Without Python the plugin stays silent, tells Claude once per session that it is inactive, and whatever it wrote earlier still loads. On Windows it needs Git for Windows, because hooks run through `sh`.

## What it does

| Job | What happens |
|---|---|
| Remember what was agreed, and why | When you state something that holds beyond the current task, Claude ends its reply with a small `memory` block. The plugin stores the rule, the reason, who said it, the date and the session. A later session gets it back with the reason and the name. |
| Know when a rule stops applying | "Until the redesign is merged", "until v2.3 ships", a date: the plugin works out which branch or tag you mean, records where the repository stood, and checks with read-only git at every session start and every prompt. A plain merge, a squash merge and a deleted branch all end the rule. So does you saying "the redesign is merged". Paths that an instruction names are checked too: a moved file is rewritten in place, a deleted one is flagged. |
| Apply a rule only where it belongs | A rule for a folder becomes a path-scoped file in `.claude/rules/`, which Claude Code loads only when a matching file is touched. A rule for a task or a command is shown only when your message is about that task or Claude is about to run that command. Nothing is matched on loose word overlap, so a rule for `src/api` stays out of `src/web`. |
| Learn from what went wrong | When a command fails because it is not how the project is run (missing script, command not found), Claude is asked for a lesson once it finds what works. The lesson becomes one line, replaces the instruction that named the wrong command, and the old command gets a one-time notice pointing to the working one. Failing tests and network errors are not lessons. |
| Keep the instructions clean | Claude never rewrites a file. It says what changed, and code merges it: a repeat is ignored, a newer statement replaces the older line, the outdated line goes to an archive. If `CLAUDE.md` would pass 200 lines the plugin writes to a rule file instead. |
| Stop a rule being broken again | When you say a rule was broken again, the plugin takes that rule under its care where it stands, works out the command or path it forbids, and denies the tool call from then on. The message says the rule, who set it, why, what to do instead and how you lift it. |

## What it writes, and where

Everything is inside your project. Nothing is written to your home folder.

| File | What it is |
|---|---|
| `.claude/memory/ledger.md` | The readable record. For each item: the rule, why, source (who, date, session), where it applies, when it ends, how it is enforced. Not loaded into Claude's context. |
| `.claude/memory/archive.md` | Items that ended or were replaced, with the date and the reason. Not loaded into context. |
| `.claude/memory/state.json` | The same items with their machine fields. The other files are rendered from it. |
| `CLAUDE.md` | One block between two HTML comment markers, with one line per item that applies everywhere: the instruction, the reason, an id. Outside that block the plugin only removes a line when a newer statement from you replaces it, or fixes a path that moved. If the project has only `AGENTS.md`, the new `CLAUDE.md` starts with `@AGENTS.md` so that file keeps loading. |
| `.claude/rules/memory-<id>.md` | One file per path-scoped item, with a `paths:` list. |
| `.claude/rules/project-memory.md` | Used in place of the `CLAUDE.md` block when `CLAUDE.md` is already near 200 lines. |
| A folder in the system temp directory | Per-session scratch: flags, ids, counts and hashes. No text from your prompts or tool output. Deleted after a day. |

To change or drop an item, tell Claude ("drop the pnpm rule", "that only applies to the API now"). Hand edits to the generated files are overwritten at the next session start. The `/never-say-it-twice:memory` skill shows what is kept.

## Secrets

Nothing reaches a kept file without passing one filter. Only short, distilled fields are stored; never a raw prompt, tool output, an error message or a full command line. The filter removes:

- key and token shapes of common providers, private key blocks, credentials inside URLs, bearer tokens;
- every value found in the project's env-style files and credential files, and in secret-named environment variables (read at write time, held in memory only);
- secret-looking values seen earlier in the session in a prompt or in command output (kept only as salted hashes in the temp scratch);
- values that follow "password:", "token is" and similar;
- long random-looking strings.

A field that loses too much to this is not stored, and Claude is asked to name the variable or file instead of the value. Every kept file is swept again after each write.

## Network and model calls

None. The plugin makes no network call and starts no model call of its own. Hooks run local Python and read-only git. The distilling is done by the session's own model as part of its reply.

## How it works

- `hooks/hooks.json` registers six events: SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, PostToolUseFailure and Stop. Each runs `sh hooks/run.sh <Event>`, which finds Python and always exits 0. A block is always JSON on stdout, never an exit code, so a broken hook cannot block your work.
- At session start Claude is told how the memory works and what applies everywhere. On every prompt it is asked for a verdict: a memory block, or the line `memory: none`. If a reply has neither, the Stop hook asks once for the same reply with the verdict added.
- Only the three turn-boundary hooks write project files. The tool hooks only read, so parallel tool calls cannot corrupt anything.
- Blocks use structured matchers checked by code: literal command prefixes and path globs. A shell command is tokenised and only the head of each segment is compared, so `git commit -m "drop npm install"` is not mistaken for `npm install`. A matcher that would catch a bare core tool, an everyday command, the command it recommends, or a third of the project is refused, and the rule stays a reminder.
- A condition the plugin cannot check (git error, no repository) never hard-blocks.

The code is in `solution/nsit/`, one module per concern, with a comment at the top of each saying what it does and why.

## Tests

```bash
python solution/tests/test_units.py     # parser, shell tokeniser, globs, secret filter
python solution/tests/test_flow.py      # the real hooks against throwaway git repositories, about 440 checks
python solution/tests/scenario.py solution/tests/scenarios/*.txt --model haiku --runs 3
```

The first two need no Claude session. The third plays scripted person lines against real sessions, started with the same flags as `./try-plugin`, in a fresh toy project per run; it uses your Claude usage.

## Limits

- The cue words that make the plugin show related lines or suspect a repeat complaint are English. Capture itself does not depend on them: the verdict is asked on every prompt.
- A rule is enforced only when a command or a path can be worked out for it. A rule about style ("keep functions small") stays a reminder.
- Path-scoped delivery relies on Claude Code's rule loading plus a hook that shows the rule after a matching file was touched. A rule cannot be shown before the very first write to a new file, unless your message named the path.

## Extensions

- **A command that keeps failing becomes an instruction.** A wrong-command failure produces a lesson and a one-time redirect; if the old command later works again, the lesson is retired by itself.
- **An instruction backed by a check.** A rule that forbids a command or an edit is enforced by the PreToolUse hook, not by repeating the text.
- **Instructions that no longer matter are retired.** Rules end on their condition, stale paths are fixed or flagged, and ended items leave the instruction files for the archive.

## Planned, not part of this entry

- **Rules proposed from where the team already talks.** Optional sources, each off by default, that turn a message such as "from now on, money is integer cents" into a proposed item with its author and date as the source:
  - a Slack channel the team picks;
  - an email inbox or label, for decisions that arrive by mail (a client's sign-off, a lead's "we agreed that...").

  A source would only propose: the person in the session confirms before anything is kept, because a channel message or an email is not something they said in the session, and anyone can write one. Each source would run as a separate component with its own credentials kept outside the project, so the plugin's hooks would still make no network call and no kept file could hold a token or an address. None of this is built; the plugin as handed in makes no network call.
