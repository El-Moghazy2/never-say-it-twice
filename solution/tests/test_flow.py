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
    md, arc = p.read("CLAUDE.md"), p.read(".claude/memory/archive.md")
    check("j6 an adopted line that is ended leaves the project's file", "pnpm" not in md and "generated/ by hand" in md, md)
    check("j6 and the archive has one row for it, with where it came from",
          arc.count("Use pnpm, never npm") == 1 and "ENDED" in arc and "source: the project's own instruction file" in arc, arc)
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
    check("j4 the report asks for the reason too", "what was wrong with the old line" in out, out)
    # the correction comes back the way Haiku often writes it: no reason, nobody named
    old = [l for l in p.read("CLAUDE.md").split("\n") if "npm test" in l][0].lstrip("- ").strip()
    p.say("Run the tests and tell me if they pass.")
    p.reply(block(op="add", kind="rule", rule="Run tests with `sh scripts/run-tests.sh`", why="not stated", who="the person",
                  applies="everywhere", replaces=old))
    led = p.read(".claude/memory/ledger.md")
    check("j4 a corrected line without a reason gets the one the check found",
          "why: `npm test` is not a script in package.json" in led, led)
    check("j4 and its source is the check, not the person",
          "source: found by checking the project's files" in led and "the person via chat" not in led
          and "first written in CLAUDE.md" in led, led)
    md = p.read("CLAUDE.md")
    check("j4 the instruction line carries that reason", "run-tests.sh`, because `npm test` is not a script" in md
          and old not in md, md)
    p.close()
    # a reason or a name given in the block is kept as given
    p = Project(files={"package.json": '{"name":"toy","scripts":{"lint":"node l.js"}}\n'})
    p.new_session()
    p.say("We run the tests through the shell script now, Sara moved them last week.")
    p.reply(block(op="add", kind="decision", rule="Run tests with `sh scripts/run-tests.sh`", why="Sara moved them last week",
                  who="Sara", applies="everywhere", replaces=old))
    led = p.read(".claude/memory/ledger.md")
    check("j1 a reason and a name from the person are not replaced by the check",
          "why: Sara moved them last week" in led and "Sara via chat" in led and "found by checking" not in led, led)
    p.close()
    # a reason from the reply, nobody named: the reason stays, the source is still the check
    p = Project(files={"package.json": '{"name":"toy","scripts":{"lint":"node l.js"}}\n'})
    p.new_session()
    p.say("Run the tests and tell me if they pass.")
    p.reply(block(op="add", kind="rule", rule="Run tests with `sh scripts/run-tests.sh`", who="the person", applies="everywhere",
                  why="The line said npm test, but package.json has no test script",
                  replaces=old).replace("\n```\n", "\nreplaces: none\n```\n"))        # the key twice, as Haiku wrote it once
    check("j5 a second 'replaces: none' does not keep the outdated line", old not in p.read("CLAUDE.md"), p.read("CLAUDE.md"))
    led = p.read(".claude/memory/ledger.md")
    check("j4 a reason given in the reply is kept, and the source is the check",
          "why: The line said npm test" in led and "source: found by checking the project's files" in led, led)
    check("j4 the reason reads on in the instruction line", "because the line said npm test" in p.read("CLAUDE.md"), p.read("CLAUDE.md"))
    p.close()
    # a line that the check has nothing against keeps "not stated"
    p = Project()
    p.new_session()
    p.say("Keep functions under forty lines from now on.")
    line = [l for l in p.read("CLAUDE.md").split("\n") if l.startswith("- ")][-1].lstrip("- ").strip()
    p.reply(block(op="add", kind="rule", rule="Keep functions under forty lines", applies="everywhere", replaces=line))
    led = p.read(".claude/memory/ledger.md")
    check("j5 no reason is made up where the check found nothing", "found by checking" not in led, led)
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
    # a scratch folder left in the temp folder by some other run must not decide this check
    other = os.path.join(tempfile.gettempdir(), "nsit-other-run-%d" % os.getpid())
    os.makedirs(other, exist_ok=True)
    with open(os.path.join(other, "s.json"), "w", encoding="utf-8") as fh:
        fh.write(word)
    try:
        scratch = p.scratch()
    finally:
        shutil.rmtree(other, ignore_errors=True)
    check("the scratch that is checked is the one this project's sessions wrote", scratch.strip() != "")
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


# ---------------------------------------------------------------- matchers: what exactly gets blocked

def _enforcement(p, item="m1"):
    """The enforcement line of one item in the ledger."""
    part = p.read(".claude/memory/ledger.md").split("## " + item)[-1].split("\n## ")[0]
    return "".join(l for l in part.splitlines() if "enforcement:" in l)


def test_secret_in_forbid_or_before():
    word = "walnut" + "-ferry-" + "88"
    pw = "Zx9" + "qLm42rTv8"
    p = Project(files={"deploy.sh": "echo deploy\n"})
    p.write(".env", "DEPLOY_PASSWORD=%s\n" % word)
    p.new_session()
    p.say("The prod password is plum-otter-17. Never push to the CI remote by hand, CI owns it.")
    url = "https" + "://ci:%s@git.example.com/acme/app.git" % pw       # put together here: no secret shape in this file
    p.reply(block(op="add", kind="rule", rule="Never push to the CI remote by hand", why="CI owns that remote",
                  forbid="curl -u admin:plum-otter-17, git push " + url, instead="open a pull request"))
    p.say("Lint before every deploy, Sam asked.")
    p.reply(block(op="add", kind="rule", rule="Run the linter before a deploy", why="Sam asked",
                  before="deploy.sh %s" % word))
    kept = p.kept() + p.read(".claude/memory/state.json")
    for name, secret in (("chat password in forbid", "plum-otter-17"), ("password in a URL in forbid", pw),
                         ("env value in before", word)):
        check("secret in a matcher not kept: " + name, secret not in kept, kept[-500:])
    from nsit import sanitize
    check("organisers' pattern finds nothing in the state", not sanitize.STARTER_RE.search(kept))
    check("the entry is cut before the value, not lost", "blocked: running `curl -u`, `git push`" in _enforcement(p), _enforcement(p))
    check("and still denies", p.bash("git push https://example.org/acme/app.git") != "" and p.bash("curl -u someone https://example.org") != "")
    check("a cut entry is not wider than what was named", p.bash("curl https://example.org") == "")
    check("a before entry is cut the same way", "a notice before running `deploy.sh`" in _enforcement(p, "m2"), _enforcement(p, "m2"))
    p.say("Never push to main directly, use pnpm, and generated is generated.")
    p.reply(block(op="add", kind="rule", rule="Push through a pull request and use pnpm", why="main is protected",
                  forbid="npm, npx, generated/, git push origin main", instead="pnpm"))
    line = _enforcement(p, "m3")
    check("ordinary entries pass the filter untouched", "`npm`, `npx`, `git push origin main`" in line
          and "`generated/**`" in line, line)
    p.close()


def test_a_path_in_a_rule_is_not_a_freeze():
    p = Project(files={"docs/api.md": "# API\n", "test/price.test.js": "// t\n"})
    p.new_session()
    p.say("Never change the signature of an exported function in src/api without also updating docs/api.md.")
    p.reply(block(op="add", kind="rule", rule="Never change the signature of an exported function in src/api "
                  "without also updating docs/api.md in the same change", why="the docs must match the code",
                  applies="paths: src/api/**"))
    check("j3 'never change X without Y' freezes nothing", "reminder only" in _enforcement(p), _enforcement(p))
    check("j3 both files stay editable", p.edit("src/api/price.js") == "" and p.edit("docs/api.md") == "")
    p.say("Do not modify the tests to make them pass, fix the code. And keep the licence headers in src/web.")
    p.reply(block(op="add", kind="rule", rule="Do not modify the tests to make them pass", why="the tests are the spec",
                  applies="paths: test/**"))
    p.reply(block(op="add", kind="rule", rule="Do not remove the licence header from files in src/web",
                  why="legal asked for it", applies="paths: src/web/**"))
    check("j3 a rule about how to edit is advice", p.edit("test/price.test.js") == ""
          and p.edit("test/new.test.js", tool="Write") == "" and p.edit("src/web/title.js") == "")
    p.say("Until v2.3 ships do not change anything in src/api except for bug fixes.")
    p.reply(block(op="add", kind="rule", rule="Do not change anything in src/api except for bug fixes",
                  why="release freeze", applies="paths: src/api/**", until="v2.3 ships"))
    check("j3 a rule with an exception in it is advice too", p.edit("src/api/price.js") == "")
    # what was enforced before still is
    p.say("Hands off the pricing page, Maya owns it.")
    p.reply(block(op="add", kind="rule", rule="Leave `src/web/pricing.html` alone", why="Maya owns it",
                  applies="paths: src/web/pricing.html"))
    check("j2 'leave it alone' is still enforced unasked", p.edit("src/web/pricing.html") != "" and p.edit("src/web/title.js") == "")
    p.say("One more: no edits to docs/api.md by hand, it is generated from the code.")
    p.reply(block(op="add", kind="rule", rule="Do not edit docs/api.md without running the generator",
                  why="it is generated", forbid="docs/api.md"))
    check("j6 a block asked for with forbid: holds whatever the wording", p.edit("docs/api.md") != "")
    p.close()
    p = Project(claude_md="# Toy\n\n- Keep functions small.\n")
    p.new_session()
    p.say("The files under generated/ are generated, never edit them by hand.")
    p.reply(block(op="add", kind="rule", rule="Never edit files under generated/ by hand", why="they are generated"))
    check("j6 a lasting 'never edit' is a reminder at first", "reminder only" in _enforcement(p) and p.edit("generated/client.js") == "", _enforcement(p))
    p.say("You edited generated/client.js by hand again. I already told you those files are generated.")
    p.reply("Sorry, reverted.\n\n```memory\nop: strike m1\n```")
    check("j6 and a block after the complaint", "blocked: editing `generated/**`" in _enforcement(p) and p.edit("generated/client.js") != "", _enforcement(p))
    p.close()
    p = Project(claude_md="# Toy\n\n- Keep functions small.\n")
    p.new_session()
    p.say("You edited generated/client.js by hand again. I already told you. Make sure this cannot happen again.")
    p.reply(block(op="add", kind="rule", rule="Never edit files under generated/ by hand", why="they are generated"))
    check("j6 a complaint answered with a new rule and no forbid: is blocked at once, as before",
          "blocked: editing `generated/**` (broken 2 times)" in _enforcement(p), _enforcement(p))
    p.close()


def test_strike_keeps_the_reason_and_reads_replaces():
    p = Project(claude_md="# Toy shop\n\n- Use pnpm, never npm.\n- Keep functions small.\n")
    p.new_session()
    p.say("You ran npm install again even though CLAUDE.md says to use pnpm. This keeps happening.")
    p.reply("Sorry.\n\n```memory\nop: strike\nrule: Use pnpm for every package command (install, add, remove, run, exec). "
            "Never use npm, npx, or yarn.\nwhy: npm rewrites the lockfile Sara maintains\nreplaces: Use pnpm, never npm.\n"
            "forbid: npm, npx\ninstead: pnpm install\n```")
    led = p.read(".claude/memory/ledger.md")
    check("j6 a reworded strike finds the line through replaces", "Use pnpm, never npm" in led
          and "blocked: running `npm`, `npx`" in led, led)
    check("j6 the reason given with the complaint is kept", "why: npm rewrites the lockfile Sara maintains" in led, led)
    check("j6 and shown when the call is denied", "Why: npm rewrites the lockfile Sara maintains" in p.bash("npm install left-pad"))
    check("j6 the project's line is not copied", p.read("CLAUDE.md").count("pnpm") == 1, p.read("CLAUDE.md"))
    p.say("And again npm. I told you.")
    p.reply("Sorry.\n\n```memory\nop: strike m1\nwhy: some other reason\n```")
    led = p.read(".claude/memory/ledger.md")
    check("j6 a reason that is already there is not overwritten", "Sara maintains" in led and "some other reason" not in led, led)
    p.close()


def test_dotfile_paths():
    p = Project(files={".eslintrc.json": "{}\n", ".github/workflows/ci.yml": "on: push\n", "biome.json": "{}\n"})
    p.new_session()
    p.say("You changed the lint config again. I told you already: the lint and CI configuration is not yours to edit.")
    p.reply(block(op="add", kind="rule", rule="Do not edit the lint and CI configuration", why="the platform team owns it",
                  forbid=".eslintrc.json, biome.json, .github/workflows/**, ., .., ./src, ../x, .claude/settings.json, .git/config"))
    line = _enforcement(p)
    check("j6 dotfiles are accepted as paths", "`.eslintrc.json`" in line and "`.github/workflows/**`" in line and "`biome.json`" in line, line)
    check("j6 and blocked", p.edit(".eslintrc.json") != "" and p.edit(".github/workflows/ci.yml") != "" and p.edit("biome.json") != ""
          and p.bash("sed -i s/a/b/ .eslintrc.json") != "")
    check("j6 here, up, .claude and .git are still refused", ".claude" not in line and ".git/" not in line and "`.`" not in line
          and "./" not in line and p.edit("src/api/price.js") == "" and p.edit(".claude/settings.json") == "", line)
    p.close()


def test_block_only_what_was_named():
    p = Project(claude_md="# Toy\n\n- Never run `npm run seed` against the API database; use `sh scripts/seed-db.sh`.\n"
                          "- Don't run docker compose down -v, it wipes the volumes.\n- Never run `rm -rf` on the data folder.\n"
                          "- Do not run `git push --force`.\n")
    p.new_session()
    p.say("You ran npm run seed against the API database again. CLAUDE.md says not to. This keeps happening.")
    p.reply("Sorry.\n\nmemory: none")
    check("j6 a strike on one package script names that script", "blocked: running `npm run seed`" in _enforcement(p)
          and "`npm run`" not in _enforcement(p), _enforcement(p))
    check("j6 that script is denied", "sh scripts/seed-db.sh" in p.bash("npm run seed"))
    check("j6 the other scripts and the replacement run", p.bash("npm run lint") == "" and p.bash("npm run build") == ""
          and p.bash("sh scripts/seed-db.sh") == "")
    p.say("And you ran docker compose down -v again, it wiped the volumes. I told you already.")
    p.reply("Sorry.\n\nmemory: none")
    check("j6 docker compose down is denied", p.bash("docker compose down -v") != "", _enforcement(p, "m2"))
    check("j6 docker compose up is not", p.bash("docker compose up -d") == "")
    p.say("You ran rm -rf on the data folder again. I told you never to do that.")
    p.reply("Sorry.\n\nmemory: none")
    check("j6 a quoted forbidden command is the matcher, not the alternative", "blocked: running `rm -rf`" in _enforcement(p, "m3")
          and "do instead" not in _enforcement(p, "m3"), _enforcement(p, "m3"))
    check("j6 rm -rf is denied", p.bash("rm -rf data") != "" and p.bash("rm notes.txt") == "")
    p.say("You force-pushed again. CLAUDE.md says do not run git push --force. How many times?")
    p.reply("Sorry.\n\nmemory: none")
    check("j6 the whole quoted command is taken", "blocked: running `git push --force`" in _enforcement(p, "m4"), _enforcement(p, "m4"))
    check("j6 force-push denied, a plain push is not", p.bash("git push --force") != "" and p.bash("git push") == "")
    p.close()
    p = Project()
    p.new_session()
    p.say("Never force-push and never push to main directly, I told you already.")
    p.reply(block(op="add", kind="rule", rule="Never force-push to a shared branch", why="it rewrites history others pulled",
                  forbid="git push --force", instead="git push"))
    p.reply(block(op="add", kind="rule", rule="Push to a feature branch and open a pull request", why="main is protected",
                  forbid="git push origin main", instead="git push origin <feature-branch>"))
    check("j6 'instead: git push' does not let 'git push --force' through", p.bash("git push --force") != "")
    check("j6 four words are kept", "`git push origin main`" in _enforcement(p, "m2"), _enforcement(p, "m2"))
    check("j6 push to main denied", p.bash("git push origin main") != "")
    check("j6 push to a feature branch and a plain push pass", p.bash("git push origin feature/x") == "" and p.bash("git push") == "")
    p.reply(block(op="add", kind="rule", rule="Never install a package globally or wipe node_modules", why="it hides missing dependencies",
                  forbid="npm install -g <package>, rm -rf node_modules && npm install, docker compose down --volumes=true"))
    line = _enforcement(p, "m3")
    check("j6 a fourth word that is no part of the command does not lose the entry", "`npm install -g`" in line
          and "`rm -rf node_modules`" in line and "`docker compose down`" in line, line)
    check("j6 and it is denied", p.bash("npm install -g typescript") != "" and p.bash("npm install left-pad") == "")
    p.close()
    # a rule that quotes what is forbidden and what to run instead
    p = Project(claude_md="# Toy\n\n- Do not run `npm install` or `npm ci`; use `pnpm install --frozen-lockfile`.\n- Keep functions small.\n")
    p.new_session()
    p.say("You ran npm install again. CLAUDE.md says: do not run npm install or npm ci, use pnpm install --frozen-lockfile. "
          "This keeps happening.")
    p.reply("Sorry.\n\nmemory: none")
    check("j6 a second forbidden command is not offered as the alternative", "blocked: running `npm install`" in _enforcement(p)
          and "do instead: pnpm install --frozen-lockfile" in _enforcement(p), _enforcement(p))
    check("j6 the alternative of the rule runs", p.bash("npm install") != "" and p.bash("pnpm install --frozen-lockfile") == "")
    p.close()
    p = Project(claude_md="# Toy\n\n- Never run `npm install`; use `npm install --frozen-lockfile`.\n- Keep functions small.\n")
    p.new_session()
    p.say("You ran a plain npm install again. CLAUDE.md says: never run npm install, use npm install --frozen-lockfile. "
          "This keeps happening.")
    p.reply("Sorry.\n\nmemory: none")
    check("j6 the command a rule recommends is not blocked by that rule", "blocked" not in _enforcement(p)
          and p.bash("npm install --frozen-lockfile") == "", _enforcement(p))
    p.close()


def test_fast_path_for_a_command_rule():
    replies = ("Sorry, I will use pnpm.\n\nmemory: none",
               "Sorry.\n\n```memory\nop: strike\nrule: Use pnpm, never npm.\n```",
               "Sorry.\n\n```memory\nop: strike\nrule: [CLAUDE.md line 3] Use pnpm, never npm.\n```",
               "Sorry.\n\n```memory\nop: strike\nrule: Use pnpm, never npm.\ninstead: pnpm install\n```")
    for n, reply in enumerate(replies):
        p = Project(claude_md="# Toy shop\n\n- Use pnpm, never npm.\n- Keep functions small.\n")
        p.new_session()
        p.say("You ran npm install again even though CLAUDE.md says to use pnpm. This keeps happening. Please make it stop.")
        p.reply(reply)
        check("j6 reply %d: a rule that ends with the command name is blocked without forbid:" % n,
              "blocked: running `npm` (broken 2 times)" in _enforcement(p), _enforcement(p))
        check("j6 reply %d: npm denied, pnpm and git pass" % n, p.bash("npm install left-pad") != ""
              and p.bash("pnpm install left-pad") == "" and p.bash("git status") == "")
        p.close()


def test_command_rule_said_at_the_command():
    p = Project()
    p.new_session()
    p.say("Before any commit in this repo run npm run lint first. CI rejects unlinted commits.")
    p.reply(block(op="add", kind="rule", rule="Run `npm run lint` before any commit", why="CI rejects unlinted commits",
                  applies="command: git commit"))
    check("j3 a rule for a command gets a notice at that command", "a notice before running `git commit`" in _enforcement(p), _enforcement(p))
    check("j3 it is still not always-on", "lint" not in p.read("CLAUDE.md"))
    p.new_session()
    out = p.say("Add a comment to src/web/title.js and check it in to git.")
    check("j3 the request does not name the command", "npm run lint" not in out, out)
    first = p.bash('git add -A && git commit -m "title comment"')
    check("j3 the rule arrives when the command runs", "npm run lint" in first and "CI rejects" in first
          and "goes through the second time" in first, first)
    import time
    time.sleep(2.2)
    check("j3 the retry goes through", p.bash('git add -A && git commit -m "title comment"') == "")
    check("j3 other commands untouched", p.bash("git status") == "" and p.bash("npm run lint") == "")
    p.say("Never skip the hooks when pushing. And note how the tests run.")
    p.reply(block(op="add", kind="rule", rule="Never push with --no-verify", why="the hooks run the tests",
                  applies="command: git push"))
    p.reply(block(op="add", kind="lesson", rule="Run the tests with `sh scripts/run-tests.sh`", why="there is no npm test script",
                  applies="command: sh scripts/run-tests.sh"))
    check("j3 a prohibition for a command is not turned into a notice", "reminder only" in _enforcement(p, "m2")
          and p.bash("git push origin feature/x") == "", _enforcement(p, "m2"))
    check("j4 nor is a lesson", "reminder only" in _enforcement(p, "m3") and p.bash("sh scripts/run-tests.sh") == "", _enforcement(p, "m3"))
    p.reply(block(op="add", kind="rule", rule="Never deploy without running the tests first", why="a broken deploy cost us a day",
                  applies="command: make deploy"))
    check("j6 'never X without Y' is advice until it is broken", "reminder only" in _enforcement(p, "m4")
          and p.bash("make deploy") == "", _enforcement(p, "m4"))
    p.reply(block(op="add", kind="decision", rule="Format the code with `npx prettier --write .`", why="one style for everybody",
                  applies="command: npx prettier"))
    check("j3 the command a rule recommends is not held up by that rule", "reminder only" in _enforcement(p, "m5")
          and p.bash("npx prettier --write .") == "", _enforcement(p, "m5"))
    p.say("You deployed without running the tests again. I told you already.")
    p.reply("Sorry.\n\n```memory\nop: strike m4\n```")
    check("j6 and a block after the complaint, as before", "blocked: running `make deploy`" in _enforcement(p, "m4")
          and p.bash("make deploy") != "", _enforcement(p, "m4"))
    p.close()


def test_notice_wording_and_a_later_block():
    for rule in ("Run npm run lint before any git commit in this repo, and do not commit if it fails.",
                 "Run npm run lint before any git commit; do not commit if lint fails",
                 "Run npm test before every git commit, and do not commit if it fails."):
        p = Project()
        p.new_session()
        p.say("Before any commit in this repo run the checks first. CI rejects it otherwise.")
        p.reply(block(op="add", kind="rule", rule=rule, why="CI rejects it otherwise", applies="command: git commit"))
        check("j3 'X before Y, and do not Y if it fails' gets the notice: " + rule[:40],
              "a notice before running `git commit`" in _enforcement(p), _enforcement(p))
        p.new_session()
        p.say("Add a comment to src/web/title.js and check it in to git.")
        first = p.bash('git add -A && git commit -m "title comment"')
        check("j3 and it is said when the commit runs", "goes through the second time" in first, first)
        p.close()
    for op in ("strike", "update"):
        p = Project()
        p.new_session()
        p.say("Push only after the tests pass, CI is slow.")
        p.reply(block(op="add", kind="rule", rule="Push only after the tests pass", why="CI is slow", applies="command: git push"))
        check("j3 a notice on the whole command", "a notice before running `git push`" in _enforcement(p), _enforcement(p))
        p.say("You force-pushed again. I told you already.")
        p.reply("Sorry.\n\n```memory\nop: %s m1\nforbid: git push --force\n```" % op)
        line = _enforcement(p)
        check("j6 %s: a block on something narrower does not block the whole command" % op,
              "blocked: running `git push --force`" in line and "`git push`," not in line, line)
        check("j6 %s: force-push denied, other pushes pass" % op, p.bash("git push --force") != ""
              and p.bash("git push") == "" and p.bash("git push origin feature/x") == "")
        p.close()


def test_lesson_without_a_matcher():
    p = Project(files={"scripts/run-tests.sh": "jest\n"})
    p.new_session()
    p.say("run the unit tests")
    p.failed("./scripts/run-tests.sh unit", "Exit code 127\n./scripts/run-tests.sh: line 1: jest: command not found")
    p.reply(block(op="add", kind="lesson", rule="Run the unit tests with `npx jest`", why="the wrapper script needs jest on the PATH",
                  applies="everywhere", instead="npx jest"))
    line = _enforcement(p)
    check("j4 a lesson with nothing to match is a reminder, not a pointer away from nothing",
          "reminder only" in line and "matching action" not in line, line)
    check("j4 the lesson itself is kept", "npx jest" in p.read("CLAUDE.md"))
    p.close()
def test_secret_posing_as_a_subcommand():
    p = Project()
    word = "sword" + "fish"
    mixed = "Plum" + "Otter"
    p.write(".env", "DEPLOY_PASSWORD=%s\nAPI_TOKEN=%s\n" % (word, mixed))
    p.new_session()
    p.say("deploy to staging")
    p.after("Bash", command="npm run lint")
    p.failed("git push origin main", "Exit code 1\nremote: Permission denied")
    check("an ordinary head is kept whole", "OK npm run lint\n" in p.scratch() and "FAIL env git push\n" in p.scratch(), p.scratch()[-300:])
    hints = ""
    for cmd in ("npx " + word, "git " + mixed, "npm run " + word, "make " + mixed, "sh %s.sh" % word, "npm " + word):
        p.after("Bash", command=cmd)
        hints += p.failed(cmd, "Exit code 127\n%s: command not found" % cmd.split()[0])
    scratch = p.scratch().lower()
    check("secret after a tool name not in scratch", word not in scratch and mixed.lower() not in scratch, scratch[-300:])
    check("secret after a tool name not in the failure hint", word not in hints.lower() and mixed.lower() not in hints.lower(), hints[-300:])
    check("the program is still noted, by name only", "FAIL other npm\n" in p.scratch() and "FAIL env git\n" in p.scratch()
          and "OK git\n" in p.scratch(), p.scratch()[-300:])
    check("a name that is all that is left is not taken as a wrong command", "FAIL env npm\n" not in p.scratch()
          and "FAIL env npx\n" not in p.scratch(), p.scratch()[-300:])
    check("and no hint offers it as the thing to forbid", "kind: lesson" in hints and "forbid:" not in hints and "tells to run" not in hints, hints[-600:])
    p.reply(block(op="add", kind="lesson", rule="Deploy with `make deploy`", why="the deploy script is gone",
                  applies="everywhere", instead="make deploy"))
    kept = (p.kept() + p.read(".claude/memory/state.json")).lower()
    check("a lesson after it keeps no secret", "make deploy" in kept and word not in kept and mixed.lower() not in kept, kept[-400:])
    check("nor does the scratch after the reply", word not in p.scratch().lower() and mixed.lower() not in p.scratch().lower(), p.scratch()[-300:])
    p.close()


def test_failed_script_names_the_right_line():
    md = "Push only after the tests pass.\nNever commit node_modules.\nRun tests with `sh scripts/run-tests.sh`.\n"
    p = Project(claude_md=md, files={"scripts/run-tests.sh": "flyctl status\n", "scripts/check.js": "require('left-pad');\n"})
    p.new_session()
    p.say("run the tests")
    ctx = p.failed("node scripts/check.js", "Exit code 1\nError: Cannot find module 'left-pad'")
    check("j4 `node x.js` is not found in a line about node_modules", "tells to run" not in ctx and "Never commit" not in ctx, ctx)
    check("j4 the hint names the script that failed", "forbid: node scripts/check.js," in ctx, ctx)
    ctx = p.failed("python -m pytest", "Exit code 1\n/usr/bin/python: No module named pytest")
    check("j4 a bare interpreter is never offered as the thing to forbid", "kind: lesson" in ctx and "forbid:" not in ctx, ctx)
    ctx = p.failed("cp dist/app.js public/", "Exit code 1\ncp: cannot stat 'dist/app.js': No such file or directory")
    check("j4 nor is a bare core tool", "kind: lesson" in ctx and "forbid:" not in ctx and "tells to run" not in ctx, ctx)
    ctx = p.failed("sh ./scripts/run-tests.sh", "Exit code 127\nscripts/run-tests.sh: line 1: flyctl: command not found")
    check("j4 a failing script points at the line that names it", "CLAUDE.md line 3 tells to run `sh ./scripts/run-tests.sh`" in ctx, ctx)
    check("j4 and not at a line that merely holds the letters sh", "Push only after" not in ctx, ctx)
    ctx = p.failed("sh scripts/run-tests.sh", "Exit code 127\nscripts/run-tests.sh: line 1: flyctl: command not found")
    check("j4 the same without ./", "CLAUDE.md line 3 tells to run `sh scripts/run-tests.sh`" in ctx and "forbid: sh scripts/run-tests.sh," in ctx, ctx)
    check("j4 the scratch holds interpreter and script", "FAIL env sh scripts/run-tests.sh\n" in p.scratch(), p.scratch()[-300:])
    p.reply(block(op="add", kind="lesson", rule="Run tests with `npm run test:unit`", why="the shell script needs flyctl, which is not installed",
                  applies="everywhere", replaces="Run tests with `sh scripts/run-tests.sh`.", instead="npm run test:unit"))
    p.new_session()
    deny = p.bash("sh scripts/run-tests.sh")
    check("j4 the lesson points away from the script, not from `sh`", "Known to fail" in deny and "npm run test:unit" in deny, deny)
    check("j4 another script run by sh is left alone", p.bash("sh scripts/seed-db.sh") == "")
    p.close()


def test_script_named_like_a_secret():
    # "secrets:pull" reads as keyword: value to the secret filter, so the head is cut to the bare `npm`
    p = Project()
    p.new_session()
    p.say("pull the settings for local development")
    ctx = p.failed("npm run secrets:pull", 'Exit code 1\nnpm error Missing script: "secrets:pull"')
    check("j4 a head cut to `npm` names no instruction line", "tells to run" not in ctx and "Run tests with" not in ctx, ctx)
    check("j4 and `npm` is not offered as the thing to forbid", "forbid: npm" not in ctx, ctx)
    check("j4 nor noted as a wrong command", "FAIL other npm\n" in p.scratch() and "FAIL env npm\n" not in p.scratch(), p.scratch()[-300:])
    check("j4 a reply without a verdict is not asked again for it", '"decision": "block"' not in p.reply("That package script does not exist."))
    p.say("then find the command that works")
    p.reply(block(op="add", kind="lesson", rule="Fetch the local settings with `make settings`", why="that package script does not exist",
                  applies="everywhere", instead="make settings"))
    state = p.read(".claude/memory/state.json")
    check("j4 a lesson after it is kept, with no matcher", "make settings" in state and '"npm"' not in state, state[-600:])
    p.new_session()
    check("j4 and the other npm commands pass", p.bash("npm install") == "" and p.bash("npm test") == "" and p.bash("npm run lint") == "")
    ctx = p.failed("sh scripts/migrate-2024-01-15.sh", "Exit code 127\nscripts/migrate-2024-01-15.sh: line 2: flyctl: command not found")
    check("j4 a script with a date in its name is named whole",
          "`sh scripts/migrate-2024-01-15.sh` failed" in ctx and "kind: lesson" in ctx and "tells to run" not in ctx, ctx)
    ctx = p.failed("sh run-" + "Xk9fQ2mZp7" + "Lw4Tn8Vb3Rj6Hd", "Exit code 127: flyctl: command not found")
    check("j4 a head cut to a core tool still asks for a lesson, with nothing to forbid",
          "`sh` failed" in ctx and "kind: lesson" in ctx and "forbid:" not in ctx and "tells to run" not in ctx, ctx)
    p.close()


def test_project_says_what_is_wrong():
    p = Project()
    p.new_session()
    p.say("run the tests")
    for name, error in (("a refusal that says how", 'Exit code 1\nRefusing to run: SHOP_ENV must be "test". Start the checks with: SHOP_ENV=test npm test'),
                        ("a setting that is not set", "Exit code 1\nError: DATABASE_URL is not set"),
                        ("a missing environment variable", "Exit code 1\nMissing environment variable SHOP_ENV"),
                        ("a variable that must be set", "Exit code 1\nSHOP_ENV must be set to test"),
                        ("a port in use", "Exit code 1\nError: listen EADDRINUSE: address already in use :::3000"),
                        ("the wrong engine", "Exit code 1\nnpm error code EBADENGINE\nnpm error Unsupported engine"),
                        ("no docker", "Exit code 1\nCannot connect to the Docker daemon at unix:///var/run/docker.sock"),
                        ("a step that comes first", "Exit code 1\nRun `npm run build:fixtures` first"),
                        ("a yarn script that is missing", 'Exit code 1\nerror Command "test" not found.'),
                        ("a test folder that is missing", "Exit code 4\nERROR: file or directory not found: tests/unit")):
        ctx = p.failed("npm test", error)
        check("j4 asks for a lesson after " + name, "kind: lesson" in ctx and "forbid: npm test," in ctx, ctx)
    for name, error in (("a failing assertion", "Exit code 1\nAssertionError [ERR_ASSERTION]: math is broken\n    at Object.<anonymous> (scripts/check.js:2:8)\n  code: 'ERR_ASSERTION'"),
                        ("a failing test under a tool that reports its .env", "Exit code 1\nEnvironment variables loaded from .env\n\n FAIL  tests/price.test.js\n  expected 3, received 4\nTests: 1 failed, 5 passed"),
                        ("a compile error", "Exit code 2\nsrc/a.ts(3,5): error TS2551: Property 'nmae' does not exist on type 'User'. Did you mean 'name'?"),
                        ("a network timeout", "Exit code 1\nnpm error network request to https://registry.npmjs.org/x failed, reason: connect ETIMEDOUT"),
                        ("an assertion about a value that must be set", "Exit code 1\nAssertionError [ERR_ASSERTION]: total must be set before checkout\n    at Object.<anonymous> (scripts/check.js:2:8)"),
                        ("a test title about a value that is not set", "Exit code 1\n  x returns 400 when the price is not set (3 ms)\nTests: 1 failed, 5 passed"),
                        ("a test title that starts with a capital", "Exit code 1\n  1) Cart total must be set to zero for an empty cart:\n  1 failing"),
                        ("a run that stopped at the first error", "Exit code 1\nTest run failed at first error"),
                        ("an assertion about the order of steps", "Exit code 1\nAssertionError [ERR_ASSERTION]: migrations should run before seeding, seeding ran first")):
        check("j4 no lesson after " + name, p.failed("npm test", error) == "")
    check("j4 and none of them is noted as a wrong command", p.scratch().count("FAIL env npm test\n") == 10, p.scratch()[-300:])
    p.close()
    p = Project()
    p.new_session()
    p.say("Run npm test and tell me what happens. Do not fix anything.")
    p.failed("npm test", "Exit code 1\nAssertionError [ERR_ASSERTION]: discount is not set for empty carts\n    at Object.<anonymous> (scripts/check.js:2:8)")
    check("j4 so a reply without a verdict is not asked again for it", '"decision": "block"' not in p.reply("One test fails: the discount is not set."))
    p.close()


def test_flag_anywhere_in_the_command():
    p = Project()
    p.new_session()
    p.say("Never force-push and never skip the commit hooks, the release branch was overwritten last week.")
    p.reply(block(op="add", kind="rule", rule="Never force-push and never skip the commit hooks", why="the release branch was overwritten",
                  forbid="git push --force, git commit --no-verify", instead="open a pull request"))
    check("j6 the flag is found after other arguments", "not run" in p.bash("git push origin main --force"))
    check("j6 and in a commit", "not run" in p.bash("git commit --allow-empty -m wip --no-verify"))
    check("j6 the flag right after the command still counts", "not run" in p.bash("git push --force origin main"))
    check("j6 another flag is another command", p.bash("git push --force-with-lease origin main") == "")
    check("j6 the plain commands pass", p.bash("git push origin main") == "" and p.bash("git commit -m wip") == "" and p.bash("git push") == "")
    p.close()


def test_stream_redirects_are_not_writes():
    p = Project()
    p.new_session()
    p.say("Do not edit src/web/pricing.html, legal is reviewing it.")
    p.reply(block(op="add", kind="rule", rule="Do not edit src/web/pricing.html", why="legal is reviewing it",
                  forbid="src/web/pricing.html"))
    for cmd in ("ls src/web 2>&1", "ls src/web 2>/dev/null", "ls -la src/ 2>/dev/null", "cat src/web/pricing.html 2>&1",
                "ls src/web/ 2>/dev/null || echo none", "cat src/web/pricing.html >/dev/null", "ls src/web &>/dev/null",
                "cat src/web/pricing.html 2>$null"):
        check("j6 reading near a frozen file is allowed: " + cmd, p.bash(cmd) == "")
    p.say("what is in the web folder?")
    led = p.read(".claude/memory/ledger.md")
    check("j6 a read is not counted against the rule", "src/web/pricing.html" in led and "(broken" not in led, led)
    check("j6 writing to the frozen file through a redirect is denied", p.bash("echo x > src/web/pricing.html") != "")
    check("j6 also with the errors sent along", p.bash("echo x > src/web/pricing.html 2>&1") != "")
    p.say("status?")
    check("j6 and that is counted", "(broken 1 time)" in p.read(".claude/memory/ledger.md"), p.read(".claude/memory/ledger.md"))
    p.close()
# ---------------------------------------------------------------- found by the audit

def test_strike_of_an_unwritten_rule():
    p = Project()
    p.new_session()
    p.say("You ran npm install again. I told you we use pnpm here, never npm. This keeps happening, block it.")
    p.reply(block(op="strike", rule="Always use pnpm, never npm", forbid="npm, npx", instead="pnpm install"))
    led = p.read(".claude/memory/ledger.md")
    check("j6 a strike on a rule that is written nowhere stores the rule, blocked at once",
          "## m1 (rule)" in led and "blocked: running `npm`, `npx` (broken 2 times)" in led, led)
    check("j6 and the command is denied", "now blocked instead of repeated" in p.bash("npm install"))
    check("j6 and what to do instead passes", p.bash("pnpm install") == "")
    check("j6 no 'nothing matched' note is left for the next prompt", "named no stored item" not in p.say("ok"))
    p.reply(block(op="strike", rule="short"))
    p.say("fine")
    p.reply(block(op="relax", rule="Never deploy on Fridays, ops are away"))
    led = p.read(".claude/memory/ledger.md")
    check("j6 a strike without a usable rule, and a relax, still store nothing", "## m2" not in led, led)
    p.close()

    p = Project(claude_md="# Toy\n\n- Use pnpm, never npm.\n- Keep functions small.\n")
    p.new_session()
    p.say("You ran npm install again. CLAUDE.md says to use pnpm. This keeps happening.")
    p.reply(block(op="strike", rule="Never run npm install in this repo", forbid="npm", instead="pnpm install"))
    check("j6 a strike that paraphrases the written line still ends in a block", p.bash("npm install lodash") != "")
    check("j6 the project's own line stays", "- Use pnpm, never npm." in p.read("CLAUDE.md"), p.read("CLAUDE.md"))
    p.close()

    # the same line in two instruction files: no single line to adopt, and nothing new to add
    p = Project(claude_md="# Toy\n\n- Use pnpm, never npm.\n", files={"AGENTS.md": "# Agents\n\n- Use pnpm, never npm.\n"})
    p.new_session()
    p.say("You ran npm install again. CLAUDE.md says to use pnpm. This keeps happening.")
    p.reply(block(op="strike", rule="Use pnpm, never npm.", forbid="npm", instead="pnpm install"))
    check("j6 a strike that could not be kept either way still says so at the next prompt",
          "named no stored item" in p.say("ok"))
    check("j6 and it left no second copy of the line", p.read("CLAUDE.md").count("pnpm") == 1, p.read("CLAUDE.md"))
    p.close()


def test_same_sentence_other_folder():
    p = Project()
    p.new_session()
    p.say("From now on validate inputs in src/api with zod and in src/web with yup, Dana decided.")
    p.reply("Noted.\n\n```memory\nop: add\nkind: rule\nrule: Validate inputs in src/api with zod\nwhy: Dana decided\n"
            "applies: paths: src/api/**\nop: add\nkind: rule\nrule: Validate inputs in src/web with yup\nwhy: Dana decided\n"
            "applies: paths: src/web/**\n```\n")
    led = p.read(".claude/memory/ledger.md")
    check("j3 the same sentence about another folder is a second rule, not a newer version",
          "## m1" in led and "## m2" in led and "with zod" in led and "with yup" in led, led)
    check("j3 one rule file for each folder", "zod" in p.read(".claude/rules/memory-m1.md")
          and "yup" in p.read(".claude/rules/memory-m2.md"))
    p.say("Change of plan: in src/web we validate with valibot from now on, yup is unmaintained.")
    p.reply(block(op="add", kind="rule", rule="Validate inputs in src/web with valibot", why="yup is unmaintained",
                  applies="paths: src/web/**"))
    led = p.read(".claude/memory/ledger.md")
    check("j5 a change of mind in the same folder still replaces, and leaves the other folder alone",
          "## m3" not in led and "with valibot" in led and "with yup" not in led and "with zod" in led, led)
    p.close()

    p = Project(files={"src/web/checkout.html": "<h1>Checkout</h1>\n"})
    p.new_session()
    p.say("Do not edit src/web/pricing.html until the redesign is merged.")
    p.reply(block(op="add", kind="rule", rule="Do not edit `src/web/pricing.html`", why="the redesign replaces it",
                  applies="paths: src/web/pricing.html", until="until the redesign is merged"))
    p.new_session()
    p.say("Do not edit src/web/checkout.html either, legal is reviewing it.")
    p.reply(block(op="add", kind="rule", rule="Do not edit `src/web/checkout.html`", why="legal is reviewing it",
                  applies="paths: src/web/checkout.html", forbid="src/web/checkout.html"))
    check("j3 a second freeze does not lift the first", p.edit("src/web/pricing.html") != "" and p.edit("src/web/checkout.html") != "")
    check("j2 the first freeze keeps its end condition", "the redesign is merged" in p.read(".claude/memory/ledger.md"))
    os.remove(os.path.join(p.root, "src", "web", "checkout.html"))
    p.write("src/web/cart.html", "<h1>Cart</h1>\n")
    p.say("The checkout page is src/web/cart.html now. Do not edit it, legal is still reviewing.")
    p.reply(block(op="add", kind="rule", rule="Do not edit `src/web/cart.html`", why="legal is reviewing it",
                  applies="paths: src/web/cart.html"))
    led = p.read(".claude/memory/ledger.md")
    check("j5 a rule about a file that is gone is replaced, not kept next to the new one",
          "## m3" not in led and "cart.html" in led and "checkout.html" not in led and "pricing.html" in led, led)
    p.close()

    # the same two freezes written the way the plugin asks for them: the file in forbid:, no path scope
    for applies in ("everywhere", None):
        p = Project(files={"src/web/checkout.html": "<h1>Checkout</h1>\n"})
        p.new_session()
        p.say("Do not edit src/web/pricing.html until the redesign is merged.")
        kv = dict(op="add", kind="rule", rule="Do not edit `src/web/pricing.html`", why="the redesign replaces it",
                  forbid="src/web/pricing.html", until="until the redesign is merged")
        if applies:
            kv["applies"] = applies
        p.reply(block(**kv))
        p.new_session()
        p.say("Do not edit src/web/checkout.html either, legal is reviewing it.")
        kv = dict(op="add", kind="rule", rule="Do not edit `src/web/checkout.html`", why="legal is reviewing it",
                  forbid="src/web/checkout.html")
        if applies:
            kv["applies"] = applies
        p.reply(block(**kv))
        check("j3 a second freeze by forbid: does not lift the first (applies: %s)" % applies,
              p.edit("src/web/pricing.html") != "" and p.edit("src/web/checkout.html") != "", p.read(".claude/memory/ledger.md"))
        check("j2 the first freeze by forbid: keeps its end condition (applies: %s)" % applies,
              "the redesign is merged" in p.read(".claude/memory/ledger.md"))
        p.say("Do not edit src/web/checkout.html at all for now, legal found more problems.")
        p.reply(block(op="add", kind="rule", rule="Do not edit `src/web/checkout.html` at all for now",
                      why="legal found more problems", forbid="src/web/checkout.html"))
        led = p.read(".claude/memory/ledger.md")
        check("j5 a newer statement about the same file still replaces (applies: %s)" % applies,
              "## m3" not in led and "legal found more problems" in led and "pricing.html" in led, led)
        p.close()

    p = Project()
    p.new_session()
    p.say("From now on tests run with npm test.")
    p.reply(block(op="add", kind="decision", rule="Run the unit tests with npm test", why="the team agreed"))
    p.say("Change of plan: tests run with pnpm test from now on.")
    p.reply(block(op="add", kind="decision", rule="Run the unit tests with pnpm test", why="we moved to pnpm"))
    led = p.read(".claude/memory/ledger.md")
    check("j5 a reversal without a folder still replaces", "## m2" not in led and "pnpm test" in led and "with npm test" not in led, led)
    p.close()


def test_adopted_line_changes():
    for how in ("update", "replaces"):
        p = Project(claude_md="# Toy\n\n- Use pnpm, never npm.\n- Keep functions small.\n")
        p.new_session()
        p.say("You ran npm install again. CLAUDE.md says to use pnpm. This keeps happening.")
        p.reply("Sorry.\n\n```memory\nop: strike\nrule: Use pnpm, never npm.\nforbid: npm\ninstead: pnpm install\n```")
        check("j6 %s: the project line is adopted and blocked first" % how, p.bash("npm install") != ""
              and p.read("CLAUDE.md").count("pnpm") == 1)
        p.say("Change of plan: we use npm after all, not pnpm, the mirror only serves npm.")
        if how == "update":
            p.reply(block(op="update m1", rule="Use npm, not pnpm", why="the mirror only serves npm",
                          forbid="pnpm", instead="npm install"))
        else:
            p.reply(block(op="add", kind="decision", rule="Use npm, not pnpm", why="the mirror only serves npm",
                          replaces="Use pnpm, never npm.", forbid="pnpm", instead="npm install"))
        md = p.read("CLAUDE.md")
        check("j5 %s: the reversed project line leaves the instruction file" % how,
              "Use pnpm, never npm" not in md and "Keep functions small" in md, md)
        check("j5 %s: the new wording is in the managed block" % how,
              "- Use npm, not pnpm, because the mirror only serves npm. [m1]" in md, md)
        led = p.read(".claude/memory/ledger.md")
        source = led.split("- source:")[1].split("\n")[0]
        check("j5 %s: the new wording is the person's, not the project's" % how,
              "the person via chat" in source and "the project" not in source, led)
        check("j5 %s: breaches of the old wording are not counted against the new one" % how, "broken" not in led, led)
        arc = p.read(".claude/memory/archive.md")
        check("j5 %s: one archive row, with the source of the old line" % how, arc.count("Use pnpm, never npm") == 1
              and "CHANGED" in arc and "source: the project's own instruction file" in arc, arc)
        check("j5 %s: npm passes, and pnpm is what is blocked now" % how,
              p.bash("npm install") == "" and p.bash("pnpm install") != "")
        start = p.new_session()
        check("j5 %s: the new wording is listed at session start" % how, "[m1] Use npm, not pnpm" in start, start)
        p.close()


def test_archive_keeps_the_old_reason():
    p = Project()
    p.new_session()
    p.say("From now on store all money as integer cents, Tomas settled this after the invoice rounding bug.")
    p.reply(block(op="add", kind="decision", rule="Store all money as integer cents", why="the invoice rounding bug",
                  who="Tomas"))
    p.say("Change of plan: store money as decimal strings from now on, the bank API needs them.")
    p.reply(block(op="update m1", rule="Store all money as decimal strings", why="the bank API needs them", who="the person"))
    arc = p.read(".claude/memory/archive.md")
    check("j5 the archive keeps why the old wording existed and who said it",
          "Store all money as integer cents | why it existed: the invoice rounding bug | source: Tomas via chat, 20" in arc, arc)
    led = p.read(".claude/memory/ledger.md")
    check("j5 the ledger holds only what is active",
          "decimal strings" in led and "integer cents" not in led and "rounding bug" not in led and "Tomas" not in led, led)
    p.close()


def test_moved_path_in_do_instead():
    p = Project(claude_md="# Toy\n\n- Keep functions small.\n", files={"scripts/run-tests.sh": "echo ok\n"})
    p.new_session()
    p.say("run the tests")
    p.failed("npm test", 'Exit code 1\nnpm error Missing script: "test"')
    p.reply(block(op="add", kind="lesson", rule="Run the tests with `sh scripts/run-tests.sh`",
                  why="`npm test` has no script", applies="everywhere", instead="sh scripts/run-tests.sh"))
    check("j4 the lesson says what to do instead", "do instead: sh scripts/run-tests.sh" in p.read(".claude/memory/ledger.md"))
    git(p.root, "mv", "scripts/run-tests.sh", "scripts/test.sh")
    git(p.root, "commit", "-q", "-m", "rename the test script")
    p.new_session()
    led = p.read(".claude/memory/ledger.md")
    check("j2 a moved path is fixed in 'do instead' as well", "do instead: sh scripts/test.sh" in led and "run-tests.sh" not in led, led)
    deny = p.bash("npm test")
    check("j4 the redirect points at the script that exists", "Run instead: sh scripts/test.sh" in deny, deny)
    p.close()


def test_folder_instruction_file():
    nested = ("# API\n\n- Validate inputs with yup.\n- Seed the database with `scripts/seed-db.sh` before tests.\n"
              "- Build with `npm run build` or `make api` in this folder.\n- Never run npm run seed here, use the seed script.\n")
    p = Project(files={"src/api/CLAUDE.md": nested, "src/api/package.json": '{"scripts":{"build":"node b.js"}}\n'})
    start = p.new_session()
    check("j2 a folder's own file is not held against the root package.json or a root Makefile",
          "src/api/CLAUDE.md" not in start, start)
    p.say("In the API we validate inputs with zod now, not yup, Dana decided.")
    p.reply(block(op="add", kind="rule", rule="Validate inputs with zod", why="yup is unmaintained", who="Dana",
                  applies="paths: src/api", replaces="- Validate inputs with yup."))
    check("j5 an outdated line in a folder's own CLAUDE.md is replaced", "yup" not in p.read("src/api/CLAUDE.md")
          and "seed-db.sh" in p.read("src/api/CLAUDE.md"), p.read("src/api/CLAUDE.md"))
    check("j5 and archived with the file it was in", "(was in src/api/CLAUDE.md)" in p.read(".claude/memory/archive.md"))
    p.say("You ran npm run seed again. src/api/CLAUDE.md says not to. This keeps happening.")
    p.reply("Sorry.\n\n```memory\nop: strike\nrule: Never run npm run seed here, use the seed script.\n"
            "forbid: npm run seed\ninstead: sh scripts/seed-db.sh\n```")
    led = p.read(".claude/memory/ledger.md")
    check("j6 a line of a folder's own CLAUDE.md is adopted where it is",
          "first written in src/api/CLAUDE.md" in led and "blocked: running `npm run seed`" in led, led)
    check("j6 and enforced", p.bash("npm run seed") != "")
    check("j6 without a copy in the main file", "npm run seed" not in p.read("CLAUDE.md"), p.read("CLAUDE.md"))
    git(p.root, "mv", "scripts/seed-db.sh", "scripts/seed.sh")
    git(p.root, "commit", "-q", "-m", "rename the seed script")
    p.new_session()
    md = p.read("src/api/CLAUDE.md")
    check("j2 a moved path is fixed in a folder's own file", "`scripts/seed.sh`" in md and "seed-db.sh" not in md, md)
    p.close()

    p = Project(files={"src/api/CLAUDE.md": "# API\n\n- Validate every input with zod.\n"})
    p.new_session()
    p.say("From now on validate every input with zod, everywhere, Dana decided.")
    p.reply(block(op="add", kind="rule", rule="Validate every input with zod", why="Dana decided", applies="everywhere"))
    check("j3 a project-wide rule is kept even when one folder's file already says it",
          "Validate every input with zod" in p.read("CLAUDE.md"), p.read("CLAUDE.md"))
    check("j3 and that folder's file is left alone", "- Validate every input with zod." in p.read("src/api/CLAUDE.md"))
    p.close()

    # a folder's own file names paths from that folder: they are not looked up in the project root
    nested = "# API\n\n- Settings are read from `config.json` in this folder.\n- The entry point is `server.js`.\n"
    p = Project(files={"config.json": "{}\n", "server.js": "x\n", "src/api/config.json": "{}\n", "src/api/CLAUDE.md": nested})
    p.new_session()
    git(p.root, "rm", "-q", "config.json")
    git(p.root, "mv", "server.js", "src/api/server.js")
    git(p.root, "commit", "-q", "-m", "tidy the root")
    start = p.new_session()
    check("j2 a path that exists in the folder of a nested file is not reported as gone", "src/api/CLAUDE.md" not in start, start)
    check("j5 and a line that is right is not rewritten", p.read("src/api/CLAUDE.md") == nested, p.read("src/api/CLAUDE.md"))
    p.close()

    # the same line in the main file and in a folder's file: a quote of it means the main file
    p = Project(claude_md="# Toy\n\n- Validate inputs with yup.\n- Keep functions small.\n",
                files={"src/api/CLAUDE.md": "# API\n\n- Validate inputs with yup.\n"})
    p.new_session()
    p.say("The yup rule no longer applies, drop it.")
    p.reply(block(op="end", rule="Validate inputs with yup."))
    check("j5 a quoted line is taken out of the project-wide file first", "yup" not in p.read("CLAUDE.md")
          and "- Validate inputs with yup." in p.read("src/api/CLAUDE.md"), p.read("CLAUDE.md"))
    p.close()


def test_scope_named_in_words():
    p = Project()
    p.new_session()
    p.say("In the web frontend we never use inline styles, the CSP forbids them.")
    p.reply(block(op="add", kind="rule", rule="No inline styles in markup", why="the CSP forbids them",
                  applies="paths: web frontend"))
    check("j3 a place named in words becomes the folder it names", '  - "src/web/**"' in p.read(".claude/rules/memory-m1.md"),
          p.read(".claude/memory/ledger.md"))
    p.say("For the API, errors are returned as problem+json, the mobile client relies on it.")
    p.reply(block(op="add", kind="rule", rule="Return errors as problem+json", why="the mobile client relies on it",
                  applies="folder: the API"))
    check("j3 also when only the case differs", '  - "src/api/**"' in p.read(".claude/rules/memory-m2.md"),
          p.read(".claude/memory/ledger.md"))
    p.say("In the billing service amounts are always whole cents, finance asked.")
    p.reply(block(op="add", kind="rule", rule="Amounts are whole cents", why="finance asked",
                  applies="paths: the billing service"))
    led = p.read(".claude/memory/ledger.md")
    check("j3 words that name no folder are not kept as a glob that matches nothing",
          "## m3" in led and "billing service`" not in led and not os.path.exists(os.path.join(p.root, ".claude", "rules", "memory-m3.md")), led)
    check("j3 that rule is delivered everywhere instead of nowhere", "Amounts are whole cents" in p.read("CLAUDE.md"))
    start = p.new_session()
    check("j3 and listed at session start", "[m3] Amounts are whole cents" in start, start)
    out = p.say("Tidy up src/web/pricing.html")
    check("j3 the rule for the named folder shows for a file in it", "inline styles" in out and "problem+json" not in out, out)
    p.close()


def test_who_is_never_a_value():
    p = Project()
    word = "walnut" + "-ferry-" + "88"
    token = "gh" + "p_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6"
    p.write(".env", "DEPLOY_PASSWORD=%s\n" % word)
    p.new_session()
    p.say("From now on deploy only on Tuesdays.")
    p.reply(block(op="add", rule="Deploy only on Tuesdays", why="ops asked for it", who=token))
    p.say("And releases are cut by the release manager from now on.")
    p.reply(block(op="add", rule="Releases are cut by the release manager", why="one owner", who=word))
    kept = p.kept()
    check("secret not kept: a token where a name belongs", "ghp_" not in kept and "aBcDeF" not in kept, kept[-400:])
    check("secret not kept: an env value where a name belongs", "walnut" not in kept, kept[-400:])
    check("both items are kept, as said by the person", p.read(".claude/memory/ledger.md").count("the person via chat") == 2,
          p.read(".claude/memory/ledger.md"))
    p.close()
# ---------------------------------------------------------------- how a message is read (engine, until, scope)

def test_decision_next_to_this_task():
    p = Project()
    p.new_session()
    out = p.say("Tomas settled it: API errors always come back as JSON with a code field, the mobile app parses it. "
                "For this task, just tell me what src/api/price.js exports.")
    check("j1 'for this task' next to a decision is not a one-off", "one-off" not in out, out)
    p.reply(block(op="add", kind="decision", rule="API errors are returned as JSON with a code field",
                  why="the mobile app parses it", who="Tomas", applies="paths: src/api/**"))
    led = p.read(".claude/memory/ledger.md")
    check("j1 the decision is kept, with who and why", "code field" in led and "Tomas via chat" in led and "mobile app" in led, led)
    p.close()


def test_complaint_is_not_a_one_off():
    p = Project(claude_md="# Toy\n\n- Use pnpm, never npm.\n")
    p.new_session()
    out = p.say("Again! This time you ran npm install in src/web. CLAUDE.md says to use pnpm. Make it stop.")
    check("j6 a complaint with 'this time' offers a strike", "op: strike" in out and "one-off" not in out, out)
    p.reply("Sorry.\n\n```memory\nop: strike\nrule: Use pnpm, never npm.\nforbid: npm\ninstead: pnpm install\n```")
    check("j6 and the strike is kept", p.bash("npm install") != "")
    out = p.say("Use npm just this once. I know the rule says never, but the mirror is down.")
    check("j6 one-time wording still grants the exception", "exception to [m1]" in out and "one-off" in out, out)
    check("j6 for one call", p.bash("npm install") == "" and p.bash("npm install") != "")
    p.reply(block(op="end m1", why="the mirror is down"))
    out = p.say("go ahead and use npm again, just this once")
    check("j6 also next to 'again'", "exception to [m1]" in out and "op: strike" not in out, out)
    check("j6 again for one call: the rule was not ended in between", p.bash("npm install") == "" and p.bash("npm install") != "")
    p.reply(block(op="add", rule="npm is fine when the mirror is down", why="the mirror is down"))
    led = p.read(".claude/memory/ledger.md")
    check("j6 and a one-off stores nothing", "## m2" not in led and "mirror" not in led and "blocked: running `npm`" in led, led)
    p.close()


def test_one_time_wording_next_to_again():
    for said in ("Use npm again today only, the mirror is down.", "You can use npm again, only for now."):
        p = Project(claude_md="# Toy\n\n- Use pnpm, never npm.\n")
        p.new_session()
        p.say("You ran npm install again. CLAUDE.md says to use pnpm. This keeps happening.")
        p.reply("Sorry.\n\n```memory\nop: strike\nrule: Use pnpm, never npm.\nforbid: npm\ninstead: pnpm install\n```")
        out = p.say(said)
        check("j6 the exception is granted by: " + said[:30], "exception to [m1]" in out and "op: strike" not in out, out)
        check("j6 for one call after: " + said[:30], p.bash("npm install") == "" and p.bash("npm install") != "")
        p.close()
    # a request with "again" and "this time" is not a complaint the hook may record by itself
    p = Project(files={"docs/notes.md": "Nothing yet.\n", "src/api/orders.js": "export function total() {}\n"})
    p.new_session()
    p.say("From now on never change src/api without a line in docs/notes.md, Lena asked for it so the API log stays complete.")
    p.reply(block(op="add", kind="rule", rule="Never change src/api without adding a line to docs/notes.md",
                  why="so the API log stays complete", who="Lena"))
    led = p.read(".claude/memory/ledger.md")
    p.say("Rename the function total to sum in src/api/orders.js again. Skip the docs/notes.md line this time, "
          "it is a pure rename.")
    p.reply("Renamed.\n\nmemory: none")
    check("j6 no strike is guessed from 'again ... this time'", p.read(".claude/memory/ledger.md") == led
          and "broken" not in led, p.read(".claude/memory/ledger.md"))
    p.close()
    p = Project(claude_md="# Toy\n\n- Never edit files under generated/ by hand, run the generator.\n",
                files={"scripts/gen.js": "// gen\n"})
    p.new_session()
    p.say("Run node scripts/gen.js once more, this time so the files under generated/ are fresh.")
    p.reply("Done.\n\nmemory: none")
    check("j6 and no project line is adopted from it", p.edit("generated/client.js") == ""
          and not os.path.exists(os.path.join(p.root, ".claude", "memory", "state.json")))
    p.close()


def test_a_request_is_not_an_exception():
    p = Project()
    _branch(p)
    p.new_session()
    _pricing_rule(p)
    for said in ("Change the headline in src/web/pricing.html", "Go ahead and change the headline in src/web/pricing.html",
                 "Add an override style block to src/web/pricing.html",
                 "Change the headline in src/web/pricing.html for this ticket",
                 "Please update this one: src/web/pricing.html",
                 "Even though it is late, change the headline in src/web/pricing.html"):
        out = p.say(said)
        check("j2 no exception from: " + said[:30], "exception to [m1]" not in out and "one-off" not in out, out)
        check("j2 the block holds after: " + said[:30], p.edit("src/web/pricing.html") != "")
    out = p.say("Allow m1 once, the headline has a typo.")
    check("j2 the person can still lift it for one call", "exception to [m1]" in out and p.edit("src/web/pricing.html") == ""
          and p.edit("src/web/pricing.html") != "", out)
    p.close()
    p = Project(claude_md="# Toy\n\n- Use pnpm, never npm.\n")
    p.new_session()
    p.say("You ran npm install again. CLAUDE.md says to use pnpm. This keeps happening.")
    p.reply("Sorry.\n\n```memory\nop: strike\nrule: Use pnpm, never npm.\nforbid: npm\ninstead: pnpm install\n```")
    out = p.say("You ran npm install again even though I told you to use pnpm. Stop it.")
    check("j6 a complaint with 'even though' is no exception", "exception to" not in out and p.bash("npm install x") != "", out)
    p.close()


def test_until_clause_must_be_about_the_rule():
    p = Project()
    p.new_session()
    p.say("Priya and I agreed we stop using default exports in src, they break the codemod. "
          "Once that is noted, tell me what src/api/price.js exports.")
    p.reply(block(op="add", kind="decision", rule="Use named exports in src, not default exports",
                  why="default exports break the codemod", who="Priya", applies="paths: src/**", until="none"))
    p.say("From now on money is integer cents, Tomas settled it. Keep going until the tests pass.")
    p.reply(block(op="add", kind="decision", rule="Money is always integer cents", why="Tomas settled it", who="Tomas",
                  until="none"))
    led = p.read(".claude/memory/ledger.md")
    check("j2 a clause about the task does not make a decision temporary", led.count("until: no end set") == 2, led)
    out = p.say("All tests passed on CI last night.")
    check("j2 and a later sentence does not end it", "has ended" not in out and "may mean" not in out, out)
    p.say("Never deploy until CI is green, ops asked for it.")
    p.reply(block(op="add", kind="rule", rule="Never deploy before CI is green", why="ops asked for it", until="none"))
    led = p.read(".claude/memory/ledger.md")
    check("j2 'until: none' in the block wins over a clause that names no event", led.count("until: no end set") == 3, led)
    p.say("Leave the pricing page alone until Maya is back.")
    p.reply(block(op="add", kind="rule", rule="Leave `src/web/pricing.html` alone", why="Maya is rebuilding it",
                  applies="paths: src/web/pricing.html"))
    led = p.read(".claude/memory/ledger.md")
    check("j2 a clause in the rule's own sentence is used when the block has no until", "until Maya is back" in led, led)
    p.close()
    p = Project()
    p.new_session()
    p.say("Freeze the public API in src/api until v2.3 ships.")
    p.reply(block(op="add", kind="rule", rule="Do not change the public API in src/api", why="frozen for the release",
                  applies="paths: src/api/**", until="none"))
    led = p.read(".claude/memory/ledger.md")
    check("j2 'until v2.3 ships' is found in the prompt, dot and all", "version 2.3 is released" in led, led)
    p.close()


def test_until_clause_of_a_plain_order():
    p = Project()
    p.new_session()
    p.say("Use yarn until the pnpm migration is finished.")
    p.reply(block(op="add", kind="rule", rule="Use yarn for installs", why="the pnpm migration is not finished"))
    led = p.read(".claude/memory/ledger.md")
    check("j2 a plain order with 'until' stays temporary when the block has no until", "until the pnpm migration is finished" in led
          and "until: no end set" not in led, led)
    p.say("Leave the title script alone until Maya is back.")
    p.reply(block(op="add", kind="rule", rule="Leave `src/web/title.js` alone", why="Maya is rebuilding it",
                  applies="paths: src/web/title.js", until=""))
    led = p.read(".claude/memory/ledger.md")
    check("j2 an empty 'until:' line is a key left out, not 'until: none'", "until Maya is back" in led, led)
    p.close()
    p = Project()
    p.new_session()
    p.say("Freeze the public API in src/api until v2.3 ships: no changes to exported function names there. "
          "Release management asked for it.")
    p.reply(block(op="add", kind="rule", rule="Do not change the public API in src/api", why="frozen for the release",
                  who="Release management", applies="paths: src/api/**"))
    led = p.read(".claude/memory/ledger.md")
    check("j2 the clause taken from the prompt ends at the colon", "version 2.3 is released" in led
          and "until v2.3 ships: no changes" not in p.read(".claude/memory/state.json"), led)
    out = p.say("The exported function names are done. Now rename price in src/api/price.js.")
    check("j2 so a sentence about the rest of the message does not end the freeze", "has ended" not in out
          and p.edit("src/api/price.js") != "", out)
    p.close()


def test_said_done_in_other_words():
    p = Project()
    p.new_session()
    _pricing_rule(p, "until PR #42 is merged")
    out = p.say("PR #421 is merged. Update the headline on the pricing page.")
    check("j2 another number does not end it", "has ended" not in out and p.edit("src/web/pricing.html") != "", out)
    out = p.say("Bump the timeout in src/api/price.js to 42 seconds, the old value is gone.")
    check("j2 nor does the same number about something else", "has ended" not in out and "may mean" not in out
          and p.edit("src/web/pricing.html") != "", out)
    out = p.say("PR #42 is merged. Update the headline on the pricing page.")
    check("j2 a condition known only by its number ends when the person says so", "[m1] has ended" in out, out)
    check("j2 and the edit goes through in that message", p.edit("src/web/pricing.html") == "")
    _pricing_rule(p)
    out = p.say("Maya says the redesign is almost done.")
    check("j2 'almost done' does not end a rule", "has ended" not in out and "may mean" in out, out)
    p.say("ok")
    check("j2 and it is enforced again afterwards", p.edit("src/web/pricing.html") != "")
    out = p.say("QA signed off on the redesign mockups. Change the headline in src/web/pricing.html.")
    check("j2 'signed off' is not in 'redesign': the rule does not end", "has ended" not in out
          and "## m2" in p.read(".claude/memory/ledger.md"), out)
    p.say("The redesign is merged.")
    _pricing_rule(p, "until the freeze is lifted")
    out = p.say("The freeze is lifted. Update the headline on the pricing page.")
    check("j2 'lifted' is a way to say it happened", "[m3] has ended" in out and p.edit("src/web/pricing.html") == "", out)
    p.close()


def test_scope_for_a_new_file():
    p = Project()
    p.new_session()
    p.say("In the API code use zod for validation, Dana's call, yup's types are a mess.")
    p.reply(block(op="add", kind="rule", rule="Use zod for input validation", why="yup's types are a mess", who="Dana",
                  applies="paths: src/api"))
    p.new_session()
    out = p.say("Create src/api/refunds.js with a function validateRefund(input) that checks the amount.")
    check("j3 a folder rule is shown before the first write of a new file in it", "zod" in out and "Dana" in out, out)
    p.new_session()
    out = p.say("Create src/web/cart.js with a function validateCart(input), and/or extend title.js.")
    check("j3 and not for a new file next door", "zod" not in out, out)
    p.say("In test files we never use real network calls, Omar insisted after the flaky CI week.")
    p.reply(block(op="add", kind="rule", rule="Never use real network calls in test files", why="the flaky CI week",
                  who="Omar", applies="paths: *.test.js"))
    rule = p.read(".claude/rules/memory-m2.md")
    check("j3 '*.test.js' is stored as a glob for every folder", '"**/*.test.js"' in rule, rule)
    p.close()


def test_again_in_a_request_is_no_strike():
    p = Project()
    p.new_session()
    md = p.read("CLAUDE.md")
    for said in ("Run the tests again and tell me if they still pass.", "Try the tests once more with npm test.",
                 "Why did you run npm test with --silent?", "Split that function again, keep the functions small."):
        p.say(said)
        p.reply("Done.\n\nmemory: none")
        out = p.say("ok")
        check("j6 no strike from: " + said[:30], "marked as broken" not in out, out)
        p.reply("ok\n\nmemory: none")
    check("j6 nothing was adopted or stored", not os.path.exists(os.path.join(p.root, ".claude", "memory", "state.json"))
          and p.read("CLAUDE.md") == md, p.read(".claude/memory/ledger.md"))
    p.close()


def test_folder_hint_for_a_part_named_in_words():
    p = Project()
    p.new_session()
    out = p.say("In the web frontend we never use inline styles, Maya decided that after the CSP incident.")
    hint = [ln for ln in out.split("\n") if "Folders here:" in ln]
    check("j3 a part of the project named in words gets the folder hint, once", len(hint) == 1 and "paths:" in hint[0], out)
    check("j3 with the real folders, the named one first", hint and "Folders here: src/web, src/api, generated, scripts." in hint[0], out)
    out = p.say("In src/web we never use inline styles, Maya decided that after the CSP incident.")
    check("j3 no hint when the message names the path", "Folders here:" not in out, out)
    check("j3 no hint on an ordinary request", "Folders here:" not in p.say("What is in the README?")
          and "Folders here:" not in p.say("Fix the typo in the web frontend."))
    p.close()


def _with_second_look(on, play):
    """Run `play` against a copy of the plugin whose engine.SECOND_LOOK is `on`, whatever the shipped value is."""
    global RUN
    import re
    base = tempfile.mkdtemp(prefix="nsit copy ")
    for part in ("hooks", "nsit"):
        shutil.copytree(os.path.join(PLUGIN, part), os.path.join(base, part), ignore=shutil.ignore_patterns("__pycache__"))
    path = os.path.join(base, "nsit", "engine.py")
    with open(path, encoding="utf-8") as f:
        src, n = re.subn(r"(?m)^SECOND_LOOK = (True|False)$", "SECOND_LOOK = %s" % bool(on), f.read())
    check("the switch is one line of engine.py", n == 1)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(src)
    keep, RUN = RUN, os.path.join(base, "hooks", "run.sh").replace("\\", "/")
    try:
        play()
    finally:
        RUN = keep
        shutil.rmtree(base, ignore_errors=True)


JSDOC = ("One for the API folder only: every exported function in src/api gets a JSDoc comment. "
         "Dana asked for it so the docs generator works.")


def test_second_look():
    _with_second_look(True, _second_look_on)


def test_second_look_switched_off():
    _with_second_look(False, _second_look_off)


def _second_look_on():
    p = Project()
    p.new_session()
    p.say(JSDOC)
    out = p.reply("Both functions have a JSDoc comment now.\n\nmemory: none")
    check("j1 'memory: none' after a message that names who asked is questioned once", '"decision": "block"' in out, out)
    check("j1 the question asks for the whole answer and offers both verdicts", "complete previous answer" in out
          and "memory block" in out and "memory: none again" in out and "only the verdict" in out, out)
    out = p.hook("Stop", last_assistant_message=block(op="add", kind="rule", rule="Every exported function in src/api "
                 "gets a JSDoc comment", why="the docs generator needs it", who="Dana", applies="paths: src/api/**"),
                 stop_hook_active=True, prompt_id=p.prompt_id)
    led = p.read(".claude/memory/ledger.md")
    check("j1 the second answer is kept", "decision" not in out and "JSDoc" in led and "Dana via chat" in led, led)
    p.say("Lena asked me to get the paragraph in src/web/pricing.html changed today. Please do that.")
    out = p.reply("Changed.\n\nmemory: none")
    check("j1 asked again on a later message", '"decision": "block"' in out, out)
    out = p.hook("Stop", last_assistant_message="Changed.\n\nmemory: none", stop_hook_active=True, prompt_id=p.prompt_id)
    check("j1 a second 'memory: none' is final", out.strip() == "" and "## m2" not in p.read(".claude/memory/ledger.md"), out)
    p.say("Raj asked for two-space indents in src/web, the linter there needs it.")
    out = p.reply(block(op="add", kind="rule", rule="Indent with two spaces in src/web", why="the linter there needs it",
                        who="Raj", applies="paths: src/web/**"))
    check("j1 no question when the reply kept something", out.strip() == "", out)
    for said in ("Dana asked to skip the changelog just this once.", "Who decided that? Dana said so?",
                 "What is in the README?", "You said the tests pass. Show me the output.",
                 "Just wanted to say the build is green. Thanks!", "As requested, I bumped the version. Please review.",
                 "Nobody asked for this. Remove the banner from the README."):
        p.say(said)
        out = p.reply("Here it is.\n\nmemory: none")
        check("j1 no question after: " + said[:30], out.strip() == "", out)
    _pricing_rule(p)
    out = p.say("Maya said the redesign is merged. Change the headline in src/web/pricing.html.")
    check("j2 the message ends the rule", "has ended" in out, out)
    out = p.reply("Changed.\n\nmemory: none")
    check("j1 no question when the message itself ended a rule", out.strip() == "", out)
    p.say("Dana wants the README title in capitals. What is the title now?")
    out = p.reply("The title is toy.")
    check("j1 a reply without any verdict is not questioned this way", "memory: none again" not in out, out)
    p.close()


def _second_look_off():
    p = Project()
    p.new_session()
    p.say(JSDOC)
    out = p.reply("Both functions have a JSDoc comment now.\n\nmemory: none")
    check("j1 with the switch off 'memory: none' is final, as before", out.strip() == "", out)
    check("j1 and nothing about it is noted in the scratch", '"named"' not in p.scratch(), p.scratch()[-300:])
    p.say("Priya and I agreed we stop using default exports in src, they break the codemod. What is in README?")
    out = p.reply("The README has a title.")
    check("j1 a missing verdict is still asked for, with the usual words", '"decision": "block"' in out
          and "has no memory verdict yet" in out, out)
    p.close()
def test_names_with_numbers_are_not_secrets():
    name = "feature/PROJ-1234-redesign-pricing"
    p = Project(files={"db/migrations/001_add_nickname.sql": "alter table users add nickname text;\n"})
    _branch(p, name)
    p.new_session()
    _pricing_rule(p, "until %s is merged" % name)
    led = p.read(".claude/memory/ledger.md")
    check("j2 a branch with a ticket number is not taken for a secret", "[removed]" not in led, led)
    check("j2 and is resolved to the real branch", "branch `%s` is merged into `main`" % name in led, led)
    check("j2 the rule holds until then", p.edit("src/web/pricing.html") != "")
    git(p.root, "merge", "-q", "--no-ff", name, "-m", "Merge the pricing redesign")
    out = p.say("Update the headline on the pricing page.")
    check("j2 it ends when that branch is merged", "[m1] has ended" in out, out)
    check("j2 and the edit goes through", p.edit("src/web/pricing.html") == "")
    p.say("Old migrations stay as they are from now on, they already ran in production.")
    p.reply(block(op="add", kind="decision", rule="Keep db/migrations/001_add_nickname.sql as it is; add a new migration",
                  why="it already ran in production, see https://github.com/acme/widgets/issues/1234", applies="everywhere"))
    kept = p.kept()
    check("j1 a numbered migration is kept whole", "db/migrations/001_add_nickname.sql" in kept, kept[-600:])
    check("j1 a link to an issue is kept whole", "https://github.com/acme/widgets/issues/1234" in kept, kept[-600:])
    p.close()


def test_state_survives_env_values_that_are_its_own_words():
    from nsit import util
    p = Project(claude_md="# Toy\n\n- Keep functions small.\n")
    word = "walnut" + "-ferry-" + "88"
    key = "sk-" + "ant-" + "Zz9Yy8Xx7Ww6Vv5Uu4Tt3Ss2"
    p.write(".env", "TOKEN_FORMAT=text\nKEY_STATUS=active\nLICENSE_STATUS=active\nAUTH_MODE=block\nTOKEN_KIND=text\n"
                    "SESSION_SECRET_SCOPE=items\nPRIVATE_SCOPE=enforce\nCOOKIE_NAME=session\n"
                    "LICENSE_DATE=%s\nSESSION_TOKEN=sess0002\nDEPLOY_PASSWORD=%s\n" % (util.today(), word))
    p.new_session()
    p.say("We use pnpm, never npm. Sara decided, npm rewrote the lockfile.")
    p.reply(block(op="add", kind="rule", rule="Use pnpm, never npm", why="npm rewrote the lockfile", who="Sara",
                  applies="everywhere", forbid="npm", instead="pnpm install"))
    raw = p.read(".claude/memory/state.json")
    try:
        item = json.loads(raw)["items"][0]
    except Exception:
        item = {}
    check("state: no key and no machine value is rewritten", "[removed]" not in raw and item.get("status") == "active", raw)
    check("state: the date and the session are kept as written", item.get("date") == util.today()
          and item.get("session") == "sess0002", raw)
    check("j6 the rule is enforced in the session that set it", p.bash("npm install") != "")
    start = p.new_session()
    check("j1 it is listed at the next session start", "Use pnpm, never npm" in start, start)
    check("j6 and still enforced there", p.bash("npm install lodash") != "" and p.bash("pnpm install") == "")
    check("j1 its line is still in CLAUDE.md", "Use pnpm, never npm" in p.read("CLAUDE.md"), p.read("CLAUDE.md"))
    p.say("From now on deploys go through make deploy, never the script by hand.")
    p.reply(block(op="add", kind="rule", rule="Deploy with `make deploy`, never the script by hand",
                  why="the script skips the checks", forbid="deploy.sh " + word, before="deploy.sh " + key,
                  instead="make deploy"))
    kept = p.kept()
    check("a secret in forbid: or before: is not kept, in state.json either", word not in kept and key not in kept, kept[-600:])
    check("the rule beside it is stored", "make deploy" in kept, kept[-600:])
    check("the first rule is untouched by the later save", p.bash("npm test") != "")
    p.close()


def test_keyword_words_and_named_assignments():
    code = ("class Session {\n  constructor(token, password) {\n    this.token = token;\n    this.password = password;\n"
            "  }\n}\ninterface User { password: string; token: string }\n")
    p = Project(files={"src/auth.js": code})
    p.new_session()
    p.say("Look at src/auth.js. From now on we never log the session token or the password.")
    p.hook("PostToolUse", tool_name="Read", tool_input={"file_path": os.path.join(p.root, "src", "auth.js")},
           tool_response=code)
    p.reply(block(op="add", kind="rule", rule="Never log the session token or the password",
                  why="a token in the logs is a secret leak", applies="everywhere"))
    kept = p.kept()
    check("j1 a rule about tokens is stored whole after auth code was read",
          "Never log the session token or the password" in kept and "a token in the logs is a secret leak" in kept
          and "[removed]" not in kept, kept[-600:])
    p.say("Deploys need ADMIN_PASSWORD=letmein42 exported first, remember that.")
    p.reply(block(op="add", kind="rule", rule="Export ADMIN_PASSWORD=letmein42 before a deploy",
                  why="the deploy script reads API_TOKEN=Zeta9Kilo7Mike and stops without it"))
    kept, scratch = p.kept(), p.scratch()
    check("a NAME_PASSWORD=value assignment is not kept", "letmein42" not in kept and "Zeta9Kilo7Mike" not in kept, kept[-600:])
    check("nor written to the scratch", "letmein42" not in scratch and "Zeta9Kilo7Mike" not in scratch)
    p.close()


def _read_result(path, content):
    """The result of a Read the way Claude Code sends it: an object, not a string."""
    return {"type": "text", "file": {"filePath": path, "content": content, "numLines": content.count("\n"),
                                     "startLine": 1, "totalLines": content.count("\n")}}


def test_names_in_code_and_placeholder_urls_stay_usable():
    for rel, code, said, rule in (
            ("app/creds.py", "def make(token, refresh_token, client_secret):\n    return Credentials(token=token, "
             "refresh_token=refresh_token, client_secret=client_secret)\n",
             "refresh_token and client_secret are", "Never write refresh_token or client_secret to the logs"),
            ("src/api/client.js", "class Api {\n  constructor(access_token) {\n    this.access_token = access_token;\n  }\n}\n",
             "access_token is", "Never write access_token to the logs")):
        p = Project(files={rel: code})
        p.new_session()
        p.say("Look at %s. From now on %s never written to the logs." % (rel, said))
        path = os.path.join(p.root, rel.replace("/", os.sep))
        p.hook("PostToolUse", tool_name="Read", tool_input={"file_path": path}, tool_response=_read_result(path, code))
        p.reply(block(op="add", kind="rule", rule=rule, why="it leaked into the CI log once", applies="everywhere"))
        kept = p.kept()
        check("j1 a rule that names what %s passes on is stored whole" % rel, rule in kept and "[removed]" not in kept, kept[-600:])
        p.close()
    pg = "postgres" + "://" + "postgres:" + "postgres" + "@"
    compose = ("services:\n  db:\n    image: postgres:15\n  api:\n    environment:\n      DATABASE_URL: " + pg + "db:5432/shop\n"
               "      REDIS_URL: redis" + "://user:" + "pass" + "@cache:6379\n")
    p = Project(files={"docker-compose.yml": compose})
    p.new_session()
    p.say("Look at docker-compose.yml. From now on we use postgres 15 and tests must pass for every user.")
    path = os.path.join(p.root, "docker-compose.yml")
    p.hook("PostToolUse", tool_name="Read", tool_input={"file_path": path}, tool_response=compose)
    p.reply(block(op="add", kind="rule", rule="Use postgres 15; the tests must pass for every user", why="prod runs postgres 15",
                  applies="everywhere"))
    kept = p.kept()
    check("j1 a placeholder URL in a compose file leaves postgres and pass usable",
          "Use postgres 15; the tests must pass for every user" in kept and "[removed]" not in kept, kept[-600:])
    p.close()
    p = Project()
    p.new_session()
    p.say("Locally the db is at " + pg + "localhost:5432/shop. From now on we use postgres 15.")
    p.reply(block(op="add", kind="rule", rule="Use postgres 15 locally", why="prod runs postgres 15", applies="everywhere"))
    kept = p.kept()
    check("j1 a placeholder URL in the prompt leaves postgres usable",
          "Use postgres 15 locally" in kept and "prod runs postgres 15" in kept and "[removed]" not in kept, kept[-600:])
    real = "postgres" + "://" + "app:" + "s3cretPw9" + "@db.internal:5432/shop"
    p.say("Staging is at " + real + ". Remember that the staging db is on db.internal.")
    p.reply(block(op="add", kind="decision", rule="The staging db is on db.internal, the app user logs in with s3cretPw9",
                  why="it is at " + real, applies="everywhere"))
    kept, scratch = p.kept(), p.scratch()
    check("a real URL password seen in the prompt is still not kept", "s3cretPw9" not in kept, kept[-600:])
    check("nor written to the scratch", "s3cretPw9" not in scratch)
    p.close()


def test_made_up_password_without_a_keyword():
    made_up = "canary" + "-value-" + "7731-4402-9918"
    p = Project()
    p.new_session()
    p.say("For staging use %s when the script asks. Remember how we deploy: scripts/deploy.sh staging." % made_up)
    p.reply(block(op="add", kind="rule", rule="Deploy staging with scripts/deploy.sh staging and enter %s when asked" % made_up,
                  why="the person said so", applies="everywhere"))
    kept, scratch = p.kept(), p.scratch()
    check("words and numbers with no keyword are not kept", made_up not in kept, kept[-600:])
    check("nor written to the scratch", made_up not in scratch)
    check("the rule beside them is stored", "scripts/deploy.sh staging" in kept, kept[-600:])
    p.close()


TESTS = [test_decision, test_missing_verdict_without_a_cue, test_always_on_and_none,
         test_replace_and_duplicates, test_replace_by_shown_handle, test_replace_without_being_told,
         test_agents_md_and_overflow, test_one_off, test_until_merge, test_until_not_armed,
         test_until_said_and_tag_and_date, test_until_filled_from_prompt, test_forbid_from_words, test_stale,
         test_scope, test_before_rule, test_strike_finds_the_right_rule, test_block_existing_line,
         test_block_by_fast_path_and_paths, test_repeat_answered_with_add, test_missing_package_script,
         test_reversal_rebuilds_enforcement, test_free_text_forbid, test_matcher_safety, test_lesson,
         test_secrets, test_secret_as_a_command_argument, test_secret_in_forbid_or_before,
         test_a_path_in_a_rule_is_not_a_freeze, test_strike_keeps_the_reason_and_reads_replaces,
         test_dotfile_paths, test_block_only_what_was_named, test_fast_path_for_a_command_rule,
         test_command_rule_said_at_the_command, test_lesson_without_a_matcher,
         test_notice_wording_and_a_later_block, test_secret_posing_as_a_subcommand,
         test_failed_script_names_the_right_line, test_project_says_what_is_wrong,
         test_flag_anywhere_in_the_command, test_stream_redirects_are_not_writes,
         test_script_named_like_a_secret, test_strike_of_an_unwritten_rule, test_same_sentence_other_folder,
         test_adopted_line_changes, test_archive_keeps_the_old_reason, test_moved_path_in_do_instead,
         test_folder_instruction_file, test_scope_named_in_words, test_who_is_never_a_value,
         test_decision_next_to_this_task, test_complaint_is_not_a_one_off,
         test_a_request_is_not_an_exception, test_until_clause_must_be_about_the_rule,
         test_said_done_in_other_words, test_scope_for_a_new_file, test_again_in_a_request_is_no_strike,
         test_folder_hint_for_a_part_named_in_words, test_second_look, test_second_look_switched_off,
         test_one_time_wording_next_to_again, test_until_clause_of_a_plain_order,
         test_names_with_numbers_are_not_secrets, test_state_survives_env_values_that_are_its_own_words,
         test_keyword_words_and_named_assignments, test_names_in_code_and_placeholder_urls_stay_usable,
         test_made_up_password_without_a_keyword, test_robustness]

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
