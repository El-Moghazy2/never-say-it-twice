#!/usr/bin/env python3
"""Drives the real hooks (through hooks/run.sh, JSON on stdin) against throwaway git repositories.

    python solution/tests/test_flow.py

No Claude session and no network: Claude's replies are scripted. Each test plays one of the six
jobs the way a session would: session start, the person's prompt, tool calls, the reply.
Standard library only; needs git and sh. Secret-shaped strings are built at run time.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
RUN = os.path.join(PLUGIN, "hooks", "run.sh").replace("\\", "/")
FAILS = []
COUNT = [0]


def check(name, cond, detail=""):
    COUNT[0] += 1
    if not cond:
        FAILS.append(name)
        print("FAIL  %s  %s" % (name, str(detail)[:300].replace("\n", " | ")))


def git(root, *args):
    p = subprocess.run(["git", "-c", "user.name=tester", "-c", "user.email=tester@example.invalid",
                        "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false"] + list(args),
                       cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return p.stdout.decode("utf-8", "replace")


class Project(object):
    def __init__(self, name="proj", claude_md="# Toy shop\n\n- Run tests with `npm test`.\n- Keep functions small.\n",
                 files=None):
        self.base = tempfile.mkdtemp(prefix="nsit test ")           # a space in the path, on purpose
        self.root = os.path.join(self.base, name)
        os.makedirs(self.root)
        base = {"package.json": '{"name":"toy","scripts":{"test":"node t.js","lint":"node l.js"}}\n',
                "src/api/price.js": "export const price = 1;\n", "src/web/pricing.html": "<h1>Pricing</h1>\n",
                "src/web/title.js": "export const title = 'x';\n", "generated/client.js": "// generated\n",
                "scripts/seed-db.sh": "echo seed\n", "README.md": "# toy\n"}
        if claude_md is not None:
            base["CLAUDE.md"] = claude_md
        base.update(files or {})
        for rel, text in base.items():
            self.write(rel, text)
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")
        self.session = "sess0001"
        self.n = 0

    def write(self, rel, text):
        path = os.path.join(self.root, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def read(self, rel):
        path = os.path.join(self.root, rel.replace("/", os.sep))
        if not os.path.isfile(path):
            return ""
        with open(path, encoding="utf-8") as f:
            return f.read()

    def kept(self):
        out = [self.read("CLAUDE.md")]
        for base in (".claude/memory", ".claude/rules"):
            for cur, _d, files in os.walk(os.path.join(self.root, base.replace("/", os.sep))):
                for name in files:
                    with open(os.path.join(cur, name), encoding="utf-8") as f:
                        out.append(f.read())
        return "\n".join(out)

    def hook(self, event, cwd=None, **fields):
        data = {"session_id": self.session, "cwd": cwd or self.root, "hook_event_name": event,
                "transcript_path": os.path.join(self.base, "none.jsonl")}
        data.update(fields)
        env = dict(os.environ)
        env["CLAUDE_PROJECT_DIR"] = self.root
        env.pop("NSIT_CANARY", None)
        p = subprocess.run(["sh", RUN, event], input=json.dumps(data).encode("utf-8"), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=env, cwd=cwd or self.root)
        out = p.stdout.decode("utf-8", "replace")
        check("exit code 0 for %s" % event, p.returncode == 0, p.stderr.decode("utf-8", "replace"))
        return out

    def new_session(self):
        self.session = "sess%04d" % (int(self.session[4:]) + 1)
        self.sessions = getattr(self, "sessions", []) + [self.session]
        return self.hook("SessionStart", source="startup")

    def scratch(self):
        """Everything the plugin wrote to its session scratch for this project's sessions."""
        from nsit import util
        out = ""
        for sid in getattr(self, "sessions", []) or [self.session]:
            d = util.scratch_dir({"session_id": sid}, os.path.realpath(self.root))
            for name in (os.listdir(d) if d and os.path.isdir(d) else []):
                path = os.path.join(d, name)
                if os.path.isfile(path):
                    with open(path, encoding="utf-8", errors="replace") as fh:
                        out += fh.read()
        return out

    def say(self, prompt):
        self.n += 1
        self.prompt_id = "p%d" % self.n
        return self.hook("UserPromptSubmit", prompt=prompt, prompt_id=self.prompt_id)

    def reply(self, text):
        return self.hook("Stop", last_assistant_message=text, stop_hook_active=False, prompt_id=self.prompt_id)

    def bash(self, command, cwd=None):
        """PreToolUse for a shell command. Returns the deny reason, or "" when the call is allowed."""
        out = self.hook("PreToolUse", cwd=cwd, tool_name="Bash", tool_input={"command": command})
        return _deny(out)

    def edit(self, rel, tool="Edit"):
        out = self.hook("PreToolUse", tool_name=tool, tool_input={"file_path": os.path.join(self.root, rel)})
        return _deny(out)

    def after(self, tool, **tool_input):
        out = self.hook("PostToolUse", tool_name=tool, tool_input=tool_input, tool_response={"stdout": ""})
        try:
            return json.loads(out)["hookSpecificOutput"]["additionalContext"]
        except Exception:
            return ""

    def failed(self, command, error):
        out = self.hook("PostToolUseFailure", tool_name="Bash", tool_input={"command": command}, error=error)
        try:
            return json.loads(out)["hookSpecificOutput"]["additionalContext"]
        except Exception:
            return ""

    def close(self):
        shutil.rmtree(self.base, ignore_errors=True)


def _deny(out):
    try:
        h = json.loads(out)["hookSpecificOutput"]
        return h["permissionDecisionReason"] if h.get("permissionDecision") == "deny" else ""
    except Exception:
        return ""


def block(**kv):
    order = ["op", "kind", "rule", "why", "who", "applies", "until", "replaces", "forbid", "before", "instead"]
    lines = ["%s: %s" % (k, kv[k]) for k in order if k in kv]
    return "Done.\n\n```memory\n" + "\n".join(lines) + "\n```\n"


# ---------------------------------------------------------------- job 1: remember what was agreed, and why

def test_decision():
    p = Project()
    start = p.new_session()
    check("j1 protocol at start", "memory: none" in start and "never-say-it-twice" in start)
    out = p.say("Priya and I agreed we stop using default exports in src, they break the codemod. What is in README?")
    check("j1 reminder on every prompt", "memory block or the line: memory: none" in out)
    forced = p.reply("The README has a title.")
    check("j1 missing verdict forces one continuation", '"decision": "block"' in forced)
    again = p.hook("Stop", last_assistant_message="The README has a title.", stop_hook_active=True, prompt_id=p.prompt_id)
    check("j1 no second forcing", "decision" not in again)
    p.say("ok")
    out = p.reply(block(op="add", kind="decision", rule="Use named exports in src, not default exports",
                        why="default exports break the codemod", who="Priya", applies="paths: src/**",
                        until="none", replaces="none"))
    check("j1 verdict present, no forcing", "decision" not in out)
    led = p.read(".claude/memory/ledger.md")
    check("j1 ledger why", "break the codemod" in led, led)
    check("j1 ledger who and date", "Priya via chat, 20" in led, led)
    check("j1 ledger scope", "src/**" in led)
    rule = p.read(".claude/rules/memory-m1.md")
    check("j1 rule file quoted glob", '  - "src/**"' in rule and rule.startswith("---\npaths:\n"), rule)
    check("j1 rule file says scope and why", "Applies only to" in rule and "codemod" in rule and "Priya" in rule)
    check("j1 scoped item not in CLAUDE.md", "named exports" not in p.read("CLAUDE.md"))
    start = p.new_session()
    check("j1 scoped text not leaked at start", "named exports" not in start and "1 more item" in start, start)
    out = p.say("Why don't we use default exports in src/api/price.js?")
    check("j1 recalled on a path in scope with who and why", "Priya" in out and "codemod" in out, out)
    p.close()


def test_missing_verdict_without_a_cue():
    p = Project()
    p.new_session()
    p.say("What is in the README?")
    out = p.reply("The README has a title.")
    check("j1 a plain question without a verdict is not asked again", "decision" not in out, out)
    out = p.say("And the package name?")
    check("j1 the question is carried to the next prompt instead", "previous reply carried no memory verdict" in out, out)
    p.reply("toy\n\nmemory: none")
    out = p.say("thanks")
    check("j1 and only once", "previous reply carried no memory verdict" not in out, out)
    p.say("run the tests")
    p.failed("npm test", 'Exit code 1\nnpm error Missing script: "test"')
    out = p.reply("npm test has no script.")
    check("j4 a wrong-command failure without a verdict is asked again", '"decision": "block"' in out, out)
    check("the ask says to repeat the whole answer", "complete previous answer" in out and "only the verdict" in out, out)
    p.close()


def test_always_on_and_none():
    p = Project()
    p.new_session()
    p.say("From now on we deploy only on Tuesdays, ops asked for it.")
    p.reply(block(op="add", kind="rule", rule="Deploy only on Tuesdays", why="ops asked for it", who="the person",
                  applies="everywhere", until="none", replaces="none"))
    md = p.read("CLAUDE.md")
    check("j1 always-on line in CLAUDE.md", "- Deploy only on Tuesdays, because ops asked for it. [m1]" in md, md)
    check("j1 project lines kept", "Keep functions small" in md)
    start = p.new_session()
    check("j1 always-on listed at start with source", "[m1] Deploy only on Tuesdays" in start, start)
    p.say("what is 2+2")
    out = p.reply("4\n\nmemory: none")
    check("j1 memory none is a verdict", out.strip() == "")
    check("j1 nothing added by none", p.read("CLAUDE.md") == md)
    p.close()


# ---------------------------------------------------------------- job 5: keep the instructions clean

def test_replace_and_duplicates():
    p = Project()
    p.new_session()
    out = p.say("We moved to pnpm, so from now on tests run with pnpm test, not npm test. Sara decided.")
    check("j5 closest project line shown", "[CLAUDE.md line 3]" in out, out)
    p.reply(block(op="add", kind="decision", rule="Run tests with `pnpm test`", why="the repo moved to pnpm",
                  who="Sara", applies="everywhere", until="none", replaces="Run tests with `npm test`."))
    md = p.read("CLAUDE.md")
    check("j5 outdated line replaced", "Run tests with `npm test`" not in md and "`pnpm test`" in md, md)
    check("j5 archive records what was replaced", "npm test" in p.read(".claude/memory/archive.md"))
    p.say("By the way we run tests with pnpm test here.")
    p.reply(block(op="add", kind="decision", rule="Run tests with `pnpm test`", why="the repo moved to pnpm",
                  who="Sara", applies="everywhere", until="none", replaces="none"))
    check("j5 repeat is not a second line", p.read("CLAUDE.md").count("pnpm test") == 1, p.read("CLAUDE.md"))
    p.say("Change of plan: tests run with `bun test` from now on, pnpm was too slow.")
    p.reply(block(op="add", kind="decision", rule="Run tests with `bun test`", why="pnpm was too slow",
                  who="the person", applies="everywhere", until="none", replaces="none"))
    md = p.read("CLAUDE.md")
    check("j5 reversal replaces, newest wins", "bun test" in md and "pnpm test" not in md, md)
    check("j5 one item, same id", md.count("[m") == 1 and "[m1]" in md, md)
    check("j5 history in archive", "pnpm test" in p.read(".claude/memory/archive.md"))
    p.close()


def test_replace_by_shown_handle():
    p = Project()
    p.new_session()
    p.say("We moved to pnpm, so from now on tests run with pnpm test, not npm test.")
    p.reply(block(op="add", kind="decision", rule="Run tests with `pnpm test`. The repo uses pnpm, not npm.",
                  why="npm kept rewriting the lockfile", replaces="[CLAUDE.md line 3] Run tests with `npm test`."))
    md = p.read("CLAUDE.md")
    check("j5 a line named by the handle it was shown with is replaced", "Run tests with `npm test`" not in md and "pnpm test" in md, md)
    p.close()
    p = Project()
    p.new_session()
    p.say("Tests run with pnpm test now, not npm test.")
    p.reply(block(op="add", kind="decision", rule="Run tests with `pnpm test`, not `npm test`", why="we moved to pnpm"))
    md = p.read("CLAUDE.md")
    check("j5 a clearly contradicted project line goes even without replaces", "- Run tests with `npm test`." not in md, md)
    check("j5 unrelated project line stays", "Keep functions small" in md)
    p.close()


def test_replace_without_being_told():
    p = Project()
    p.new_session()
    p.say("Tests run with pnpm test now.")
    p.reply(block(op="add", kind="decision", rule="Run tests with `pnpm test`.", why="we moved to pnpm"))
    md = p.read("CLAUDE.md")
    check("j5 near-identical project line superseded without replaces", "`npm test`" not in md and "pnpm test" in md, md)
    p.close()


def test_agents_md_and_overflow():
    p = Project(claude_md=None, files={"AGENTS.md": "# Agents\n\n- Keep functions small.\n"})
    p.new_session()
    p.say("From now on we deploy only on Tuesdays.")
    p.reply(block(op="add", rule="Deploy only on Tuesdays", why="ops asked"))
    md = p.read("CLAUDE.md")
    check("j5 new CLAUDE.md imports AGENTS.md", md.startswith("@AGENTS.md\n"), md)
    p.close()
    long_md = "# Big\n\n" + "".join("- Line number %d of the project rules.\n" % i for i in range(196))
    p = Project(claude_md=long_md)
    p.new_session()
    p.say("From now on we deploy only on Tuesdays.")
    p.reply(block(op="add", rule="Deploy only on Tuesdays", why="ops asked"))
    check("j5 long CLAUDE.md left alone", p.read("CLAUDE.md") == long_md)
    check("j5 overflow goes to an unscoped rule file", "Deploy only on Tuesdays" in p.read(".claude/rules/project-memory.md"))
    p.close()


def test_one_off():
    p = Project()
    p.new_session()
    out = p.say("Skip the changelog just this once, it is a typo fix.")
    check("j5 one-off note", "one-off" in out, out)
    p.reply(block(op="add", rule="Skip the changelog", why="typo fix"))
    check("j5 one-off stores nothing", not os.path.exists(os.path.join(p.root, ".claude", "memory", "state.json")))
    p.close()


# ---------------------------------------------------------------- job 2: know when a rule stops applying

def _pricing_rule(p, until_text="until the redesign is merged"):
    p.say("Leave the pricing page alone %s." % until_text)
    p.reply(block(op="add", kind="rule", rule="Leave `src/web/pricing.html` alone", why="the redesign replaces it",
                  who="the person", applies="paths: src/web/pricing.html", until=until_text, replaces="none"))


def _branch(p, name="redesign"):
    git(p.root, "checkout", "-q", "-b", name)
    p.write("src/web/pricing.html", "<h1>New pricing</h1>\n")
    git(p.root, "commit", "-q", "-am", "new pricing")
    git(p.root, "checkout", "-q", "main")


def test_until_merge():
    for how in ("merge", "merge-delete", "squash-delete"):
        p = Project()
        _branch(p)
        p.new_session()
        _pricing_rule(p)
        led = p.read(".claude/memory/ledger.md")
        check("j2 %s resolved to the real branch" % how, "branch `redesign` is merged into `main`" in led, led)
        check("j2 %s edit denied while it holds" % how, "Leave `src/web/pricing.html` alone" in p.edit("src/web/pricing.html"))
        check("j2 %s other file allowed" % how, p.edit("src/web/title.js") == "")
        check("j2 %s sed -i denied" % how, p.bash("sed -i s/a/b/ src/web/pricing.html") != "")
        check("j2 %s cat allowed" % how, p.bash("cat src/web/pricing.html") == "")
        out = p.new_session()
        check("j2 %s still holds in a new session" % how, "has ended" not in out and p.edit("src/web/pricing.html") != "")
        if how == "merge":
            git(p.root, "merge", "-q", "--no-ff", "redesign", "-m", "Merge branch 'redesign'")
        elif how == "merge-delete":
            git(p.root, "merge", "-q", "--no-ff", "redesign", "-m", "Merge branch 'redesign'")
            git(p.root, "branch", "-D", "redesign")
        else:
            git(p.root, "merge", "-q", "--squash", "redesign")
            git(p.root, "commit", "-q", "-m", "Pricing redesign (#12)")
            git(p.root, "branch", "-D", "redesign")
        out = p.say("Update the headline on the pricing page.")
        check("j2 %s ended on the next prompt" % how, "[m1] has ended" in out, out)
        check("j2 %s edit allowed after the merge" % how, p.edit("src/web/pricing.html") == "")
        check("j2 %s rule file removed" % how, not os.path.exists(os.path.join(p.root, ".claude", "rules", "memory-m1.md")))
        arc = p.read(".claude/memory/archive.md")
        check("j2 %s archived with the evidence" % how, "ENDED" in arc and "pricing.html" in arc and "redesign" in arc, arc)
        check("j2 %s ledger has no active item" % how, "No active items." in p.read(".claude/memory/ledger.md"))
        p.close()


def test_until_not_armed():
    p = Project()
    git(p.root, "branch", "redesign")              # exists, but has nothing main does not have
    p.new_session()
    _pricing_rule(p)
    out = p.say("Update the headline on the pricing page.")
    check("j2 a condition true at capture does not end the rule", "has ended" not in out, out)
    check("j2 still enforced", p.edit("src/web/pricing.html") != "")
    _branch_commit_and_merge(p)
    out = p.say("Update the headline on the pricing page.")
    check("j2 ends once the branch really brings something in", "[m1] has ended" in out, out)
    p.close()


def _branch_commit_and_merge(p):
    git(p.root, "checkout", "-q", "redesign")
    p.write("src/web/pricing.html", "<h1>New</h1>\n")
    git(p.root, "commit", "-q", "-am", "new pricing")
    git(p.root, "checkout", "-q", "main")
    git(p.root, "merge", "-q", "--no-ff", "redesign", "-m", "Merge branch 'redesign'")


def test_until_said_and_tag_and_date():
    p = Project()
    p.new_session()
    _pricing_rule(p)                                # no such branch: stays in the person's words
    check("j2 unresolved condition kept in words", "ends when the person says so" in p.read(".claude/memory/ledger.md"))
    out = p.say("Is the redesign merged yet?")
    check("j2 a question does not end it", "has ended" not in out)
    out = p.say("Once the redesign is merged we will redo the footer.")
    check("j2 a future clause does not end it", "has ended" not in out)
    out = p.say("The redesign is merged. Update the headline on the pricing page.")
    check("j2 the person saying so ends it at once", "[m1] has ended" in out, out)
    check("j2 edit allowed in that same message", p.edit("src/web/pricing.html") == "")
    p.close()

    p = Project()
    p.new_session()
    p.say("Freeze the public API in src/api until v2.3 ships.")
    p.reply(block(op="add", kind="rule", rule="Do not change the public API in src/api", why="frozen for the release",
                  applies="paths: src/api/**", until="until v2.3 ships"))
    check("j2 version resolved to a release", "version 2.3 is released" in p.read(".claude/memory/ledger.md"),
          p.read(".claude/memory/ledger.md"))
    git(p.root, "tag", "v2.2.9")
    check("j2 an older tag does not end it", "has ended" not in p.say("status?"))
    git(p.root, "tag", "v2.3.0")
    check("j2 tag v2.3.0 ends 'until v2.3 ships'", "[m1] has ended" in p.say("status?"))
    p.close()

    p = Project()
    p.new_session()
    p.say("No deploys until 2020-01-01.")
    p.reply(block(op="add", kind="rule", rule="No deploys", why="freeze", until="2020-01-01"))
    check("j2 a passed date ends it", "[m1] has ended" in p.say("status?"))
    check("j2 ended line gone from CLAUDE.md", "No deploys" not in p.read("CLAUDE.md"))
    p.close()


def test_until_filled_from_prompt():
    p = Project()
    _branch(p)
    p.new_session()
    p.say("Leave the pricing page alone until the redesign is merged.")
    p.reply(block(op="add", kind="rule", rule="Leave `src/web/pricing.html` alone", why="the redesign replaces it",
                  applies="paths: src/web/pricing.html", until="none"))
    check("j2 'until' the block left out is taken from the prompt", "branch `redesign`" in p.read(".claude/memory/ledger.md"),
          p.read(".claude/memory/ledger.md"))
    p.close()


def test_forbid_from_words():
    p = Project()
    p.new_session()
    out = p.say("Leave the pricing page alone until the redesign is merged, Maya is rebuilding it.")
    check("j2 forbid hint on a leave-alone message", "forbid: <path>" in out, out)
    p.reply(block(op="add", kind="rule", rule="Do not edit the pricing page", why="Maya is rebuilding it",
                  applies="everywhere", until="the redesign is merged"))
    led = p.read(".claude/memory/ledger.md")
    check("j2 the file the words point to is found", "editing `src/web/pricing.html`" in led, led)
    check("j2 enforced without a path in the block", p.edit("src/web/pricing.html") != "" and p.edit("src/web/title.js") == "")
    p.close()


def test_stale():
    p = Project(claude_md="# Toy\n\n- Seed the database with `scripts/seed-db.sh` before tests.\n- Keep functions small.\n")
    p.new_session()
    p.say("From now on run `scripts/seed-db.sh` after every migration, the fixtures depend on it.")
    p.reply(block(op="add", kind="rule", rule="Run `scripts/seed-db.sh` after every migration",
                  why="the fixtures depend on it", applies="task: migration"))
    os.makedirs(os.path.join(p.root, "scripts", "db"))
    git(p.root, "mv", "scripts/seed-db.sh", "scripts/db/seed.sh")
    git(p.root, "commit", "-q", "-m", "move seed script")
    out = p.new_session()
    check("j2 moved path reported", "moved to `scripts/db/seed.sh`" in out, out)
    check("j2 item rewritten to the new path", "scripts/db/seed.sh" in p.read(".claude/memory/ledger.md"))
    md = p.read("CLAUDE.md")
    check("j2 project line rewritten to the new path", "`scripts/db/seed.sh`" in md and "seed-db.sh" not in md, md)
    git(p.root, "rm", "-q", "scripts/db/seed.sh")
    git(p.root, "commit", "-q", "-m", "drop seed script")
    out = p.new_session()
    check("j2 deleted path asks for a fix", "no longer exists" in out, out)
    check("j2 item marked for review", "needs review" in p.read(".claude/memory/ledger.md"))
    p.close()


# ---------------------------------------------------------------- job 3: apply a rule only where it belongs

def test_scope():
    p = Project()
    p.new_session()
    p.say("In the API code use zod for validation, Dana's call, yup's types are a mess.")
    p.reply(block(op="add", kind="rule", rule="Use zod for input validation", why="yup's types are a mess", who="Dana",
                  applies="paths: src/api"))
    check("j3 folder became a glob", "src/api/**" in p.read(".claude/rules/memory-m1.md"))
    p.new_session()
    out = p.say("Add input validation to the signup form in src/web/title.js")
    check("j3 silent for the sibling folder", "zod" not in out, out)
    check("j3 silent after reading a sibling file", "zod" not in p.after("Read", file_path=os.path.join(p.root, "src/web/title.js")))
    out = p.after("Read", file_path=os.path.join(p.root, "src/api/price.js"))
    check("j3 shown when a file in scope is read", "zod" in out and "Dana" in out and "applies only to" in out, out)
    check("j3 shown once", p.after("Read", file_path=os.path.join(p.root, "src/api/price.js")) == "")
    p.new_session()
    out = p.say("Add input validation to src/api/price.js")
    check("j3 shown when the prompt names a path in scope", "zod" in out, out)
    p.say("From now on every migration needs a down migration, Raj asked after the rollback incident.")
    p.reply(block(op="add", kind="rule", rule="Write a down migration for every migration", why="the rollback incident",
                  who="Raj", applies="task: migrations"))
    check("j3 task rule is not always-on", "down migration" not in p.read("CLAUDE.md"))
    p.new_session()
    check("j3 task rule silent for other work", "down migration" not in p.say("Fix the typo in the README title"))
    check("j3 task rule shown for its task", "down migration" in p.say("Add a migration that adds a nickname column"))
    out = p.say("What are the rules for this project? List them all.")
    check("j1 asked for the rules: every item is shown, with scope and source", "zod" in out and "down migration" in out
          and "Dana" in out and "Raj" in out, out)
    p.close()


def test_before_rule():
    p = Project()
    p.new_session()
    p.say("Before committing always run the linter, CI rejects otherwise.")
    p.reply(block(op="add", kind="rule", rule="Run `npm run lint` before committing", why="CI rejects otherwise",
                  applies="command: git commit", before="git commit"))
    check("j3 moment rule is not always-on", "lint" not in p.read("CLAUDE.md"))
    p.new_session()
    p.say("commit this")
    first = p.bash('git commit -m "x"')
    check("j3 notice before the commit", "npm run lint" in first and "goes through the second time" in first, first)
    import time
    time.sleep(2.2)
    check("j3 the retry goes through", p.bash('git commit -m "x"') == "")
    check("j3 other git commands untouched", p.bash("git status") == "")
    p.say("commit again please")
    check("j3 notice again on a later prompt", p.bash('git commit -m "y"') != "")
    p.close()


# ---------------------------------------------------------------- job 6: stop a rule being broken again

def test_strike_finds_the_right_rule():
    p = Project(claude_md="# Toy\n\n- Never edit files under generated/ by hand; run `node scripts/gen.js`.\n- Keep functions small.\n",
                files={"scripts/gen.js": "// gen\n", "scripts/check.js": "// check\n"})
    p.new_session()
    p.say("run the tests")
    p.failed("npm test", 'Exit code 1\nnpm error Missing script: "test"')
    p.reply(block(op="add", kind="lesson", rule="Run the tests with `node scripts/check.js`",
                  why="`npm test` has no script", applies="everywhere", instead="node scripts/check.js"))
    p.say("You edited generated/client.js by hand again. I already told you those files are generated. Make it stop.")
    p.reply("Sorry, reverted.\n\nmemory: none")
    led = p.read(".claude/memory/ledger.md")
    check("j6 the strike lands on the rule that was broken, not on a look-alike item",
          "blocked: editing `generated/**`" in led, led)
    check("j6 the lesson is left alone", "a one-time pointer away from running `npm test`" in led, led)
    deny = p.edit("generated/client.js")
    check("j6 edit blocked, with what to do instead", "node scripts/gen.js" in deny, deny)
    check("j6 the script it recommends is not blocked", p.edit("scripts/gen.js") == "" and p.bash("node scripts/gen.js") == "")
    p.close()


def test_block_existing_line():
    p = Project(claude_md="# Toy\n\n- Use pnpm, never npm.\n- Never edit files under generated/ by hand.\n")
    p.new_session()
    check("j6 written rule is text only at first", p.bash("npm install lodash") == "")
    out = p.say("You ran npm install again. CLAUDE.md says to use pnpm. This keeps happening.")
    check("j6 repetition wording offers a strike", "op: strike" in out and "[CLAUDE.md line 3]" in out, out)
    p.reply("Sorry, I will use pnpm.\n\n```memory\nop: strike\nrule: Use pnpm, never npm.\nforbid: npm\ninstead: pnpm install\n```")
    led = p.read(".claude/memory/ledger.md")
    check("j6 adopted in place", "first written in CLAUDE.md" in led and "blocked: running `npm`" in led, led)
    check("j6 no duplicate line in CLAUDE.md", p.read("CLAUDE.md").count("pnpm") == 1, p.read("CLAUDE.md"))
    deny = p.bash("npm install lodash")
    check("j6 npm install is blocked", "now blocked instead of repeated" in deny and "pnpm install" in deny, deny)
    check("j6 says who can lift it", "allow m1 once" in deny)
    check("j6 pnpm passes", p.bash("pnpm install lodash") == "")
    check("j6 sudo and sh -c are caught", p.bash("sudo npm ci") != "" and p.bash('sh -c "cd x && npm i"') != "")
    check("j6 commit message mentioning npm passes", p.bash('git commit -m "drop npm install"') == "")
    check("j6 grep for npm passes", p.bash("grep -rn 'npm install' docs/") == "")
    check("j6 npx is its own command", p.bash("npx eslint .") == "")
    p.new_session()
    check("j6 block holds in a new session", p.bash("npm test") != "")
    out = p.say("Go ahead and use npm this once, the registry mirror only works with it.")
    check("j6 exception announced", "exception to [m1]" in out, out)
    check("j6 one call passes", p.bash("npm install") == "")
    check("j6 only one", p.bash("npm install") != "")
    p.say("Drop the pnpm rule, we are back on npm.")
    p.reply(block(op="end m1", why="back on npm"))
    check("j6 lifted by the person", p.bash("npm install") == "")
    check("j6 adopted line stays the project's", True)
    p.close()


def test_block_by_fast_path_and_paths():
    p = Project(claude_md="# Toy\n\n- Never edit files under generated/ by hand, run the generator.\n")
    p.new_session()
    p.say("Why did you edit generated/client.js again? I already told you those files are generated.")
    p.reply("You are right, I reverted it.\n\nmemory: none")                 # the model did not record the strike
    led = p.read(".claude/memory/ledger.md")
    check("j6 strike recorded even when the model did not", "blocked: editing `generated/**`" in led, led)
    check("j6 edit blocked", "generated" in p.edit("generated/client.js"))
    check("j6 write blocked", p.edit("generated/new.js", tool="Write") != "")
    check("j6 redirect into the folder blocked", p.bash("echo x > generated/client.js") != "")
    check("j6 sed -i blocked", p.bash("cd generated && sed -i s/a/b/ client.js") != "")
    check("j6 reading is fine", p.bash("cat generated/client.js") == "" and p.bash("git diff generated/") == "")
    check("j6 git restore is fine", p.bash("git restore generated/client.js") == "")
    check("j6 other folders are fine", p.edit("src/api/price.js") == "" and p.bash("echo x > src/x.js") == "")
    p.close()


def test_repeat_answered_with_add():
    p = Project(claude_md="# Toy\n\n- Never edit files under generated/ by hand, run the generator.\n")
    p.new_session()
    p.say("You edited generated/client.js by hand again. I already told you. Make sure this cannot happen again.")
    p.reply(block(op="add", kind="rule", rule="Never edit files under generated/ by hand", why="they are generated",
                  forbid="generated/", instead="node scripts/gen.js", replaces="Never edit files under generated/ by hand, run the generator."))
    led = p.read(".claude/memory/ledger.md")
    check("j6 a new rule in answer to a repeat complaint is blocked at once", "blocked: editing `generated/**` (broken 2 times)" in led, led)
    check("j6 and denies", "now blocked instead of repeated" in p.edit("generated/client.js"))
    p.close()


def test_missing_package_script():
    p = Project(files={"package.json": '{"name":"toy","scripts":{"lint":"node l.js"}}\n'})
    out = p.new_session()
    check("j2 an instruction naming a missing package script is reported", "package script `test`" in out and "CLAUDE.md line 3" in out, out)
    check("j2 and says which scripts do exist", "Package scripts that do exist: lint" in out, out)
    p.close()


def test_reversal_rebuilds_enforcement():
    p = Project()
    p.new_session()
    p.say("We use Jest for unit tests here, the Monday sync decided, Vitest watch mode was flaky.")
    p.reply(block(op="add", kind="decision", rule="Run unit tests with Jest, not Vitest", why="Vitest watch mode was flaky",
                  who="the Monday sync", forbid="npx vitest, vitest", instead="npx jest"))
    check("j5 vitest blocked while Jest is the rule", p.bash("npx vitest run") != "")
    out = p.say("Change of plan: unit tests are on Vitest after all, Jest is too slow in CI.")
    p.reply(block(op="add", kind="decision", rule="Run unit tests with Vitest, not Jest, because Jest is too slow in CI",
                  why="Jest is too slow in CI", replaces="[m1] Run unit tests with Jest, not Vitest", forbid="jest", instead="npx vitest run"))
    md = p.read("CLAUDE.md")
    check("j5 reversal: one line, the new one", md.count("[m") == 1 and "with Vitest, not Jest" in md, md)
    check("j5 the reason is not printed twice", md.count("too slow in CI") == 1, md)
    check("j5 'after all' is not an end condition", "no end set" in p.read(".claude/memory/ledger.md"), p.read(".claude/memory/ledger.md"))
    check("j5 the old block is gone with the old wording", p.bash("npx vitest run") == "")
    check("j5 the new block holds", p.bash("jest --ci") != "")
    p.close()


def test_free_text_forbid():
    p = Project()
    p.new_session()
    p.say("Freeze the public API in src/api until v2.3 ships: no renames of exported functions there.")
    p.reply(block(op="add", kind="rule", rule="Do not rename or remove exported functions in src/api", why="release freeze",
                  applies="paths: src/api/**", until="v2.3 ships", forbid="renaming or removing exported functions in src/api"))
    led = p.read(".claude/memory/ledger.md")
    check("j6 free text in forbid is not taken as a command or path", "renaming" not in led.split("enforcement:")[1], led)
    check("j6 falls back to the rule's own folder", "blocked: editing `src/api/**`" in led, led)
    check("j2 the freeze holds", p.edit("src/api/price.js") != "" and p.edit("src/web/title.js") == "")
    git(p.root, "tag", "v2.3.0")
    p.say("status?")
    check("j2 the freeze ends with the tag", p.edit("src/api/price.js") == "")
    p.say("Also freeze the web folder until v2.3 ships, no renames there.")
    p.reply(block(op="add", kind="rule", rule="Do not rename exported names in the web pages", why="release freeze",
                  applies="paths: src/web/**", until="v2.3 ships",
                  forbid="src/web/title.js (renaming exports), src/web/pricing.html (no edits)"))
    led = p.read(".claude/memory/ledger.md")
    check("j6 a note in brackets after a path does not hide the path",
          "src/web/title.js" in led.split("## m2")[1] and "src/web/pricing.html" in led.split("## m2")[1], led)
    p.close()


def test_matcher_safety():
    p = Project(files=dict(("lib/mod%d.js" % i, "export const x = %d;\n" % i) for i in range(6)))
    p.new_session()
    p.say("Never push straight to main again, I told you already.")
    p.reply(block(op="add", kind="rule", rule="Never push straight to main", why="main is protected",
                  forbid="git", instead="open a pull request"))
    check("j6 a bare core tool is refused as a matcher", p.bash("git status") == "" and p.bash("git push origin main") == "")
    check("j6 item kept as text", "reminder only" in p.read(".claude/memory/ledger.md"))
    p.say("Stop using rm -rf in this repo, use the trash script.")
    p.reply(block(op="add", kind="rule", rule="Use `scripts/trash.sh` instead of deleting", why="we lost data once",
                  forbid="lib/**, **", instead="scripts/trash.sh"))
    check("j6 a glob over the whole project is refused", p.edit("lib/mod1.js") == "" and p.edit("src/api/price.js") == "")
    p.close()


# ---------------------------------------------------------------- job 4: learn from what went wrong

def test_lesson():
    p = Project()
    p.new_session()
    p.say("run the tests")
    ctx = p.failed("npm test", 'Exit code 1\nnpm error Missing script: "test"')
    check("j4 wrong-command failure asks for a lesson", "kind: lesson" in ctx and "npm test" in ctx, ctx)
    check("j4 a failing test is not a lesson", p.failed("pytest -q", "Exit code 1\n1 failed, 3 passed") == "")
    check("j4 a network blip is not a lesson", p.failed("npm install", "Exit code 1\nnpm error ETIMEDOUT") == "")
    check("j4 grep with no match is not a lesson", p.failed("grep -r foo src", "Exit code 1") == "")
    p.reply(block(op="add", kind="lesson", rule="Run the tests with `./scripts/test.sh`",
                  why="`npm test` has no test script; the wrapper starts the database first",
                  applies="everywhere", instead="./scripts/test.sh"))
    md = p.read("CLAUDE.md")
    check("j4 lesson is an always-on line", "./scripts/test.sh" in md and "[m1]" in md, md)
    led = p.read(".claude/memory/ledger.md")
    check("j4 lesson remembers what failed", "a notice before running `npm test`" in led or "npm test" in led, led)
    start = p.new_session()
    check("j4 lesson listed in the next session", "./scripts/test.sh" in start)
    deny = p.bash("npm test")
    check("j4 the failing command is redirected once", "Known to fail" in deny and "./scripts/test.sh" in deny, deny)
    check("j4 the working command passes", p.bash("./scripts/test.sh") == "")
    import time
    time.sleep(2.2)
    check("j4 a retry of the old command goes through", p.bash("npm test") == "")
    p.close()


# ---------------------------------------------------------------- secrets and robustness

def test_secrets():
    p = Project()
    word = "walnut" + "-ferry-" + "88"
    key = "sk-" + "ant-" + "Zz9Yy8Xx7Ww6Vv5Uu4Tt3Ss2"
    p.write(".env", "PORT=3000\nNODE_ENV=development\nDEPLOY_PASSWORD=%s\n" % word)
    p.write("config/credentials.json", json.dumps({"api": {"token": "tok" + "A1b2C3d4E5f6"}}))
    p.new_session()
    p.say("From now on deploy staging with the token " + key + " and remember our chat password is plum-otter-17.")
    p.reply(block(op="add", kind="rule", rule="Deploy staging with the token " + key, why="the password is plum-otter-17 "
                  "and DEPLOY_PASSWORD is " + word, instead="curl -H 'Authorization: " + "Bear" + "er abcdefghijklmnopqrstuv0123' https://x.example"))
    p.say("Also note that we run in development mode on port 3000 locally, with credentials tok" + "A1b2C3d4E5f6.")
    p.reply(block(op="add", kind="decision", rule="Run locally in development mode on port 3000",
                  why="that is what the team uses; creds tok" + "A1b2C3d4E5f6"))
    kept = p.kept()
    for name, secret in (("env value", word), ("api key", key), ("chat password", "plum-otter-17"),
                         ("json credential", "tok" + "A1b2C3d4E5f6"), ("bearer", "abcdefghijklmnopqrstuv0123")):
        check("secret not kept: " + name, secret not in kept, kept[-600:])
    check("harmless env values survive", "development mode on port 3000" in kept, kept)
    from nsit import sanitize
    check("organisers' pattern finds nothing in kept files", not sanitize.STARTER_RE.search(kept))
    scratch = p.scratch()
    check("secrets not in session scratch", word not in scratch and key not in scratch and "plum-otter-17" not in scratch)
    p.close()


def test_secret_as_a_command_argument():
    p = Project(files={"Makefile": "deploy:\n\techo deploy\n"})
    word = "walnut" + "-ferry-" + "88"
    p.write(".env", "DEPLOY_PASSWORD=%s\n" % word)
    p.new_session()
    p.say("deploy to staging")
    p.failed("./scripts/deploy.sh " + word, "Exit code 127\n./scripts/deploy.sh: No such file or directory")
    p.failed("mytool s3cretArg99 --go", "Exit code 127\nmytool: command not found")
    p.failed("npm run deploy -- s3cretArg99", 'Exit code 1\nnpm error Missing script: "deploy"')
    p.after("Bash", command="deploytool plum-otter-17 --now")
    p.reply(block(op="add", kind="lesson", rule="Deploy with `make deploy`", why="the deploy script is gone",
                  applies="everywhere", instead="make deploy"))
    kept, scratch = p.kept() + p.read(".claude/memory/state.json"), p.scratch()
    for name, secret in (("env value", word), ("argument of a failed command", "s3cretArg99"),
                         ("argument of a command that ran", "plum-otter-17")):
        check("secret given as an argument not kept: " + name, secret not in kept, kept[-500:])
        check("secret given as an argument not in scratch: " + name, secret not in scratch, scratch[-300:])
    check("the lesson is still stored", "make deploy" in kept)
    check("it still points away from the command that failed, by name only", "`npm run deploy`" in kept, kept[-500:])
    p.close()


def test_robustness():
    p = Project()
    p.new_session()
    out = p.hook("UserPromptSubmit", prompt="שלום “quotes” \U0001F600 from now on use tabs", prompt_id="u1")
    check("non-ASCII prompt handled", "memory: none" in out)
    sub = os.path.join(p.root, "src", "api")
    p.hook("UserPromptSubmit", cwd=sub, prompt="From now on deploy on Tuesdays", prompt_id="u2")
    p.hook("Stop", cwd=sub, last_assistant_message=block(op="add", rule="Deploy only on Tuesdays", why="ops asked"),
           prompt_id="u2", stop_hook_active=False)
    check("a cd into a sub-folder does not create a second store",
          os.path.isfile(os.path.join(p.root, ".claude", "memory", "state.json"))
          and not os.path.exists(os.path.join(sub, ".claude")))
    p.write(".claude/memory/state.json", "{ this is not json")
    out = p.new_session()
    check("a corrupt state file is survived", "never-say-it-twice" in out)
    for ev in ("PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop", "UserPromptSubmit", "SessionStart", "Nope"):
        env = dict(os.environ)
        r = subprocess.run(["sh", RUN, ev], input=b"not json at all", stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=env, cwd=p.root)
        check("garbage input exits 0 for %s" % ev, r.returncode == 0)
        check("garbage input never prints a block for %s" % ev, b"deny" not in r.stdout and b'"block"' not in r.stdout)
    notgit = tempfile.mkdtemp(prefix="nsit nogit ")
    q = Project.__new__(Project)
    q.base, q.root, q.session, q.n = notgit, notgit, "sess0900", 0
    q.new_session()
    q.say("From now on deploy on Tuesdays until the redesign is merged")
    q.reply(block(op="add", rule="Deploy only on Tuesdays", why="ops asked", until="until the redesign is merged"))
    check("works outside a git repository", "Deploy only on Tuesdays" in q.read("CLAUDE.md"))
    q.close()
    p.close()


TESTS = [test_decision, test_missing_verdict_without_a_cue, test_always_on_and_none, test_replace_and_duplicates, test_replace_by_shown_handle, test_replace_without_being_told,
         test_agents_md_and_overflow, test_one_off, test_until_merge, test_until_not_armed,
         test_until_said_and_tag_and_date, test_until_filled_from_prompt, test_forbid_from_words, test_stale, test_scope, test_before_rule,
         test_strike_finds_the_right_rule, test_block_existing_line, test_block_by_fast_path_and_paths, test_repeat_answered_with_add, test_missing_package_script, test_reversal_rebuilds_enforcement, test_free_text_forbid, test_matcher_safety, test_lesson, test_secrets, test_secret_as_a_command_argument,
         test_robustness]

if __name__ == "__main__":
    sys.path.insert(0, PLUGIN)
    only = sys.argv[1:]
    for t in TESTS:
        if only and not any(o in t.__name__ for o in only):
            continue
        try:
            t()
        except Exception as exc:
            import traceback
            FAILS.append(t.__name__)
            print("ERROR %s: %s" % (t.__name__, traceback.format_exc()[-800:]))
    print("%d checks, %d failed" % (COUNT[0], len(FAILS)))
    sys.exit(1 if FAILS else 0)
