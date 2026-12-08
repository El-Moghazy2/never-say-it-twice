#!/usr/bin/env python3
"""Unit checks for the pure parts of the plugin. Standard library only; run with any Python 3.8+:

    python solution/tests/test_units.py

Secret-shaped strings are built at run time so that no file in this repo contains one.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nsit import capture, instr, sanitize, scope, shell, tools   # noqa: E402

FAILS = []


def check(name, cond):
    if not cond:
        FAILS.append(name)
        print("FAIL  " + name)


def heads(cmd):
    return [" ".join(s["argv"][:3]) for s in shell.parse(cmd) if s["argv"]]


def runs(cmd, prefix):
    return any(shell.starts_with(s["argv"], prefix) for s in shell.parse(cmd))


# ---------------------------------------------------------------- shell

check("plain", runs("npm install", "npm"))
check("chain", runs("cd web && npm install lodash", "npm install"))
check("sudo", runs("sudo npm ci", "npm"))
check("env", runs("env CI=1 npm install", "npm"))
check("assign", runs("CI=1 FOO=bar npm install", "npm"))
check("path head", runs("/usr/local/bin/npm ci", "npm"))
check("sh -c", runs('sh -c "npm i"', "npm"))
check("bash -lc", runs("bash -lc 'cd x && npm install'", "npm install"))
check("timeout", runs("timeout 120 npm test", "npm test"))
check("npx runner", runs("npx prisma migrate dev", "prisma migrate"))
check("subshell", runs("echo $(npm root)", "npm"))
check("pipe", runs("cat x | npm install", "npm"))
check("not in commit message", not runs('git commit -m "drop npm install; use pnpm"', "npm"))
check("not in grep", not runs("grep -rn 'npm install' docs/", "npm"))
check("not in echo", not runs('echo "run npm install"', "npm"))
check("not pnpm", not runs("pnpm install", "npm"))
check("heredoc body", not runs("cat > README.md <<EOF\nnpm install\nEOF", "npm"))
check("git push only", runs("git push origin main", "git push") and not runs("git pull", "git push"))
check("unreadable is no match", shell.parse('echo "unterminated') == [])
check("redirect target", "generated/a.js" in shell.parse("echo x > generated/a.js")[0]["writes"])
check("read only cat", shell.is_read_only(["cat", "a"]) and not shell.is_read_only(["sed", "-i", "s/a/b/", "f"]))
check("read only git", shell.is_read_only(["git", "diff"]) and not shell.is_read_only(["git", "mv", "a", "b"]))
check("head_of", shell.head_of(["npm", "test", "--", "-x"]) == "npm test")
check("head_of drops values", shell.head_of(["psql", "-p5432"]) == "psql")
check("head_of never keeps an argument of an ordinary program", shell.head_of(["deploy.sh", "walnut-ferry-88"]) == "deploy.sh"
      and shell.head_of(["./scripts/deploy.sh", "prod", "hunter2"]) == "deploy.sh" and shell.head_of(["curl", "example.org"]) == "curl")
check("head_of keeps a real subcommand", shell.head_of(["git", "push", "origin"]) == "git push"
      and shell.head_of(["docker", "compose", "up"]) == "docker compose" and shell.head_of(["git", "-C", "x", "push"]) == "git")
check("head_of rejects a value posing as a subcommand", shell.head_of(["npm", "tok3n-88"]) == "npm")
check("head_of keeps the script an interpreter runs", shell.head_of(["sh", "scripts/run-tests.sh"]) == "sh scripts/run-tests.sh"
      and shell.head_of(["node", "scripts/check.js", "--fast"]) == "node scripts/check.js"
      and shell.head_of(["bash", "-x", "./scripts/Run.sh", "unit"]) == "bash ./scripts/Run.sh")
check("head_of keeps no other argument of an interpreter", shell.head_of(["sh", "hunter2"]) == "sh"
      and shell.head_of(["node", "/etc/x.js"]) == "node" and shell.head_of(["python", "../x.py"]) == "python"
      and shell.head_of(["python", "-m", "pytest"]) == "python" and shell.head_of(["node", "-e", "require('x.js')"]) == "node")
check("flag later in the command", runs("git push origin main --force", "git push --force")
      and runs("git commit --allow-empty -m wip --no-verify", "git commit --no-verify"))
check("another flag is no match", not runs("git push --force-with-lease", "git push --force")
      and not runs("git push", "git push --force") and not runs("git push origin main", "git push --force")
      and not runs("git pull --force", "git push --force"))
check("flag in its old place still matches", runs("git push --force origin main", "git push --force")
      and runs("rm -rf build", "rm -rf build") and runs("rm -rf build", "rm -rf") and not runs("rm -r build", "rm -rf"))
NULLS = ("ls src 2>&1", "ls src 2>/dev/null", "ls src >/dev/null", "ls src &>/dev/null", "ls src 2>nul", "ls src 2>$null",
         "ls src > /dev/null 2>&1", "ls src 1>&2", "ls src > /dev/stderr", "ls src >/dev/tty")
check("a redirect to a stream or to nowhere is not a write", all(shell.parse(c) == [{"argv": ["ls", "src"], "writes": []}] for c in NULLS))
check("a redirect to a file is still a write", shell.parse("echo x > src/web/pricing.html")[0]["writes"] == ["src/web/pricing.html"]
      and shell.parse("npm test > out.log 2>&1") == [{"argv": ["npm", "test"], "writes": ["out.log"]}]
      and shell.parse("npm test 2>err.log")[0]["writes"] == ["err.log"])
check("a number that is an argument stays one", shell.parse("echo 2 > f.txt") == [{"argv": ["echo", "2"], "writes": ["f.txt"]}])
check("the project's own complaint is a wrong-setup failure", all(tools.ENV_FAILURE.search(s) for s in (
    "Error: DATABASE_URL is not set", "SHOP_ENV must be set to test", "'NODE_ENV' must be set", "Missing environment variable SHOP_ENV",
    "Run `npm run build:fixtures` first", 'Please run "make setup" first.', "Refusing to run: SHOP_ENV must be \"test\"")))
check("the plain words of a failing test are not", not any(tools.ENV_FAILURE.search(s) for s in (
    "AssertionError [ERR_ASSERTION]: total must be set before checkout", "x returns 400 when the price is not set (3 ms)",
    "1) Cart total must be set to zero for an empty cart:", "Test run failed at first error",
    "migrations should run before seeding, seeding ran first", "expected the scheduler to run the nightly job first",
    "Environment variables loaded from .env", "AssertionError [ERR_ASSERTION]: math is broken")))

# ---------------------------------------------------------------- scope

check("glob **", scope.matches(["src/api/**"], "src/api/v1/price.js"))
check("glob sibling", not scope.matches(["src/api/**"], "src/web/title.js"))
check("glob star stays in folder", not scope.matches(["src/*.js"], "src/api/price.js"))
check("glob ext", scope.matches(["**/*.test.ts"], "a/b/c.test.ts") and scope.matches(["**/*.test.ts"], "c.test.ts"))
check("plain folder", scope.matches(["generated"], "generated/client.js"))
check("braces", scope.matches(["src/{api,web}/*.js"], "src/web/title.js"))
check("has_word stem", scope.has_word("add a migration for users", "migrations"))
check("has_word whole", not scope.has_word("the released notes", "lease"))
check("has_word head noun", scope.has_word("add tests for price.js", "unit tests") and not scope.has_word("fix the typo", "unit tests"))
check("a bare extension glob means every folder", scope.fix_glob("x", "*.test.js", []) == "**/*.test.js"
      and scope.matches([scope.fix_glob("x", "*.test.js", [])], "src/api/price.test.js"))
check("other globs are left as written", scope.fix_glob("x", "src/*.js", []) == "src/*.js" and scope.fix_glob("x", "**/*.md", []) == "**/*.md"
      and scope.fix_glob("x", "*", []) == "*")
PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
check("a new file in a real folder is a path", scope.prompt_paths(PLUGIN, "Create nsit/refunds.py with a helper", []) == ["nsit/refunds.py"])
check("and/or is not a path", scope.prompt_paths(PLUGIN, "Read and/or write it, nsit/hooks style, see no/such.py and ../nsit/x.py", []) == [])

# ---------------------------------------------------------------- capture

B = "Done.\n\n```memory\nop: add\nkind: decision\nrule: Run tests with `pnpm test`\nwhy: npm rewrote the lockfile\nwho: Sara\napplies: everywhere\nuntil: none\nreplaces: none\n```\n"
items = capture.parse(B)
check("one item", len(items) == 1 and items[0]["rule"] == "Run tests with `pnpm test`")
check("verdict block", capture.has_verdict(B))
check("verdict none", capture.has_verdict("All good.\n\nmemory: none") and capture.has_verdict("ok\n**memory: none**"))
check("no verdict", not capture.has_verdict("All good."))
two = "```memory\nop: add\nrule: Keep API responses snake_case\nwhy: the mobile client depends on it\nop: add\nrule: No new endpoints under /v1\nwhy: frozen for the audit\n```"
check("two items", len(capture.parse(two)) == 2)
check("yaml fence with op", len(capture.parse("```yaml\nop: end m3\nwhy: redesign merged\n```")) == 1)
check("unfenced", len(capture.parse("Noted.\nop: add\nrule: Use zod for validation\nwhy: yup types are a mess\n\nThanks")) == 1)
check("loose block kept", capture.parse("```memory\nProject uses pnpm, not npm.\n```")[0]["rule"].startswith("Project uses pnpm"))
twice = capture.parse("```memory\nop: add\nrule: Run tests with `sh run.sh`\nreplaces: Run tests with `make test`.\nreplaces: none\n```")[0]
check("a key written twice: none does not erase the value", twice["replaces"] == "Run tests with `make test`.")
twice = capture.parse("```memory\nop: add\nrule: Run tests with `sh run.sh`\nwhy: not stated\nwhy: make is not installed\n```")[0]
check("a key written twice: a value replaces none", twice["why"] == "make is not installed")
twice = capture.parse("```memory\nop: add\nrule: Use zod\nwhy: yup types are a mess\nwhy: and zod is smaller\n```")[0]
check("a key written twice: two values are joined", twice["why"] == "yup types are a mess and zod is smaller")
check("url value", capture.parse("```memory\nop: add\nrule: Docs live at https://example.org/docs\nwhy: one place\n```")[0]["rule"].endswith("/docs"))
check("other code fence ignored", capture.parse("```js\nconst op = 1\n```") == [])

# ---------------------------------------------------------------- instr

check("similar reversal", instr.similarity("Use Jest for unit tests", "Use Vitest for unit tests") >= 0.6)
check("not similar", instr.similarity("Use pnpm for installs", "Keep functions small") < 0.3)
check("with_block add", instr.MARK_BEGIN in instr.with_block("# A\n\ntext\n", ["## Project memory", "", "- x [m1]"]))
check("with_block remove", instr.with_block(instr.with_block("# A\n", ["- x"]), []) == "# A\n")
check("with_block idempotent", instr.with_block(instr.with_block("# A\n", ["- x"]), ["- x"]) == instr.with_block("# A\n", ["- x"]))

from nsit import texts   # noqa: E402
line = texts.instruction_line({"id": "m3", "text": "Every exported function has a JSDoc comment so the docs generator works",
                               "why": "Dana asked for it so the docs generator works"})
check("reason not repeated", line.count("docs generator works") == 1)
line = texts.instruction_line({"id": "m1", "text": "Use pnpm for installs", "why": "npm rewrote the lockfile"})
check("reason added", line == "- Use pnpm for installs, because npm rewrote the lockfile. [m1]")

# ---------------------------------------------------------------- engine: how a prompt is read

import glob   # noqa: E402
from nsit import engine, until   # noqa: E402


def one_off(prompt):
    """The one-off decision of engine.user_prompt, on its own."""
    return bool(engine.ONE_OFF.search(prompt)) and not engine.STRONG.search(prompt) and (
        not engine.REPEAT.search(prompt) or bool(engine.ONCE.search(prompt)))


for said in ("Tomas settled it: errors are JSON. For this task, just tell me what price.js exports.",
             "On this branch we are fixing the checkout. By the way, Priya and I agreed we use zod.",
             "Please update this one: src/web/pricing.html", "Change the headline for this ticket.",
             "Fix it in this PR and note that Dana wants zod in this commit too."):
    check("ordinary words are not a one-off: " + said[:30], not one_off(said))
for said in ("Skip the changelog just this once, it is a typo fix.", "Skip the changelog for this PR only.",
             "Only for this PR, skip the changelog.", "Skip the lint step this time.", "Just this one, no tests.",
             "Use npm just this once. I know the rule says never, but the mirror is down.",
             "go ahead and use npm again, just this once"):
    check("one-time wording is a one-off: " + said[:30], one_off(said))
check("a complaint is never a one-off", not one_off("Again! This time you ran npm install in src/web. Make it stop."))
for said in ("Use npm again today only, the mirror is down.", "You can use npm again, only for now.",
             "Run it again, but only for this PR skip the changelog.", "Skip the changelog again, this commit only."):
    check("one-time wording stays a one-off next to 'again': " + said[:30], one_off(said))
check("ONCE is ONE_OFF without 'this time'", not engine.ONCE.search("Skip the lint step this time.")
      and not [s for s in ("just this once", "only for now", "today only", "just for this task", "this PR only",
                           "one-off", "as an exception") if not (engine.ONCE.search(s) and engine.ONE_OFF.search(s))])
for said in ("Go ahead and change the headline in src/web/pricing.html", "Add an override style block to the page",
             "Even though it is late, change the headline", "You ran npm again even though I told you to use pnpm."):
    check("request wording is no exception: " + said[:30], not engine.EXCEPTION.search(said))
for said in ("allow m1 once", "Override the rule for this file", "Make an exception for the mirror", "Do it despite the rule"):
    check("an exception in so many words: " + said[:30], bool(engine.EXCEPTION.search(said)))

check("'once that is noted' is no end condition", engine.until_hint(
    "Priya and I agreed we stop using default exports. Once that is noted, tell me what src/api/price.js exports.") is None)
check("'until the tests pass' in another sentence is no end condition", engine.until_hint(
    "From now on money is integer cents. Keep going until the tests pass.") is None
    and engine.until_hint("Wait until the build finishes, then tell me the result.") is None)
check("a version keeps its dot", engine.until_hint("Freeze the public API in src/api until v2.3 ships.") == ("until v2.3 ships", True))
check("once with an event counts", engine.until_hint("Use yarn. Once the pnpm migration lands we switch.")[1] is True)
check("until in the rule's own sentence counts, without an event", engine.until_hint(
    "Leave the pricing page alone until Maya is back.") == ("until Maya is back", False)
    and engine.until_hint("No deploys until Friday.") == ("until Friday", False))
check("the first clause that counts is taken", engine.until_hint(
    "Once that is noted, tell me. Leave the page alone until the redesign is merged.")[0] == "until the redesign is merged")
check("says_no_end", engine._says_no_end({"until": "none"}) and engine._says_no_end({"until": "None."})
      and not engine._says_no_end({}) and not engine._says_no_end({"until": "the redesign is merged"}))
check("an empty until line is a key left out", not engine._says_no_end({"until": ""}) and not engine._says_no_end({"until": "  "}))
check("a plain order with until is a temporary rule", engine.until_hint(
    "Use yarn until the pnpm migration is finished.") == ("until the pnpm migration is finished", True)
    and engine.until_hint("Pin node to 18 until the upgrade is done.") == ("until the upgrade is done", True)
    and engine.until_hint("Hold off on deploys until QA signs off.") == ("until QA signs off", False))
check("the clause ends at a colon", engine.until_hint(
    "Freeze the public API in src/api until v2.3 ships: no changes to exported function names there.") == ("until v2.3 ships", True)
    and engine.until_hint("Leave the page alone until: the redesign is merged.")[0] == "until: the redesign is merged")

SAYS = []
for path in glob.glob(os.path.join(PLUGIN, "tests", "scenarios", "*.txt")):
    with open(path, encoding="utf-8") as fh:
        SAYS += [ln.split(":", 1)[1].strip() for ln in fh if ln.startswith(("say:", "more:"))]
check("the scenarios were read", len(SAYS) >= 50)
check("the folder hint fires on no scenario message", not [s for s in SAYS if engine.names_area(s)])
for said in ("For the backend API code, errors are always returned as JSON.", "In the web frontend we never use inline styles.",
             "This one is for the API code only: no default exports."):
    check("a part of the project in words: " + said[:30], engine.names_area(said))
for said in ("For the API code under src/api we validate inputs with zod.", "What is in the README?",
             "Keep functions small, Dana asked for it."):
    check("no folder hint: " + said[:30], not engine.names_area(said))
check("who asked is seen", engine.names_who("Every exported function gets a JSDoc comment. Dana asked for it.")
      and engine.names_who("Priya and I agreed we stop using default exports. What is in README?"))
check("not in questions, not for you or it", not engine.names_who("Who decided that? Dana said so?")
      and not engine.names_who("You said the tests pass.") and not engine.names_who("It said command not found.")
      and not engine.names_who("what did dana decide"))
for said in ("Just wanted to say the build is green. Thanks!", "As requested, I bumped the version. Please review.",
             "Having said that, please rename the file.", "Never said that. Show me the diff.",
             "Nobody asked for this. Remove the banner.", "Also wanted: a shorter title."):
    check("a capitalised word is not a name: " + said[:30], not engine.names_who(said))
check("the regexes hold no control character", not [r for r in (engine.NAMED, engine.AREA, engine.ONE_OFF, engine.ONCE,
      engine.EXCEPTION, engine.UNTIL_CLAUSE, engine.UNTIL_EVENT) if "\x08" in r.pattern or "\t" in r.pattern])

# ---------------------------------------------------------------- until: the person saying it happened


def said(cond, prompt, kind="said", arg=""):
    return until.asserted(prompt, {"until": {"type": kind, "text": cond, "arg": arg}})


check("a pull request number is a key", said("until PR #42 is merged", "PR #42 is merged. Now change it.") == "strong")
check("421 is not 42", said("until PR #42 is merged", "PR #421 is merged. Now change it.") is None)
check("a bare 42 is not pull request 42", not [s for s in (
    "Bump the timeout in src/api/price.js to 42 seconds, the old value is gone.", "I finished 42 of the tests.",
    "v1.42 is released.", "PR #142 is merged.") if said("until PR #42 is merged", s) is not None])
check("the number with or without the hash", said("until PR #42 is merged", "PR 42 is merged.") == "strong"
      and said("until PR #42 is merged", "#42 landed this morning.") == "strong"
      and said("until PR #42 is merged", "Pull request 42 is merged.") == "strong")
check("without a distinctive word every word counts", said("until the PR is merged", "The PR is merged.") == "strong"
      and said("until the PR is merged", "The docs are merged.") is None
      and said("until the feature branch lands", "The feature branch landed.") == "strong")
check("one common word says nothing", said("until it is done", "I am done with the header.") is None)
check("conditions with keywords match as before", said("until the redesign is merged", "The redesign is merged.") == "strong"
      and said("until the redesign is merged", "Is the redesign merged yet?") == "weak"
      and said("until the redesign is merged", "The footer is merged.") is None
      and said("until the redesign is merged", "The redesign passed review and is merged.") == "strong")
for hedged in ("Maya says the redesign is almost done.", "The redesign review is done, the merge is planned for Friday.",
               "Half of the redesign is done.", "The redesign is nearly finished."):
    check("hedged is weak: " + hedged[:30], said("until the redesign is merged", hedged) == "weak")
check("'as soon as' after the fact is no hedge", said("until the redesign is merged",
      "The redesign is merged, so update the headline as soon as you can.") == "strong")
check("more completion words", said("until the freeze is lifted", "The freeze is lifted.") == "strong"
      and said("until legal approves the copy", "Legal approved the new copy.") == "strong"
      and said("until the launch", "We launched yesterday.") == "strong"
      and said("until the sprint is over", "The sprint ended on Friday.") == "weak"
      and said("until QA signs off", "QA signed off this morning.") == "weak")
check("another completion word only hints", said("until the redesign is merged", "Maya approved the redesign mockups.") == "weak")
check("the completion word is a whole word of the condition, not a part of one",
      said("until the redesign is merged", "QA signed off on the redesign mockups.") == "weak"
      and said("until the frontend is merged", "The frontend review ended.") == "weak"
      and said("until the pending endpoint work is merged", "The endpoint review ended.") == "weak"
      and said("until the sprint review ends", "The sprint review ended on Friday.") == "strong"
      and said("until design signs off", "Design signed off today.") == "strong")
check("'as planned' says that it happened", said("until the redesign is merged", "The redesign is merged, as planned.") == "strong"
      and said("until the redesign is merged", "The redesign is merged, as scheduled.") == "strong"
      and said("until the redesign is merged", "The redesign merge is planned, the review is done.") == "weak")
check("a version condition is read as before", until._resolve("x", "until the 2.3 freeze is lifted") is None)

# ---------------------------------------------------------------- sanitize (fake secrets built here)

KEY = "sk-" + "ant-" + "A1b2C3d4E5f6G7h8I9j0K1l2"
GH = "gh" + "p_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6"
URL = "postgres" + "://" + "app:" + "s3cretPw9" + "@db.internal:5432/shop"
BEAR = "Bear" + "er " + "abcdefghijklmnopqrstuvwxyz012345"
for name, raw in (("anthropic key", KEY), ("github token", GH), ("bearer", BEAR)):
    out, hits = sanitize.clean("use " + raw + " for deploys")
    check("clean " + name, raw not in out and hits >= 1)
out, _ = sanitize.clean("connect with " + URL, command=True)
check("url password", "s3cretPw9" not in out)
out, _ = sanitize.clean("the deploy token is blue-harvest-42 on staging")
check("token is value", "blue-harvest-42" not in out)
out, _ = sanitize.clean("the token is stored in DEPLOY_TOKEN")
check("token is stored kept", "stored in DEPLOY_TOKEN" in out)
out, _ = sanitize.clean("password: $DB_PASSWORD comes from the vault")
check("variable reference kept", "$DB_PASSWORD" in out)
out, _ = sanitize.clean("Run tests with `pnpm test`, because npm rewrote the lockfile")
check("plain text untouched", out == "Run tests with `pnpm test`, because npm rewrote the lockfile")
out, _ = sanitize.clean("PGPASSWORD=hunter2hunter psql -h db", command=True)
check("inline assignment", "hunter2hunter" not in out)
# harmless text that the organisers' own pattern reads as a key or token
# (split in two here, because the same pattern is run over this repo by ./check)
for harmless in ("see as" + "k-before-running-migrations for details", "tas" + "k-runner-uses-pnpm-not-npm-here",
                 "send the " + "Bear" + "er token-from-the-environment-store"):
    check("sweep " + harmless[:12], not sanitize.STARTER_RE.search(sanitize.sweep(harmless)))
check("sweep keeps sense", "task" in sanitize.sweep("tas" + "k-runner-uses-pnpm-not-npm-here"))
check("sweep real key", KEY not in sanitize.sweep("x " + KEY + " y"))
check("lost too much", sanitize.lost_too_much("token abc", "[removed]") and not sanitize.lost_too_much(
    "Use the staging cluster for previews", "Use the staging cluster for previews"))

# ---------------------------------------------------------------- enforce: the matcher read from a rule
# ---------------------------------------------------------------- sanitize: what must stay readable

import json       # noqa: E402
import shutil     # noqa: E402
import tempfile   # noqa: E402

from nsit import enforce, store   # noqa: E402

ROOT = tempfile.mkdtemp(prefix="units-enforce-")      # not the plugin's own scratch prefix; removed at the end
WORD = "walnut" + "-ferry-" + "88"
with open(os.path.join(ROOT, ".env"), "w") as fh:
    fh.write("DEPLOY_PASSWORD=%s\n" % WORD)


def derived(text):
    return enforce._from_text(ROOT, text)


check("command ends the sentence", derived("Use pnpm, never npm.") == (["npm"], [], "pnpm"))
check("never run X.", derived("Never run npm install.")[0] == ["npm install"])
check("don't use X.", derived("Don't use yarn.")[0] == ["yarn"])
check("use A instead of B.", derived("Always use pnpm instead of npm.") == (["npm"], [], "pnpm"))
check("the next sentence is not part of the command", derived("Never use npm. Use pnpm.")[0] == ["npm"])
check("one package script", derived("Never run npm run deploy by hand")[0] == ["npm run deploy"])
check("one compose subcommand", derived("Don't run docker compose down -v")[0] == ["docker compose down"])
check("a plain word after run is not a script", derived("Never run npm run in CI")[0] == ["npm run"])
check("quoted forbidden command is not the alternative", derived("Never run `rm -rf` on the data folder.") == (["rm -rf"], [], ""))
check("the whole quoted command", derived("Do not run `git push --force`.") == (["git push --force"], [], ""))
check("a quoted alternative is kept", derived("Never run `npm run seed` here; use `sh scripts/seed-db.sh`")
      == (["npm run seed"], [], "sh scripts/seed-db.sh"))
check("quoted code is not a command", derived("Don't use `anyOf oneOf allOf` in the schemas")[0] == [])
check("a second forbidden command is not the alternative",
      derived("Do not run `npm install` or `npm ci`; use `pnpm install --frozen-lockfile`.")
      == (["npm install"], [], "pnpm install --frozen-lockfile"))
check("nor one of a longer list", derived("Never run `npm install`, `npm ci` or `yarn install` here.")[2] == "")
check("a quoted variant of the forbidden command is the alternative, so nothing is blocked",
      derived("Never run `npm install`; use `npm install --frozen-lockfile`.")[2] == "npm install --frozen-lockfile")
check("a command keeps four words", enforce._command("git push origin main") == "git push origin main"
      and enforce._command("git push origin main now") == "git push origin main")
check("a plain fourth word is not part of the command", enforce._command("npm run seed manually") == "npm run seed")
for entry, kept in (("git push origin <branch>", "git push origin"), ("npm install -g <package>", "npm install -g"),
                    ("npm install -g typescript", "npm install -g"), ("rm -rf node_modules && npm install", "rm -rf node_modules"),
                    ("docker compose down --volumes=true", "docker compose down"), ("git push --force anywhere", "git push --force"),
                    ("docker compose down -v", "docker compose down -v")):
    check("fourth word of `%s`" % entry, enforce._command(entry) == kept)

en = {"run": [], "instead": "", "paths": [".eslintrc.json", ".github/workflows/**", ".", "..", "./x", "../x",
                                          ".claude/settings.json", ".git/config", ".git"]}
enforce._validate(ROOT, en)
check("dotfile paths accepted, special folders refused", en["paths"] == [".eslintrc.json", ".github/workflows/**"])

for words in ("without updating the docs", "unless Dana agrees", "except for bug fixes", "and do not forget the changelog",
              "to make them pass", "other changes are fine", "only after review", "as long as the tests pass",
              "in the same commit"):
    check("conditional: " + words, bool(enforce._CONDITIONAL.search("Do not change src/api " + words)))
check("until is not a condition", not enforce._CONDITIONAL.search("Do not touch src/api until v2.3 ships"))
check("conditional words are whole words", not enforce._CONDITIONAL.search("Do not edit the exceptions table or the forgetful cache"))

check("no_secret leaves ordinary entries", all(enforce._no_secret(ROOT, {}, None, v) == v
                                              for v in ("npm", "npx", "generated/", "git push origin main")))
check("no_secret cuts before the value", enforce._no_secret(ROOT, {}, None, "deploy.sh %s --env staging" % WORD) == "deploy.sh")
check("no_secret keeps the flag, not its value", enforce._no_secret(ROOT, {}, None, "curl -u admin:" + WORD) == "curl -u")
check("no_secret is gentle on a false alarm", enforce._no_secret(ROOT, {}, None, "git push -u origin") == "git push -u"
      and enforce._no_secret(ROOT, {}, None, "git push -u origin main") == "git push -u")
check("no_secret keeps nothing of a bare value", enforce._no_secret(ROOT, {}, None, WORD) == "")
check("no_secret never keeps a word the filter rewrote", enforce._no_secret(ROOT, {}, None, "npx tas" + "k-runner-uses-pnpm-not-npm-here") == "npx")
lesson = store.new_item(store.empty(), text="Deploy with `make deploy`", why="the old way is gone", kind="lesson")
enforce.configure(ROOT, {}, None, lesson, {"instead": "make deploy"}, ctx={"fails": ["npx " + WORD]})
check("a failed command is kept by name only", lesson["enforce"]["run"] == ["npx"] and WORD not in json.dumps(lesson))


def scoped(text, command, kind="rule"):
    item = store.new_item(store.empty(), text=text, why="x", kind=kind)
    item["scope"]["commands"] = [command]
    return enforce._moment_commands(ROOT, item, text)


check("a thing to do first is said at the command", scoped("Run the linter before any commit", "git commit") == ["git commit"])
check("also when it ends in a prohibition", scoped("Run npm test before every git commit, and do not commit if it fails.",
                                                   "git commit") == ["git commit"])
check("a prohibition is not a notice", scoped("Never push with --no-verify", "git push") == []
      and scoped("Never deploy without running the tests first", "make deploy") == [])
check("a lesson is not a notice", scoped("Run the tests before a commit", "git commit", kind="lesson") == [])

shutil.rmtree(ROOT, ignore_errors=True)
# ---------------------------------------------------------------- writer, render (found by the audit)

from nsit import render, writer   # noqa: E402

check("who keeps a name", writer._who("Priya") == "Priya" and writer._who("the Monday sync") == "the Monday sync")
check("who is never a value", writer._who(GH) == "the person" and writer._who("Sara " + KEY) == "the person")
check("who drops an address", writer._who("the user") == "the person" and "@" not in writer._who("Dana dana@example.invalid"))

FILES = ["README.md", "src/api/price.js", "src/web/title.js", "scripts/seed-db.sh", ".github/web/x.yml"]
check("folder named by a word", writer._folder_named(["web", "frontend"], FILES) == "src/web/**")
check("folder named whatever the case", writer._folder_named(["the", "API"], FILES) == "src/api/**")
check("folder named with its parent", writer._folder_named(["src", "api"], FILES) == "src/api/**")
check("no folder named", writer._folder_named(["the", "billing", "service"], FILES) is None
      and writer._folder_named(["web"], None) is None)
check("two folders named is no answer", writer._folder_named(["api", "web"], FILES) is None
      and writer._folder_named(["web"], FILES + ["web/index.html"]) is None)

SOLUTION = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # a folder that holds nsit/ and tests/
check("elsewhere: two folders", writer._elsewhere(SOLUTION, ["nsit/**"], ["tests/**"]))
check("elsewhere: not inside each other", not writer._elsewhere(SOLUTION, ["nsit/store.py"], ["nsit/**"])
      and not writer._elsewhere(SOLUTION, ["nsit/**"], ["nsit/**"]))
check("elsewhere: needs both scopes", not writer._elsewhere(SOLUTION, [], ["tests/**"])
      and not writer._elsewhere(SOLUTION, ["nsit/**"], []) and not writer._elsewhere(SOLUTION, ["**/*.py"], ["tests/**"]))
check("elsewhere: an old place that is gone is not another place", not writer._elsewhere(SOLUTION, ["nsit/**"], ["gone/**"]))

check("folder of a nested file", instr.folder_of("src/api/CLAUDE.md") == "src/api" and instr.folder_of("pkg/AGENTS.md") == "pkg")
check("no folder for the project-wide files", instr.folder_of("CLAUDE.md") == "" and instr.folder_of(".claude/CLAUDE.md") == ""
      and instr.folder_of(".claude/rules/api.md") == "" and instr.folder_of("docs/guide.md") == "")
check("a folder's line counts for a rule in that folder only",
      writer._speaks_here({"file": "src/api/CLAUDE.md"}, ["src/api/**"])
      and not writer._speaks_here({"file": "src/api/CLAUDE.md"}, ["src/web/**"])
      and not writer._speaks_here({"file": "src/api/CLAUDE.md"}, []) and writer._speaks_here({"file": "CLAUDE.md"}, []))

ROWS = render._archive({"items": [{"id": "m1", "text": "Store money as decimal strings", "status": "active", "history": [
    {"date": "2026-01-02", "was": "Store money as integer cents", "note": "replaced by a newer statement",
     "why": "the rounding bug", "source": "Tomas via chat, 2026-01-01"},
    {"date": "2026-01-03", "was": "Run `a.sh`", "note": "`a.sh` moved to `b.sh`"}]}]})
check("archive row keeps why and source", "[m1] Store money as integer cents | why it existed: the rounding bug | "
      "source: Tomas via chat, 2026-01-01\n" in ROWS)
check("archive row without them is unchanged", "(`a.sh` moved to `b.sh`), no longer applies: [m1] Run `a.sh`\n" in ROWS)
import time       # noqa: E402

from nsit import store, util   # noqa: E402


def env_project(text, name=".env"):
    """A throwaway project folder holding one env-style file."""
    root = tempfile.mkdtemp(prefix="nsit units ")
    with open(os.path.join(root, name), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    sanitize._CACHE.pop(root, None)
    return root


# a branch with a ticket number, a dated branch, a numbered migration, a link to an issue
for named in ("feature/PROJ-1234-redesign-pricing", "feature/payments-2025-q1", "migrations/001_init.sql",
              "db/migrations/001_add_nickname.sql", "https://github.com/acme/widgets/issues/1234",
              "PROJ-1234-redesign-pricing", "origin/release/2024-12", "db/migrate/20240115093000_add_users_table.rb"):
    text = "Leave the pricing page alone until %s is merged" % named
    check("a name with numbers is kept: " + named, sanitize.clean(text) == (text, 0))
    check("and is not recorded as seen: " + named, not sanitize.seen_candidates(text))
for rnd in ("aB3dE5fG7hI9" + "jK1lM3nO5pQ7", "Zx9-Qw3_Lm7." + "Tr5+Bn1/Vc8=Kp2", "0123456789abcdef" * 2,
            "feature/" + "aB3dE5fG7hI9jK1lM3nO5pQ7", "proxify_canary_" + "0883873716", "ab1-cd2-ef3-gh4-" + "secret"):
    check("a random token is still removed: " + rnd[:8], rnd not in sanitize.clean("use " + rnd + " for deploys")[0])
# words and numbers with no folder, file ending or ticket key are how a made-up password looks: never a name
for made_up in ("canary" + "-value-" + "7731-4402-9918", "canary_secret_value_" + "20261208", "nsit-canary-alpha-" + "7731-bravo",
                "correct-horse-battery-" + "staple-2024", "token-live-" + "2025-11-30-prodkey", "abcde-12345-" + "fghij-67890",
                "a1-b2-c3-d4-e5-" + "f6-g7-hello", "staging-db-" + "password-2026"):
    text = "enter %s when the script asks" % made_up
    check("words and numbers without a mark are still removed: " + made_up[:14], made_up not in sanitize.clean(text)[0])
    check("and still recorded as seen: " + made_up[:14], made_up in sanitize.seen_candidates(text))

# placeholder values of an env file are ordinary words; real values in the same file are not
PG = "postgres" + "://"
for fname in (".env", ".env.example"):
    for envtext, rule in ((PG + "postgres:" + "postgres" + "@localhost:5432/shop", "Use postgres 15, not postgresql 14"),
                          (PG + "user:" + "pass" + "@localhost:5432/shop", "Make sure the tests pass for every user before pushing"),
                          (PG + "user:" + "password" + "@localhost/shop", "Never log the password field")):
        root = env_project("DATABASE_URL=%s\nDB_PASSWORD=secret\n" % envtext, fname)
        check("placeholder in %s stays in a rule: %s" % (fname, rule[:24]), sanitize.clean(rule, root) == (rule, 0))
        check("the word secret stays usable (%s)" % fname, sanitize.clean("Never commit a secret", root)[1] == 0)
        shutil.rmtree(root, ignore_errors=True)
WORD = "walnut" + "-ferry-" + "88"
root = env_project("APP_NAME=checkout\nDEPLOY_PASSWORD=%s\nDATABASE_URL=%sapp:%s@db.internal/shop\nPIN_SECRET=x7q2\n"
                   % (WORD, PG, "s3cretPw9"))
check("a real env value is still removed", WORD not in sanitize.clean("deploy with " + WORD + " on staging", root)[0])
check("a real URL password is still removed", "s3cretPw9" not in sanitize.clean("the db user logs in with s3cretPw9", root)[0])
check("a short value under a secret name is still removed", "x7q2" not in sanitize.clean("the pin x7q2 opens it", root)[0])
check("real env values are still swept from a kept file", WORD not in sanitize.sweep("- deploy with %s\n- pin x7q2\n" % WORD, root)
      and "x7q2" not in sanitize.sweep("- pin x7q2\n", root))
check("a value of 8+ characters under any name is still removed (APP_NAME=checkout)",
      sanitize.clean("Keep src/checkout/ small", root)[0] == "Keep src/[removed]/ small")
shutil.rmtree(root, ignore_errors=True)

# NAME_PASSWORD=value, export API_TOKEN=value, ?access_token=value
for text, value in (("set ADMIN_PASSWORD=letmein42 first", "letmein42"), ("export API_TOKEN=letmein42", "letmein42"),
                    ("DEPLOY_TOKEN=Zeta9Kilo7Mike", "Zeta9Kilo7Mike"), ("our STAGING_PASSWORD is plum-otter-17", "plum-otter-17"),
                    ("call the endpoint with ?access_token=letmein42zz appended", "letmein42zz")):
    check("keyword after an underscore: " + text[:22], value not in sanitize.clean(text)[0])
    check("and recorded as seen: " + text[:22], value in sanitize.seen_candidates(text))
out, _ = sanitize.clean("the db password: p&ssw0rdX9")
check("a value with & is removed whole", "ssw0rdX9" not in out and "p&" not in out)
check("an unseen password after the keyword is removed", "swordfish" not in sanitize.clean("password: swordfish")[0])
for text in ("max_tokens: 4096", "PASSWORD_MIN_LENGTH=12", "TOKEN_TTL=3600s", "API_KEY_HEADER=X-Api-Key",
             "the password is stored in the vault", "password_hash: bcrypt"):
    check("not a secret: " + text, sanitize.clean(text) == (text, 0))
# source code hands a name on under a longer name: nothing to record, nothing to cut
for text in ("return Credentials(token=token, refresh_token=refresh_token, client_secret=client_secret)",
             "this.access_token = access_token;", "self.db_password = db_password", "connect(db_password=self.db_password)"):
    check("a name handed on is not recorded as seen: " + text[:24], not sanitize.seen_candidates(text))
    check("and is kept in a rule: " + text[:24], sanitize.clean(text) == (text, 0))
# the same shape after a bare keyword is a value, as it always was
for text, value in (("the db password: my_secret", "my_secret"), ("password=prod.token for the admin", "prod.token"),
                    ("the admin password is super_secret", "super_secret")):
    check("a value shaped like a name is still removed: " + value, value not in sanitize.clean(text)[0])
    check("and still recorded as seen: " + value, value in sanitize.seen_candidates(text))
# a placeholder URL in a prompt or in tool output: its user and password are ordinary words
seen = sanitize.seen_candidates("the db is at " + PG + "postgres:" + "postgres" + "@localhost:5432/shop, the cache at redis" +
                                "://user:" + "pass" + "@cache:6379 and the queue at amqp" + "://guest:" + "guest" + "@mq:5672")
check("a placeholder URL password is not recorded as seen", not (set(("postgres", "pass", "guest")) & seen))
check("a real URL password is still recorded as seen", "s3cretPw9" in sanitize.seen_candidates("the db is at " + URL))

# the state file's own words are never secret values, whatever an env file says
root = env_project("TOKEN_FORMAT=text\nKEY_STATUS=active\nLICENSE_STATUS=active\nAUTH_MODE=block\nTOKEN_KIND=text\n"
                   "SESSION_SECRET_SCOPE=items\nPRIVATE_SCOPE=enforce\nCOOKIE_NAME=session\n")
check("state words are never secret values",
      not (set("text active block items enforce session".split()) & sanitize.secret_values(root)))
text = "Keep the session text active and block items that do not enforce it"
check("state words stay in a rule", sanitize.clean(text, root) == (text, 0) and sanitize.sweep(text, root) == text)
shutil.rmtree(root, ignore_errors=True)

# one very long unbroken word (a minified file, a data blob) must not stall the hook
LONG = "look at " + "abcdefghij" * 6000 + " here"
t0 = time.time()
sanitize.seen_candidates(LONG)
sanitize.clean(LONG)
sanitize.sweep(LONG)
check("a 60,000 character word is handled quickly", time.time() - t0 < 1.0)

# reading auth code must not make "token", "password" or "string" unusable for the rest of the session
root, sdir, sess = env_project("PORT=3000\n"), tempfile.mkdtemp(prefix="nsit units "), {"session_id": "units"}
sanitize.remember_seen(sdir, root, sess, "class A {\n  constructor(token, password) {\n    this.token = token;\n"
                       "    this.password = password;\n  }\n}\ninterface U { password: string; token: string }\n"
                       "POSTGRES_PASSWORD: shopdev\n")
for text in ("Never log the session token or the password", "a token in the logs is a secret leak", "Use string ids"):
    check("usable after auth code was read: " + text[:20], sanitize.clean(text, root, sdir, sess) == (text, 0))
check("a value seen in tool output is still removed", "shopdev" not in sanitize.clean("the db is shopdev", root, sdir, sess)[0])
# the same for longer names, and for the placeholder URL of a compose file
sanitize.remember_seen(sdir, root, sess, "def make(token, refresh_token, client_secret):\n    return Credentials(token=token, "
                       "refresh_token=refresh_token, client_secret=client_secret)\nthis.access_token = access_token;\n"
                       "DATABASE_URL: " + PG + "postgres:" + "postgres" + "@db:5432/shop\nREDIS_URL: redis" + "://user:" + "pass"
                       + "@cache:6379\nADMIN_PASSWORD=letmein42\n")
for text in ("Never write refresh_token or client_secret to the logs", "Never write access_token to the logs",
             "Use postgres 15; the tests must pass for every user"):
    check("usable after code and a compose file were read: " + text[:28], sanitize.clean(text, root, sdir, sess) == (text, 0))
check("a value after a longer name is still removed once seen",
      "letmein42" not in sanitize.clean("log in with letmein42", root, sdir, sess)[0])
shutil.rmtree(root, ignore_errors=True)
shutil.rmtree(sdir, ignore_errors=True)

# every shape that was caught before is still caught, in a field and in a kept file
SHAPES = (("aws key id", "AKIA" + "IOSFODNN7EXAMPLE"), ("slack token", "xox" + "b-123456789012-abcdefghijkl"),
          ("jwt", "eyJ" + "hbGciOiJIUzI1NiJ9" + ".eyJzdWIiOiIxMjM0NTY3ODkwIn0." + "dozjgNryP4J3jVmNHl0w5N"),
          ("private key block", "-----BEGIN " + "RSA PRIVATE KEY-----"), ("stripe key", "sk_" + "live_" + "a1B2c3D4e5F6g7H8i9J0"),
          ("anthropic key", KEY), ("github token", GH), ("bearer", BEAR))
for name, raw in SHAPES:
    check("still removed from a field: " + name, raw not in sanitize.clean("use " + raw + " for deploys")[0])
    check("still removed from a kept file: " + name, raw not in sanitize.sweep("- use " + raw + " for deploys\n"))
check("url credentials still removed from a field", "s3cretPw9" not in sanitize.clean("the db is at " + URL)[0])
check("url credentials still removed from a kept file", "s3cretPw9" not in sanitize.sweep("- the db is at " + URL + "\n"))
check("the organisers' pattern still finds nothing after a sweep",
      not sanitize.STARTER_RE.search(sanitize.sweep(" ".join(raw for _n, raw in SHAPES) + " " + URL)))

# ---------------------------------------------------------------- store: the last sweep of state.json

root = env_project("DEPLOY_PASSWORD=%s\nLICENSE_DATE=%s\nTOKEN_LAST=last\nAUTH_NOTE=note\nKEY_FILE=file\n"
                   "AUTH_ORIGIN=CLAUDE.md\nSESSION_TOKEN=sess0001\n" % (WORD, util.today()))
st = store.empty()
it = store.new_item(st, text="Deploy with the wrapper", why="the old script is gone", who="Sara", session="sess0001",
                    origin="CLAUDE.md", enforce={"level": "block", "mode": "forbid", "run": ["deploy.sh " + WORD, "npm"],
                                                 "paths": ["generated/**"], "instead": "make deploy " + KEY,
                                                 "breaches": 2, "last": util.today()})
it["history"].append({"date": util.today(), "was": "Deploy with " + WORD, "note": "replaced by a newer statement"})
st["removed_lines"] = [{"date": util.today(), "was": "x " + WORD, "file": "CLAUDE.md", "note": "replaced by [m1]"}]
store.save(root, st)
raw = util.read_text(store.state_path(root)) or ""
check("state sweep: an env value in a matcher entry, a note or an old wording is removed", WORD not in raw and KEY not in raw)
check("state sweep: the entry next to it is kept", '"npm"' in raw and '"generated/**"' in raw)
back = json.loads(raw or "{}")
got = (back.get("items") or [{}])[0]
check("state sweep: keys are never rewritten", "[removed]" not in "".join(sorted(got)) + "".join(sorted(got.get("enforce") or {}))
      + "".join(sorted(back)) + "".join(sorted((back.get("removed_lines") or [{}])[0])))
check("state sweep: machine values are never rewritten",
      got.get("date") == util.today() and got.get("session") == "sess0001" and got.get("origin") == "CLAUDE.md"
      and got.get("status") == "active" and (got.get("enforce") or {}).get("level") == "block"
      and (got.get("enforce") or {}).get("last") == util.today()
      and (back.get("removed_lines") or [{}])[0].get("file") == "CLAUDE.md")
check("state sweep: the state in memory is left as it was", st["items"][0]["enforce"]["run"][0] == "deploy.sh " + WORD)
check("state sweep: the file loads again with the block intact",
      [(i["id"], i["enforce"]["level"], i["enforce"]["run"][1]) for i in store.load(root)["items"]] == [("m1", "block", "npm")])
shutil.rmtree(root, ignore_errors=True)
root = env_project("PORT=3000\n")
st = store.empty()
store.new_item(st, text="Use pnpm, never npm: \"quoted\", back\\slash, caf" + chr(233), why="npm rewrote the lockfile", who="Sara")
store.save(root, st)
with open(store.state_path(root), "rb") as fh:
    check("state sweep: nothing secret, so the bytes are the plain state",
          fh.read() == (json.dumps(st, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8"))
shutil.rmtree(root, ignore_errors=True)

# ---------------------------------------------------------------- util: old scratch is deleted, nothing else

real_tmp, tempfile.tempdir = tempfile.tempdir, tempfile.mkdtemp(prefix="nsit units ")
try:
    mine, other = os.path.join(tempfile.tempdir, "nsit-0123456789ab"), os.path.join(tempfile.tempdir, "nsit-run-k01ml9ny")
    for d in (mine, other):
        os.makedirs(d)
        with open(os.path.join(d, "s.json"), "w") as fh:
            fh.write("{}")
        os.utime(d, (time.time() - 3 * 86400, time.time() - 3 * 86400))
    util.sweep_old_scratch()
    check("old session scratch is deleted", not os.path.exists(mine))
    check("another folder that only starts with nsit- is left alone", os.path.isfile(os.path.join(other, "s.json")))
finally:
    shutil.rmtree(tempfile.tempdir, ignore_errors=True)
    tempfile.tempdir = real_tmp

print("%d failed" % len(FAILS) if FAILS else "all unit checks passed")
sys.exit(1 if FAILS else 0)
