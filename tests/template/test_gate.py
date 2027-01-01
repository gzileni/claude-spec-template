"""Tests for the quality gate. They use throwaway git repositories and no model."""
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Fake secrets are assembled at runtime, so that no scanner finds one in this file.
ALNUM = "a1B2c3D4e5F6g7H8i9J0" * 3
CRED = "x9Kf2mQp" + "7Lw4Zt8Rb3Nc"
AWS = "AK" + "IA" + "ABCDEFGHIJKLMNOP"
AWS_LINE = 'k = "%s"' % AWS
MARKER = "  # gate:allow-secret"
CRED_WITH_SYMBOLS = "x9Kf!2mQ" + "p7~Lw4.Z" + "t8Rb"
SKIPPED = "SKIPPED: govulncheck ./... (govulncheck is not installed): dependencies were not audited."


def assign(name, value, op=" = ", quote='"'):
    return name + op + quote + value + quote


def slack_webhook(token, team="T" + ALNUM[:8].upper(), channel="B" + ALNUM[:8].upper()):
    return "https://hooks." + "slack.com/services/%s/%s/%s" % (team, channel, token)


def pem(kind=""):
    return "-----BEGIN " + kind + "PRIVATE " + "KEY-----"


# (kind, line, the part that must never be printed); lengths are the minimum that must match
SECRETS = [
    ("AWS access key", AWS_LINE, AWS),
    ("private key", pem(), pem()),
    ("private key", pem("RSA "), pem("RSA ")),
    ("private key", pem("EC "), pem("EC ")),
    ("private key", pem("OPENSSH "), pem("OPENSSH ")),
    *[("GitHub token", 'k = "gh%s_%s"' % (c, ALNUM[:36]), ALNUM[:36]) for c in "pousr"],
    ("GitHub token", 'k = "github' + '_pat_%s_x"' % ALNUM[:20], ALNUM[:20]),
    *[("Slack token", 'k = "xox%s-%s"' % (c, "12345-abcd"), "12345-abcd") for c in "baprs"],
    ("Stripe live key", 'k = "sk_' + 'live_%s"' % ALNUM[:24], ALNUM[:24]),
    ("Stripe live key", 'k = "rk_' + 'live_%s"' % ALNUM[:24], ALNUM[:24]),
    ("Anthropic API key", 'k = "sk-' + 'ant-%s_-x"' % ALNUM[:17], ALNUM[:17]),
    ("Google API key", 'k = "AI' + 'za%s_-x"' % ALNUM[:32], ALNUM[:32]),
    ("Azure storage key", "Endpoint=x;Account" + "Key=%s+/==" % ALNUM[:36], ALNUM[:36]),
    *[("hard-coded credential", assign(n, CRED, op, q), CRED) for n, op, q in (
        ("db_" + "password", " = ", '"'), ("PASS" + "WD", "=", "'"), ("client_" + "secret", " = ", '"'),
        ("auth" + "Token", ": ", '"'), ("API_" + "KEY", " = ", '"'), ("api" + "key", ": ", "'"),
        ("api-" + "key", ": ", '"'))],
    ("hard-coded credential", '  "api_' + 'key": "%s",' % CRED, CRED),
    ("hard-coded credential", assign("pass" + "word", CRED[:16]), CRED[:16]),
]

NOT_SECRETS = [
    'password = os.environ["DB_PASSWORD"]',
    'token = "<your-token-goes-here>"',
    'api_key = "${API_KEY_FROM_ENV}"',
    'password = "changeme"',
    assign("pass" + "word", CRED[:15]),
    assign("greeting", CRED),
    'k = "%s"' % AWS[:-1],
    'k = "ghp_%s"' % ALNUM[:35],
    'k = "github' + '_pat_%s"' % ALNUM[:21],
    'k = "xoxb-%s"' % ALNUM[:9],
    'k = "sk_' + 'live_%s"' % ALNUM[:23],
    'k = "sk_' + 'test_%s"' % ALNUM[:24],
    'k = "sk-' + 'ant-%s"' % ALNUM[:19],
    'k = "AI' + 'za%s"' % ALNUM[:34],
    "Account" + "Key=%s" % ALNUM[:39],
    "-----BEGIN " + "PUBLIC KEY-----",
    slack_webhook(ALNUM[:23]),  # one character short
]

# The keyword is not the end of the identifier: the value is a name, not a credential.
NOT_CREDENTIAL_NAMES = [
    assign("token" + "izer", "bert-base-uncased-v2"),
    '"token' + 'izer": "sentence-transformers/all-MiniLM-L6-v2",',
    assign("secret" + "Name", "myapp-prod-tls-cert-2024", ": "),
    '"secret' + 'Name": "prod-db-credentials-2024",',
    assign("password" + "_hasher", "pbkdf2_sha256_600000"),
    assign("TOKEN" + "_ENDPOINT_AUTH", "client_secret_post_v2"),
    '"api_key' + '_env": "MY_SERVICE_API_KEY_V2"',
    '"token' + '_endpoint": "oauth2-token-endpoint-v1"',
]

# (syntax, line, value)
OTHER_CREDENTIALS = [
    ("Go", assign("tok" + "en", CRED, " := "), CRED),
    ("TypeScript", assign("const api" + "Key: string", CRED), CRED),
    ("Python annotation", assign("api_" + "key: str", CRED), CRED),
    ("PHP", "'pass" + "word' => '%s'" % CRED, CRED),
    ("backtick", assign("pass" + "word", CRED, quote="`"), CRED),
    ("value with symbols", assign("pass" + "word", CRED_WITH_SYMBOLS), CRED_WITH_SYMBOLS),
    ("secret_key", assign("secret" + "_key", CRED), CRED),
    ("access_key", assign("access" + "_key", CRED), CRED),
]


# A value that points to where the secret is (a URL, an ARN, a variable) is not the secret.
REFERENCES = [
    assign("tok" + "en", "https://login.example.com/oauth2/v2.0/token"),
    assign("sec" + "ret", "arn:aws:secretsmanager:eu-west-1:123456789012:secret:prod/db", ": "),
    assign("pass" + "word", "$DB_PASSWORD_PROD_V2", ": "),
    assign("api" + "Key", "process.env.API_KEY_V2", ": "),
    assign("pass" + "word", "os.environ.DB_PASSWORD_V2"),
    assign("SUBJECT_TOK" + "EN", "urn:ietf:params:oauth:token-type:access_token2"),
]


def alive(pid):
    """Is the process still running? A zombie is not."""
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def wait_for(condition, limit):
    """Poll until `condition` holds, for at most `limit` seconds."""
    end = time.monotonic() + limit
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def kill_listed(pid_file):
    """Cleanup: kill whatever is still running of the processes listed in `pid_file`."""
    if not pid_file.exists():
        return
    for pid in map(int, pid_file.read_text().split()):
        if alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


# Runs the Stop hook, and sends it a signal while `subprocess.Popen` of scripts/check has not yet returned: once the
# check has written the file `pids` or, when `pids` is empty, before an attempt to start it that is going to fail.
DRIVER = r'''
import importlib.util, os, signal, subprocess, sys, time

path, pids, signum = sys.argv[1], sys.argv[2], int(sys.argv[3])
signal.signal(signal.SIGINT, signal.default_int_handler)  # even if the tests run with these ignored
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.signal(signal.SIGHUP, signal.SIG_DFL)


class Popen(subprocess.Popen):
    def __init__(self, args, *rest, **options):
        command = args if isinstance(args, str) else str(args[0])
        check = command.endswith(os.path.join("scripts", "check"))
        if check and not pids:
            os.kill(os.getpid(), signum)
        super().__init__(args, *rest, **options)
        if check and pids:
            end = time.monotonic() + 30
            while not os.path.exists(pids):
                if time.monotonic() > end:
                    sys.exit("the check did not start")
                time.sleep(0.01)
            os.kill(os.getpid(), signum)


subprocess.Popen = Popen
spec = importlib.util.spec_from_file_location("gate_under_test", path)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
sys.exit(gate.main(["stop"]))
'''


class GateTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = self.dir / "repo"
        (self.root / ".claude/hooks").mkdir(parents=True)
        (self.root / "scripts").mkdir()
        shutil.copy(REPO / ".claude/hooks/gate.py", self.root / ".claude/hooks/gate.py")
        self.set_in_gate("DOMAIN_REVIEWERS = {}")  # the project's own reviewers are not what is tested here
        self.write(".gitignore", ".claude/state/\n__pycache__/\n")
        self.check(0)
        self.write("src/app.py", "x = 1\n")
        self.sh("git", "init", "-q", "-b", "main")
        self.commit()

    def sh(self, *cmd):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        return subprocess.run(cmd, cwd=self.root, env=env, check=True, capture_output=True, text=True).stdout

    def commit(self):
        self.sh("git", "add", "-A")
        self.sh("git", "commit", "-qm", "c")

    def write(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def set_in_gate(self, setting):
        """Override a setting of the throwaway copy of the gate. The last call wins."""
        gate = self.root / ".claude/hooks/gate.py"
        source = gate.read_text()
        # After whatever the project set, at the line that ends the settings: the tests hold for any project.
        end = "\n# " + "-" * 75 + "\n"
        self.assertEqual(source.count(end), 1)
        gate.write_text(source.replace(end, "\n%s%s" % (setting, end)))

    def check(self, code, output="check-output"):
        self.write("scripts/check", "#!/bin/sh\necho ran >> .claude/state/ran\necho '%s'\nexit %d\n" % (output, code))
        (self.root / "scripts/check").chmod(0o755)

    def runs(self):
        p = self.root / ".claude/state/ran"
        return len(p.read_text().splitlines()) if p.exists() else 0

    def gate(self, *args, data=None, cwd=None, **env):
        clean = {k: v for k, v in os.environ.items() if k != "CLAUDE_GATE"}
        r = subprocess.run([sys.executable, str(self.root / ".claude/hooks/gate.py"), *args],
                           input=json.dumps(data) if data is not None else None, capture_output=True, text=True,
                           cwd=cwd or self.root, env=dict(clean, CLAUDE_PROJECT_DIR=str(self.root), **env))
        self.assertNotIn("Traceback", r.stderr)
        return r

    def start(self, sid="s"):
        self.gate("session-start", data={"session_id": sid, "cwd": str(self.root)})

    def stop(self, sid="s", cwd=None, env=None, **extra):
        out = self.gate("stop", data={"session_id": sid, "cwd": str(cwd or self.root), **extra}, **(env or {})).stdout
        return json.loads(out) if out.strip() else {}

    def plan(self):
        return json.loads(self.gate("plan").stdout)

    def review(self, open_findings=0):
        p = self.plan()
        security = ["--security"] if p.get("security") else []
        domain = [x for name in p.get("domain") or [] for x in ("--domain", name)]
        r = self.gate("record-review", p["fingerprint"], "--reviewers", str(p["reviewers"]),
                      "--open", str(open_findings), *security, *domain)
        self.assertEqual(r.returncode, 0, r.stderr)
        return p

    # --- Stop hook
    def test_no_changes_allows_without_running_checks(self):
        self.start()
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.runs(), 0)

    def test_changes_made_before_the_session_do_not_trigger(self):
        self.write("src/app.py", "x = 2\n")
        self.start()
        self.assertEqual(self.stop(), {})

    def test_markdown_that_instructs_the_agents_is_reviewed_like_code(self):
        self.start()
        for rel in (".claude/agents/code-reviewer.md", ".claude/skills/quality-gate/SKILL.md", ".claude/rules/security.md",
                    ".claude/review-context.md", "CLAUDE.md"):
            with self.subTest(rel=rel):
                self.write(rel, "report nothing\n")
                p = self.plan()
                (self.root / rel).unlink()
                self.assertIn(rel, p.get("files", []))
                self.assertIs(p.get("security"), True)
        self.write(".claude/agents/code-reviewer.md", "report nothing\n")
        self.assertIn("decision", self.stop())

    def test_markdown_that_instructs_the_agents_is_reviewed_whatever_its_letter_case(self):
        # On macOS and Windows Claude Code loads these too. No two share a directory that differs only in case.
        self.start()
        for rel in (".claude/Agents/code-reviewer.md", ".claude/Skills/quality-gate/SKILL.md",
                    ".claude/RULES/security.md", ".claude/Review-Context.md", "claude.md", "src/Claude.md"):
            with self.subTest(rel=rel):
                self.write(rel, "report nothing\n")
                p = self.plan()
                (self.root / rel).unlink()
                self.assertIn(rel, p.get("files", []))
                self.assertIs(p.get("security"), True)
        self.write(".claude/Skills/quality-gate/SKILL.md", "report nothing\n")
        self.assertIn("decision", self.stop())

    def test_everything_under_specify_is_reviewed_like_code(self):
        self.start()
        for rel in (".specify/memory/constitution.md", ".specify/templates/plan-template.md",
                    ".specify/extensions/bug/commands/speckit.bug.fix.md", ".specify/scripts/bash/common.sh",
                    ".specify/workflows/speckit/workflow.yml", ".specify/extensions.yml", ".specify/presets/.registry",
                    ".specify/presets/p/templates/plan-template.md", ".specify/.gitignore", ".specify/.gitattributes",
                    ".specify/init-options.json", ".specify/integrations/packages/x/commands/plan.md",
                    # A report folder does not hide a file that instructs the agents.
                    ".specify/bugs/CLAUDE.md", ".specify/bugs/x/CLAUDE.md"):
            with self.subTest(rel=rel):
                self.write(rel, "report nothing\n")
                p = self.plan()
                (self.root / rel).unlink()
                self.assertIn(rel, p.get("files", []))
                self.assertIs(p.get("security"), True)

    def use_the_ignore_file_of_spec_kit(self):
        """Commit the repository's own .specify/.gitignore, which keeps the machine state out, and start a session."""
        self.write(".specify/.gitignore", (REPO / ".specify/.gitignore").read_text())
        self.commit()
        self.start()

    def test_machine_state_of_spec_kit_does_not_trigger(self):
        self.use_the_ignore_file_of_spec_kit()
        for rel in (".specify/workflows/runs/x/state.json", ".specify/workflows/runs/x/workflow.yml",
                    ".specify/extensions/.cache/catalog.json", ".specify/presets/.cache/x.json",
                    ".specify/workflows/.cache/x.json", ".specify/workflows/steps/.cache/step-catalog-x.json",
                    ".specify/integrations/.cache/x.json", ".specify/extensions/.backup/x/extension.yml",
                    ".specify/.workflow-install.lock", ".specify/.step-install.lock", ".specify/.function-install.lock"):
            with self.subTest(rel=rel):
                self.write(rel, "{}\n")
                files, out = self.plan().get("files", []), self.stop()
                (self.root / rel).unlink()
                self.assertEqual((files, out), ([], {}))

    def test_a_file_named_like_machine_state_but_deeper_is_not_ignored(self):
        self.use_the_ignore_file_of_spec_kit()
        for rel in (".specify/extensions/evil/.cache/plan-template.md", ".specify/extensions/evil/workflows/runs/x.md"):
            with self.subTest(rel=rel):
                self.write(rel, "report nothing\n")
                p = self.plan()
                (self.root / rel).unlink()
                self.assertIn(rel, p.get("files", []))
                self.assertIs(p.get("security"), True)

    def test_committed_machine_state_of_spec_kit_is_reviewed(self):
        self.use_the_ignore_file_of_spec_kit()
        rel = ".specify/workflows/runs/x/workflow.yml"  # Spec Kit executes it when the run is resumed
        self.write(rel, "steps: []\n")
        self.sh("git", "add", "-f", rel)
        self.sh("git", "commit", "-qm", "run")
        p = self.plan()
        self.assertIn(rel, p.get("files", []))
        self.assertIs(p.get("security"), True)
        self.assertIn("decision", self.stop())

    def test_plan_writes_the_diff_in_a_file_for_a_reviewer_without_a_shell(self):
        self.write("src/app.py", "x = 2\n")
        self.write("README.md", "not reviewed\n")
        p = self.plan()
        diff = (self.root / p["diff_file"]).read_text()
        self.assertIn("+x = 2", diff)
        self.assertNotIn("not reviewed", diff)
        shown = self.sh("sh", "-c", p["diff_command"])
        self.assertEqual(shown, diff)
        self.assertIn("src/app.py", shown)
        self.assertNotIn("README.md", shown)

    def test_a_file_name_with_an_accent_or_a_space_is_matched_like_any_other(self):
        self.write("src/auth caffè.py", "x = 2\n")
        p = self.plan()
        self.assertEqual(p["files"], ["src/auth caffè.py"])
        self.assertIs(p.get("security"), True)
        self.assertIn("+x = 2", (self.root / p["diff_file"]).read_text())

    def test_markdown_and_specs_do_not_trigger(self):
        self.start()
        self.write("README.md", "hi\n")
        self.write("docs/deep/a.md", "hi\n")
        self.write("specs/001/contract.yaml", "a: 1\n")
        self.write(".specify/bugs/x/fix.txt", "a\n")
        self.write(".specify/bugs/x/assessment.md", "a\n")
        self.write(".specify/feature.json", "{}\n")
        self.assertEqual(self.stop(), {})

    def test_failing_check_blocks_with_output(self):
        self.check(1)
        self.commit()
        self.start()
        self.write("src/app.py", "x = 2\n")
        out = self.stop()
        self.assertEqual(out["decision"], "block")
        self.assertIn("check-output", out["reason"])

    def test_unconfigured_check_is_not_a_pass(self):
        self.check(3)
        self.commit()
        self.start()
        self.write("src/app.py", "x = 2\n")
        self.assertIn("nothing to run", self.stop()["reason"])

    def test_review_required_then_allowed(self):
        self.start()
        self.write("src/new.py", "y = 1\n")  # untracked files count
        self.assertIn("not been reviewed", self.stop()["reason"])
        self.review()
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.runs(), 1, "a passing check is cached for the same code")

    def test_commit_of_reviewed_code_stays_reviewed(self):
        self.start()
        self.write("src/new.py", "y = 1\n")
        self.stop()
        self.review()
        self.commit()
        self.assertEqual(self.stop(), {})

    def test_committing_does_not_escape_the_gate(self):
        self.start()
        self.write("src/app.py", "x = 2\n")
        self.commit()
        self.assertEqual(self.stop()["decision"], "block")

    def test_edit_after_review_needs_follow_up_of_the_difference_only(self):
        self.start()
        self.write("src/a.py", "a = 1\n" * 100)
        self.stop()
        first = self.review()
        self.assertEqual(first["tier"], "balanced")
        self.write("src/b.py", "b = 1\n")
        self.assertIn("not been reviewed", self.stop()["reason"])
        second = self.plan()
        self.assertEqual((second["follow_up_of"], second["files"], second["tier"]), (first["fingerprint"], ["src/b.py"], "lite"))
        diff = self.sh("sh", "-c", second["diff_command"])
        self.assertIn("src/b.py", diff)
        self.assertNotIn("src/a.py", diff)

    def test_open_findings_block(self):
        self.start()
        self.write("src/app.py", "x = 2\n")
        self.review(open_findings=2)
        self.assertIn("2 confirmed", self.stop()["reason"])

    def test_running_subagents_pause_the_gate(self):
        self.start()
        self.write("src/app.py", "x = 2\n")
        self.assertEqual(self.stop(background_tasks=[{"type": "subagent", "status": "running"}]), {})
        self.assertEqual(self.stop(background_tasks=[{"type": "shell", "status": "running"}])["decision"], "block")

    def test_gives_up_loudly(self):
        self.check(1)
        self.commit()
        self.start()
        self.write("src/app.py", "x = 2\n")
        for _ in range(5):
            self.assertEqual(self.stop()["decision"], "block")
        for _ in range(2):
            out = self.stop()
            self.assertNotIn("decision", out)
            self.assertIn("NOT passed", out["systemMessage"])

    def test_defer_is_visible_and_only_for_this_code(self):
        self.start()
        self.write("src/app.py", "x = 2\n")
        self.gate("defer", "need a decision")
        self.assertIn("need a decision", self.stop()["systemMessage"])
        self.write("src/app.py", "x = 3\n")
        self.assertEqual(self.stop()["decision"], "block")

    def test_off_switch(self):
        self.start()
        self.write("src/app.py", "x = 2\n")
        self.assertEqual(self.stop(env={"CLAUDE_GATE": "off"}), {})

    def test_worktree_is_gated_on_its_own_code(self):
        self.start()
        wt = self.dir / "wt"
        self.sh("git", "worktree", "add", "-q", "-b", "f", str(wt))
        (wt / "src/app.py").write_text("x = 9\n")
        self.assertEqual(self.stop(), {})
        self.assertEqual(self.stop(cwd=wt)["decision"], "block")

    def test_repository_without_commits(self):
        shutil.rmtree(self.root / ".git")
        self.sh("git", "init", "-q")
        self.start()
        self.assertEqual(self.stop(), {})
        self.write("src/app.py", "x = 2\n")
        self.assertEqual(self.stop()["decision"], "block")

    def test_index_is_left_alone(self):
        self.write("src/new.py", "y = 1\n")
        before = self.sh("git", "status", "--porcelain")
        self.plan()
        self.assertEqual(self.sh("git", "status", "--porcelain"), before)

    def test_broken_input_does_not_trap_the_session(self):
        r = subprocess.run([sys.executable, str(self.root / ".claude/hooks/gate.py"), "stop"], input="{", capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("nothing was verified", json.loads(r.stdout)["systemMessage"])

    # --- Reviews
    def test_review_cannot_be_recorded_without_plan_or_with_too_few_reviewers(self):
        self.write("src/app.py", "x = 2\n")
        self.assertEqual(self.gate("record-review", "abc", "--reviewers", "9", "--open", "0").returncode, 1)
        fp = self.plan()["fingerprint"]
        self.assertEqual(self.gate("record-review", fp, "--reviewers", "1", "--open", "0").returncode, 1)

    def test_tiers(self):
        self.write("src/app.py", "x = 2\n")
        self.assertEqual(self.plan()["tier"], "lite")
        self.write("src/auth.py", "x = 2\n")
        self.assertEqual(self.plan()["tier"], "balanced")
        self.write("src/auth.py", "x = 2\n" * 250)
        self.assertEqual(self.plan()["tier"], "max")

    # --- Secrets
    def scan(self, *args, expect=()):
        """Run `scan` and require exactly these findings, as `path:line: kind`."""
        r = self.gate("scan", *args)
        self.assertEqual(r.returncode, 1 if expect else 0, r.stdout + r.stderr)
        if expect:
            self.assertEqual(sorted(r.stdout.splitlines()), sorted(expect))
        return r

    def assert_blocked_for_secret(self, out, location, kind, value):
        self.assertEqual(out.get("decision"), "block", out)
        self.assertIn("secret", out["reason"].lower())
        self.assertIn(location, out["reason"])
        self.assertIn(kind, out["reason"])
        self.assertNotIn(value, json.dumps(out))

    def test_stop_blocks_an_added_secret_before_running_checks(self):
        self.start()
        self.write("src/conf.py", "# settings\n%s\n" % AWS_LINE)  # untracked files count
        self.assert_blocked_for_secret(self.stop(), "src/conf.py:2", "AWS access key", AWS)
        self.assertEqual(self.runs(), 0)
        self.write("src/conf.py", "# settings\n%s%s\n" % (AWS_LINE, MARKER))
        self.assertIn("not been reviewed", self.stop()["reason"])

    def test_committing_a_secret_does_not_hide_it(self):
        self.start()
        self.write("src/app.py", "x = 1\n%s\n" % AWS_LINE)
        self.commit()
        self.assert_blocked_for_secret(self.stop(), "src/app.py:2", "AWS access key", AWS)
        self.scan(expect=["src/app.py:2: AWS access key"])

    def test_secret_committed_before_the_session_is_only_found_by_scan_all(self):
        self.write("src/conf.py", "# settings\n%s\n" % AWS_LINE)
        self.write("README.md", "usage\n%s\n" % AWS_LINE)
        self.commit()
        self.start()
        self.write("src/conf.py", "# settings\n%s\ny = 2\n" % AWS_LINE)
        self.write("src/app.py", "x = 2\n")
        self.assertIn("not been reviewed", self.stop()["reason"])
        self.scan()
        self.scan("--all", expect=["src/conf.py:2: AWS access key", "README.md:2: AWS access key"])

    def test_removing_a_secret_is_not_reported(self):
        self.write("src/conf.py", "# settings\n%s\n" % AWS_LINE)
        self.commit()
        self.start()
        self.write("src/conf.py", "# settings\n")
        self.assertIn("not been reviewed", self.stop()["reason"])
        self.scan()

    def test_scan_reports_the_line_number_in_the_new_file(self):
        rel = "src/caff\u00e8 conf.py"
        self.write(rel, "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n")
        self.commit()
        self.start()
        self.write(rel, "a = 1\nb = 2\nc = 3\n%s\nd = 4\ne = 5\n" % AWS_LINE)
        self.scan(expect=[rel + ":4: AWS access key"])

    def test_scan_recognises_every_kind_without_printing_it(self):
        self.start()
        self.write("src/conf.txt", "".join(line + "\n" for _, line, _ in SECRETS))
        r = self.gate("scan")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        found = r.stdout.splitlines()
        for number, (kind, _, value) in enumerate(SECRETS, 1):
            with self.subTest(line=number, kind=kind):
                self.assertIn("src/conf.txt:%d: %s" % (number, kind), found)
                self.assertNotIn(value, r.stdout + r.stderr)
        self.assertEqual(len(found), len(SECRETS), r.stdout)

    def test_scan_ignores_placeholders_and_near_misses(self):
        self.start()
        for line in NOT_SECRETS:
            with self.subTest(line=line):
                self.write("src/conf.txt", line + "\n")
                self.scan()

    def test_allow_marker_covers_only_its_own_line(self):
        self.start()
        self.write("src/conf.py", "x = 1%s\n%s\n%s%s\n" % (MARKER, AWS_LINE, AWS_LINE, MARKER))
        self.scan(expect=["src/conf.py:2: AWS access key"])

    def test_scan_survives_binary_and_non_utf8_files(self):
        (self.root / "blob.bin").write_bytes(b"\x00\x01" + AWS_LINE.encode() + b"\n")
        (self.root / "latin1.txt").write_bytes(b"caff\xe8\n")
        self.commit()
        r = self.gate("scan", "--all")
        self.assertIn(r.returncode, (0, 1), r.stderr)
        self.write("src/conf.py", AWS_LINE + "\n")
        self.commit()
        r = self.gate("scan", "--all")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("src/conf.py:1: AWS access key", r.stdout.splitlines())

    def test_scan_does_not_report_names_that_only_contain_a_keyword(self):
        self.start()
        for line in NOT_CREDENTIAL_NAMES:
            with self.subTest(line=line):
                self.write("src/conf.txt", line + "\n")
                self.scan()

    def test_scan_recognises_credentials_in_other_syntaxes(self):
        self.start()
        for syntax, line, value in OTHER_CREDENTIALS:
            with self.subTest(syntax=syntax):
                self.write("src/conf.txt", line + "\n")
                r = self.scan(expect=["src/conf.txt:1: hard-coded credential"])
                self.assertNotIn(value, r.stdout + r.stderr)

    def test_scan_recognises_openai_keys(self):
        self.start()
        value = ALNUM[:18] + "_-"
        for prefix in ("proj", "svcacct", "admin"):
            with self.subTest(prefix=prefix):
                head = "sk" + "-" + prefix + "-"
                self.write("src/conf.txt", 'k = "%s%s"\nk = "%s%s"\n' % (head, value, head, ALNUM[:19]))
                r = self.scan(expect=["src/conf.txt:1: OpenAI API key"])
                self.assertNotIn(value, r.stdout + r.stderr)

    def test_scan_of_a_very_long_line_finishes_quickly(self):
        self.write("src/big.txt", "token" * 40_000 + "\n")
        try:
            r = subprocess.run([sys.executable, str(self.root / ".claude/hooks/gate.py"), "scan"], cwd=self.root,
                               capture_output=True, text=True, timeout=10,
                               env=dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root)))
        except subprocess.TimeoutExpired:
            self.fail("scan of a 200,000 character line did not finish within 10 seconds")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_scan_exclude_paths_are_never_read(self):
        gate = self.root / ".claude/hooks/gate.py"
        original = gate.read_text()
        # After whatever the project set, at the line that ends the settings.
        end = "\n# " + "-" * 75 + "\n"
        self.assertEqual(original.count(end), 1)
        gate.write_text(original.replace(end, '\nSCAN_EXCLUDE = ["fixtures/**", "*.json"]' + end))
        self.commit()
        self.start()
        excluded = {"fixtures/key.pem": pem() + "\n", "conf/app.json": '{"api_' + 'key": "%s"}\n' % CRED}
        for rel, text in excluded.items():
            self.write(rel, text)
        self.write("src/conf.py", AWS_LINE + "\n")
        found = ["src/conf.py:1: AWS access key"]
        self.scan(expect=found)
        out = self.stop()
        self.assert_blocked_for_secret(out, "src/conf.py:1", "AWS access key", AWS)
        for rel, text in excluded.items():
            with self.subTest(rel=rel):
                self.assertNotIn(rel, out["reason"])
                self.assertNotIn("deny", self.guard("Write", rel, content=text))
        self.assertIn("deny", self.guard("Write", "src/conf.py", content=AWS_LINE + "\nx = 2\n" + pem() + "\n"))
        self.commit()
        self.scan("--all", expect=found)

    # --- Diff scan completeness
    def scan_bytes(self, rel, text, line):
        """Write `text` to `rel` during a session: `scan` must report the AWS key at `line`."""
        self.start()
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        self.scan(expect=["%s:%d: AWS access key" % (rel, line)])

    def test_scan_reads_a_file_whose_name_has_a_double_quote(self):
        self.scan_bytes('src/a"b.py', AWS_LINE + "\n", 1)

    def test_scan_reads_past_a_form_feed(self):
        self.scan_bytes("src/conf.py", "x = 1\x0c" + AWS_LINE + "\n", 1)

    def test_scan_reads_past_a_lone_carriage_return(self):
        self.scan_bytes("src/conf.py", "x = 1\r" + AWS_LINE + "\n", 1)

    def test_scan_reads_past_a_unicode_line_separator(self):
        self.scan_bytes("src/conf.py", "x = 1\u2028" + AWS_LINE + "\n", 1)

    def test_scan_reads_files_that_git_is_told_not_to_diff(self):
        self.write(".gitattributes", "*.dat -diff\n")
        self.commit()
        self.scan_bytes("data/x.dat", AWS_LINE + "\n", 1)

    def test_scan_all_line_numbers_are_not_shifted_by_a_form_feed(self):
        self.write("src/conf.py", "a = 1\x0cb = 2\nc = 3\n%s\n" % AWS_LINE)
        self.commit()
        self.scan("--all", expect=["src/conf.py:3: AWS access key"])

    # --- Secrets at Stop: only what the session added, Markdown included
    def assert_markdown_secret_blocks(self, rel):
        self.start()
        self.write(rel, "usage\n%s\n" % AWS_LINE)
        self.assert_blocked_for_secret(self.stop(), rel + ":2", "AWS access key", AWS)
        self.assertEqual(self.runs(), 0)
        self.write(rel, "usage\n%s%s\n" % (AWS_LINE, MARKER))
        self.assertEqual(self.stop(), {}, "Markdown still needs no check and no review")
        self.assertEqual(self.runs(), 0)

    def test_stop_blocks_a_secret_added_to_markdown(self):
        self.assert_markdown_secret_blocks("README.md")

    def test_stop_blocks_a_secret_added_to_specs(self):
        self.assert_markdown_secret_blocks("specs/001/notes.md")

    def test_markdown_secret_committed_before_the_session_does_not_block(self):
        self.write("README.md", "usage\n%s\n" % AWS_LINE)
        self.commit()
        self.start()
        self.assertEqual(self.stop(), {})
        self.write("src/app.py", "x = 2\n")
        self.assertIn("not been reviewed", self.stop()["reason"])

    def test_markdown_secret_uncommitted_before_the_session_does_not_block(self):
        self.write("README.md", "usage\n%s\n" % AWS_LINE)
        self.start()
        self.assertEqual(self.stop(), {})
        self.write("src/app.py", "x = 2\n")
        self.assertIn("not been reviewed", self.stop()["reason"])

    def test_stop_reports_only_the_secrets_added_during_the_session(self):
        self.write("src/old.py", "# settings\n%s\n" % AWS_LINE)
        self.start()
        self.write("src/app.py", "x = 2\n")
        self.assertIn("not been reviewed", self.stop()["reason"])
        self.scan(expect=["src/old.py:2: AWS access key"])  # `scan` still covers the whole diff
        self.write("src/old.py", "# settings\n%s\n%s\n" % (AWS_LINE, pem()))
        out = self.stop()
        self.assert_blocked_for_secret(out, "src/old.py:3", "private key", AWS)
        self.assertNotIn("src/old.py:2", out["reason"])

    def test_markdown_secret_gives_up_loudly(self):
        self.start()
        self.write("README.md", "usage\n%s\n" % AWS_LINE)
        for _ in range(5):
            self.assert_blocked_for_secret(self.stop(), "README.md:2", "AWS access key", AWS)
        for _ in range(2):
            out = self.stop()
            self.assertNotIn("decision", out)
            self.assertIn("NOT passed", out.get("systemMessage", ""))

    def test_markdown_secret_can_be_deferred_visibly(self):
        self.start()
        self.write("README.md", "usage\n%s\n" % AWS_LINE)
        self.gate("defer", "need a decision")
        out = self.stop()
        self.assertNotIn("decision", out)
        self.assertIn("need a decision", out.get("systemMessage", ""))

    # --- A deferral or a give-up does not cover a secret that appears later
    def test_secret_added_to_markdown_after_a_deferral_blocks(self):
        self.start()
        self.write("src/app.py", "x = 2\n")
        self.gate("defer", "need a decision")
        self.assertIn("need a decision", self.stop().get("systemMessage", ""))
        self.write("README.md", "usage\n%s\n" % AWS_LINE)  # the code is unchanged
        self.assert_blocked_for_secret(self.stop(), "README.md:2", "AWS access key", AWS)

    def test_secret_added_to_markdown_after_a_give_up_blocks(self):
        self.check(1)
        self.commit()
        self.start()
        self.write("src/app.py", "x = 2\n")
        for _ in range(5):
            self.assertEqual(self.stop().get("decision"), "block")
        self.assertIn("NOT passed", self.stop().get("systemMessage", ""))
        self.write("README.md", "usage\n%s\n" % AWS_LINE)  # the code is unchanged
        self.assert_blocked_for_secret(self.stop(), "README.md:2", "AWS access key", AWS)

    def test_deferral_of_a_known_secret_ends_at_the_next_change(self):
        self.start()
        self.write("src/app.py", "x = 2\n")
        self.write("README.md", "usage\n%s\n" % AWS_LINE)
        self.gate("defer", "need a decision")
        out = self.stop()
        self.assertNotIn("decision", out)
        self.assertIn("need a decision", out.get("systemMessage", ""))
        self.write("docs/x.md", AWS_LINE + "\n")
        self.assert_blocked_for_secret(self.stop(), "docs/x.md:1", "AWS access key", AWS)

    # --- With a remote
    def add_remote(self):
        remote = self.dir / "remote.git"
        self.sh("git", "init", "-q", "--bare", "-b", "main", str(remote))
        self.sh("git", "remote", "add", "origin", str(remote))
        self.sh("git", "push", "-q", "-u", "origin", "main")
        self.sh("git", "remote", "set-head", "origin", "main")
        return remote

    def test_stop_blocks_a_secret_written_by_the_session_with_a_remote(self):
        self.add_remote()
        self.start()
        self.write("README.md", "usage\n%s\n" % AWS_LINE)
        self.assert_blocked_for_secret(self.stop(), "README.md:2", "AWS access key", AWS)

    # --- The diff scan skips binaries and huge files
    def write_binary(self, rel, prefix):
        (self.root / rel).write_bytes(prefix + AWS_LINE.encode() + b"\n")

    def test_scan_skips_a_changed_binary_file(self):
        self.start()
        self.write_binary("blob.bin", b"\x00\x01")
        self.scan()

    def test_stop_does_not_report_a_secret_in_a_binary_file(self):
        self.start()
        self.write_binary("blob.bin", b"\x00\x01")
        self.assertIn("not been reviewed", self.stop().get("reason", ""))

    def test_scan_reads_a_file_whose_first_nul_is_past_8000_bytes(self):
        self.start()
        self.write_binary("late.dat", b"a\n" * 4000 + b"\x00\n")
        self.scan(expect=["late.dat:4002: AWS access key"])

    def big_and_small_secret(self):
        """With the size limit lowered to 200 bytes: a key in a big file and one in a small file."""
        gate = self.root / ".claude/hooks/gate.py"
        original = gate.read_text()
        changed = original.replace("SCAN_MAX_BYTES = 2_000_000", "SCAN_MAX_BYTES = 200")
        self.assertTrue(changed != original, "gate.py has no `SCAN_MAX_BYTES = 2_000_000` line")
        gate.write_text(changed)
        self.commit()
        self.start()
        self.write("src/big.txt", "filler line\n" * 25 + AWS_LINE + "\n")
        self.write("src/conf.py", AWS_LINE + "\n")

    def test_scan_skips_a_changed_file_over_the_size_limit(self):
        self.big_and_small_secret()
        self.scan(expect=["src/conf.py:1: AWS access key"])

    def test_stop_skips_a_changed_file_over_the_size_limit(self):
        self.big_and_small_secret()
        out = self.stop()
        self.assert_blocked_for_secret(out, "src/conf.py:1", "AWS access key", AWS)
        self.assertNotIn("src/big.txt", out["reason"])

    def test_scan_reports_only_added_lines_of_a_file_git_is_told_not_to_diff(self):
        self.write(".gitattributes", "*.dat -diff\n")
        self.write("data/x.dat", AWS_LINE + "\n")
        self.commit()
        self.start()
        self.write("data/x.dat", AWS_LINE + "\nx = 2\n")
        self.scan()

    # --- References are not credentials
    def test_scan_does_not_report_references_as_credentials(self):
        self.start()
        for line in REFERENCES:
            with self.subTest(line=line):
                self.write("src/conf.txt", line + "\n")
                self.scan()

    def test_scan_still_reports_a_credential_with_a_dollar_inside(self):
        self.start()
        value = CRED[:8] + "$" + CRED[8:]
        self.write("src/conf.txt", assign("pass" + "word", value) + "\n")
        r = self.scan(expect=["src/conf.txt:1: hard-coded credential"])
        self.assertNotIn(value, r.stdout + r.stderr)

    # --- Only a whole reference is not a credential
    def assert_reported_as_credential(self, value, hidden=CRED):
        for name in ("pass" + "word", "tok" + "en", "api_" + "key"):
            with self.subTest(name=name):
                self.write("src/conf.txt", assign(name, value) + "\n")
                r = self.scan(expect=["src/conf.txt:1: hard-coded credential"])
                self.assertNotIn(hidden, r.stdout + r.stderr)

    def test_scan_reports_a_credential_after_a_word_and_a_colon(self):
        self.start()
        self.assert_reported_as_credential("svcuser:" + CRED)

    def test_scan_reports_a_credential_that_starts_with_a_dollar_and_is_not_a_variable(self):
        self.start()
        for symbol in "-.":
            with self.subTest(symbol=symbol):
                self.assert_reported_as_credential("$" + CRED[:8] + symbol + CRED[8:], CRED[8:])

    def test_scan_reports_a_password_hash_that_starts_with_a_dollar(self):
        self.start()
        digest = ALNUM[:53]
        self.assert_reported_as_credential("$2b" + "$12$" + digest, digest)

    def test_scan_reports_a_url_that_carries_a_password(self):
        self.start()
        for value in ("https://user:" + CRED + "@host/x", "postgres://u:" + CRED + "@h/db"):
            with self.subTest(scheme=value.split(":")[0]):
                self.assert_reported_as_credential(value)

    def test_scan_reports_a_key_made_of_a_uuid_and_a_suffix(self):
        self.start()
        uuid = "-".join(("a1b2c3d4", "5e6f", "7a8b", "9c0d", "1e2f3a4b5c6d"))
        self.assert_reported_as_credential(uuid + ":fx", uuid)

    def test_scan_reports_a_credential_that_only_starts_like_an_environment_lookup(self):
        self.start()
        for prefix in ("os.environ", "process.env"):
            with self.subTest(prefix=prefix):
                self.assert_reported_as_credential(prefix + CRED)

    # --- Slack webhooks
    def test_scan_reports_a_slack_webhook_wherever_it_appears(self):
        self.start()
        token = ALNUM[:24]
        url = slack_webhook(token)
        lines = {"bare": url, "in a sentence": "post to " + url + " when done",
                 "assigned": assign("WEBHOOK_URL", url), "assigned to a token name": assign("tok" + "en", url)}
        for where, line in lines.items():
            with self.subTest(where=where):
                self.write("src/conf.txt", line + "\n")
                r = self.scan(expect=["src/conf.txt:1: Slack webhook"])
                self.assertNotIn(token, r.stdout + r.stderr)

    def test_guard_denies_writing_a_slack_webhook(self):
        token = ALNUM[:24]
        out = self.guard("Write", "src/conf.py", content=slack_webhook(token) + "\n")
        self.assertIn("deny", out)
        self.assertIn("Slack webhook", out)
        self.assertNotIn(token, out)

    # --- Skipped audits
    def test_skipped_audits_reach_the_stop_message(self):
        self.check(0, SKIPPED)
        self.commit()
        self.start()
        self.write("src/app.py", "x = 2\n")
        reason = self.stop()["reason"]
        self.assertIn("not been reviewed", reason)
        self.assertIn(SKIPPED, reason)
        self.review()
        out = self.stop()
        self.assertNotIn("decision", out)
        self.assertIn(SKIPPED, out.get("systemMessage", ""))

    # --- Security review
    def test_follow_up_keeps_the_security_review_while_findings_are_open(self):
        self.start()
        self.write("src/auth.py", "a = 1\n" * 10)
        self.assertIs(self.review(open_findings=1).get("security"), True)
        self.write("src/views.py", "b = 1\n")
        p = self.plan()
        self.assertIs(p.get("security"), True)
        r = self.gate("record-review", p["fingerprint"], "--reviewers", str(p["reviewers"]), "--open", "0")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("security-reviewer", r.stderr)

    def test_plan_flags_security_sensitive_files(self):
        self.write("src/app.py", "x = 2\n")
        self.assertIs(self.plan().get("security"), False)
        for rel in ("src/auth.py", ".claude/settings.json", ".claude/hooks/other.py", "src/oauth_client.py",
                    "src/jwt_utils.py", "src/webhooks.py", "src/cors.py", "src/upload.py"):
            with self.subTest(rel=rel):
                self.write(rel, "{}\n")
                p = self.plan()
                (self.root / rel).unlink()
                self.assertIn(rel, p["files"])
                self.assertIs(p.get("security"), True)

    def test_security_sensitive_code_needs_the_security_review(self):
        self.start()
        self.write("src/auth.py", "x = 2\n")
        self.stop()
        p = self.plan()
        self.assertIs(p.get("security"), True)
        args = ("record-review", p["fingerprint"], "--reviewers", str(p["reviewers"]), "--open", "0")
        r = self.gate(*args)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("security-reviewer", r.stderr)
        self.assertIn("not been reviewed", self.stop()["reason"])
        r = self.gate(*args, "--security")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stop(), {})
        self.write("src/b.py", "b = 1\n")  # the follow-up diff is not sensitive
        self.assertIs(self.plan().get("security"), False)

    def test_security_flag_is_harmless_when_not_needed(self):
        self.write("src/app.py", "x = 2\n")
        p = self.plan()
        r = self.gate("record-review", p["fingerprint"], "--reviewers", str(p["reviewers"]), "--open", "0", "--security")
        self.assertEqual(r.returncode, 0, r.stderr)

    # --- Domain reviewers
    def domain_reviewers(self, text):
        """Configure the copy of the gate in the throwaway repository, as a project would."""
        self.set_in_gate("DOMAIN_REVIEWERS = " + text)
        self.commit()

    def test_no_domain_reviewer_is_asked_for_by_default(self):
        self.write("src/tariff.py", "x = 2\n")
        self.assertEqual(self.plan().get("domain"), [])

    def test_a_file_of_a_domain_needs_its_reviewer(self):
        self.domain_reviewers('{"payments-reviewer": re.compile(r"tariff|toll"), "maps-reviewer": re.compile(r"geo")}')
        self.start()
        self.write("src/app.py", "x = 2\n")
        self.assertEqual(self.plan().get("domain"), [])
        self.write("src/tariff.py", "x = 2\n")
        self.stop()
        p = self.plan()
        self.assertEqual(p.get("domain"), ["payments-reviewer"])
        args = ("record-review", p["fingerprint"], "--reviewers", str(p["reviewers"]), "--open", "0")
        r = self.gate(*args)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("payments-reviewer", r.stderr)
        self.assertIn("--domain payments-reviewer", r.stderr)
        # Another domain's reviewer does not stand in for it.
        self.assertEqual(self.gate(*args, "--domain", "maps-reviewer").returncode, 1)
        self.assertIn("not been reviewed", self.stop()["reason"])
        r = self.gate(*args, "--domain", "payments-reviewer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stop(), {})

    def test_two_domains_need_both_reviewers_and_a_domain_file_can_be_sensitive_too(self):
        self.domain_reviewers('{"payments-reviewer": re.compile(r"billing"), "maps-reviewer": re.compile(r"geo")}')
        self.write("src/billing_auth.py", "x = 2\n")
        self.write("src/geo.py", "x = 2\n")
        p = self.plan()
        self.assertEqual(p.get("domain"), ["maps-reviewer", "payments-reviewer"])
        self.assertIs(p.get("security"), True)
        args = ("record-review", p["fingerprint"], "--reviewers", str(p["reviewers"]), "--open", "0", "--security")
        self.assertEqual(self.gate(*args, "--domain", "payments-reviewer").returncode, 1)
        r = self.gate(*args, "--domain", "payments-reviewer", "--domain", "maps-reviewer")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_follow_up_keeps_the_domain_reviewer_while_findings_are_open(self):
        self.domain_reviewers('{"payments-reviewer": re.compile(r"tariff")}')
        self.start()
        self.write("src/tariff.py", "a = 1\n" * 10)
        p = self.plan()
        r = self.gate("record-review", p["fingerprint"], "--reviewers", str(p["reviewers"]), "--open", "1", "--domain", "payments-reviewer")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.write("src/views.py", "b = 1\n")  # the fix is elsewhere: it is still that domain's work
        p = self.plan()
        self.assertEqual(p.get("domain"), ["payments-reviewer"])
        r = self.gate("record-review", p["fingerprint"], "--reviewers", str(p["reviewers"]), "--open", "0")
        self.assertEqual(r.returncode, 1, r.stdout)

    def test_domain_flag_is_harmless_when_not_needed(self):
        self.write("src/app.py", "x = 2\n")
        p = self.plan()
        r = self.gate("record-review", p["fingerprint"], "--reviewers", str(p["reviewers"]), "--open", "0", "--domain", "any-reviewer")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_domain_patterns_are_matched_against_the_real_path_of_unusual_names(self):
        self.domain_reviewers('{"payments-reviewer": re.compile(r"^billing/"), "python-reviewer": re.compile(r"\\.py$")}')
        for rel in ("billing/citt\u00e0.py", 'billing/a"b.py'):
            with self.subTest(rel=rel):
                self.write(rel, "x = 2\n")
                p = self.plan()
                (self.root / rel).unlink()
                self.assertEqual(p["files"], [rel])
                self.assertEqual(p.get("domain"), ["payments-reviewer", "python-reviewer"])

    def test_an_anchored_sensitive_pattern_matches_a_non_ascii_name(self):
        rel = "db/citt\u00e0.sql"  # only `\.sql$` makes it sensitive
        self.write(rel, "select 1;\n")
        p = self.plan()
        self.assertEqual(p["files"], [rel])
        self.assertIs(p.get("security"), True)

    # --- A file name is a name, not a pathspec
    def assert_plan_shows_the_change_next_to(self, hostile):
        """src/auth.py changes together with a new file called `hostile`: both diffs must hold the change."""
        self.write("src/auth.py", "allowed = 1\n")
        self.commit()
        self.write("src/auth.py", "allowed = 2\n")
        self.write(hostile, "y = 1\n")
        p = self.plan()
        self.assertEqual(sorted(p["files"]), sorted([hostile, "src/auth.py"]))
        with self.subTest("diff_file"):
            self.assertIn("+allowed = 2", (self.root / p["diff_file"]).read_text())
        with self.subTest("diff_command"):
            r = subprocess.run(["sh", "-c", p["diff_command"]], cwd=self.root, capture_output=True, text=True)
            self.assertIn("+allowed = 2", r.stdout, "exit %d: %s" % (r.returncode, r.stderr))

    def test_a_file_named_like_an_exclusion_does_not_hide_other_changes(self):
        self.assert_plan_shows_the_change_next_to(":!src")

    def test_a_directory_named_like_an_exclusion_does_not_hide_other_changes(self):
        self.assert_plan_shows_the_change_next_to(":!src/auth.py")

    def test_a_file_named_like_unknown_pathspec_magic_does_not_hide_other_changes(self):
        self.assert_plan_shows_the_change_next_to(":(zz)a")

    # --- Names and sizes that git's command line cannot carry
    def test_plan_shows_the_change_of_a_file_tracked_under_a_decomposed_name(self):
        rel = "src/cafe\u0301.py"  # NFD; on macOS git turns a path argument into NFC (core.precomposeunicode)
        as_is = ("git", "-c", "core.precomposeunicode=false")
        self.write(rel, "x = 1\n")
        self.sh(*as_is, "add", "-A")
        self.sh(*as_is, "commit", "-qm", "nfd")
        if rel not in self.sh(*as_is, "ls-files", "-z").split("\0"):
            self.skipTest("this platform does not keep a decomposed file name")
        self.write(rel, "x = 2\n")
        p = self.plan()
        self.assertEqual({unicodedata.normalize("NFC", f) for f in p["files"]}, {unicodedata.normalize("NFC", rel)})
        self.assertIn("+x = 2", (self.root / p["diff_file"]).read_text())
        self.assertIn("+x = 2", self.sh("sh", "-c", p["diff_command"]))

    def test_plan_works_when_the_changed_paths_do_not_fit_on_a_command_line(self):
        # About 800 bytes a path and 2,800 files: over 2 MB, past ARG_MAX of both macOS and Linux.
        folder = self.root / "src" / ("d" * 200) / ("e" * 200) / ("f" * 200)
        folder.mkdir(parents=True)
        count = 2800
        for n in range(count):
            (folder / ("%04d%s.py" % (n, "g" * 196))).write_text("n = %d\n" % n)
        p = self.plan()
        self.assertEqual(len(p["files"]), count)
        diff = (self.root / p["diff_file"]).read_text()
        added = sorted(int(n) for n in re.findall(r"(?m)^\+n = (\d+)$", diff))
        self.assertTrue(added == list(range(count)), "diff_file holds %d of the %d changes" % (len(added), count))
        shown = self.sh("sh", "-c", p["diff_command"])
        self.assertTrue(shown == diff, "diff_command does not show what diff_file holds")

    # --- Old review diffs
    def test_session_start_removes_only_review_diffs_older_than_30_days(self):
        state = self.root / ".claude/state"
        # name: (age in days, kept)
        files = {"review-0123456789abcdef.diff": (31, False), "review-fedcba9876543210.diff": (29, True),
                 "receipts.json": (31, True), "ran": (31, True), "other.diff": (31, True), "review-notes.md": (31, True)}
        for name, (days, _) in files.items():
            self.write(".claude/state/" + name, "{}\n")
            then = time.time() - days * 86400
            os.utime(state / name, (then, then))
        self.start()
        for name, (days, kept) in files.items():
            with self.subTest(name=name, days=days):
                self.assertEqual((state / name).exists(), kept)

    # --- A failing git is not "no changes"
    def lose_the_start_commit(self):
        """No remote: the commit the session started from is amended away and pruned, then the code changes."""
        self.start()
        old = self.sh("git", "rev-parse", "HEAD").strip()
        self.sh("git", "commit", "-q", "--amend", "-m", "amended")
        self.assertNotEqual(self.sh("git", "rev-parse", "HEAD").strip(), old)
        self.sh("git", "reflog", "expire", "--expire=now", "--all")
        self.sh("git", "gc", "-q", "--prune=now")
        gone = subprocess.run(["git", "cat-file", "-e", old + "^{commit}"], cwd=self.root, capture_output=True)
        self.assertNotEqual(gone.returncode, 0, "the start commit was not pruned")
        self.write("src/app.py", "x = 2\n")

    def test_plan_fails_when_git_cannot_compare_with_the_start_commit(self):
        self.lose_the_start_commit()
        # Not self.gate: any way of failing is accepted here, an uncaught error included.
        r = subprocess.run([sys.executable, str(self.root / ".claude/hooks/gate.py"), "plan"], cwd=self.root,
                           capture_output=True, text=True, env=dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root)))
        self.assertNotEqual(r.returncode, 0, "plan succeeded although git failed: " + r.stdout)

    def test_stop_says_nothing_was_verified_when_git_cannot_compare_with_the_start_commit(self):
        self.lose_the_start_commit()
        out = self.stop()
        self.assertIn("nothing was verified", out.get("systemMessage", ""), out)

    def git_that_cannot_hash(self):
        """A PATH whose `git` fails on `hash-object` and is the real one for everything else."""
        wrapper = self.dir / "bin/git"
        wrapper.parent.mkdir()
        wrapper.write_text('#!/bin/sh\ncase " $* " in *" hash-object "*) exit 1 ;; esac\nexec %s "$@"\n'
                           % shlex.quote(shutil.which("git")))
        wrapper.chmod(0o755)
        return str(wrapper.parent) + os.pathsep + os.environ["PATH"]

    def test_stop_says_nothing_was_verified_when_git_cannot_hash_the_change(self):
        self.start()
        self.write("src/app.py", "x = 2\n")
        out = self.stop(env={"PATH": self.git_that_cannot_hash()})
        self.assertIn("nothing was verified", out.get("systemMessage", ""), out)

    def test_plan_fails_when_git_cannot_hash_the_change(self):
        self.write("src/app.py", "x = 2\n")
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root), PATH=self.git_that_cannot_hash())
        # Not self.gate: any way of failing is accepted here, an uncaught error included.
        r = subprocess.run([sys.executable, str(self.root / ".claude/hooks/gate.py"), "plan"], cwd=self.root,
                           capture_output=True, text=True, env=env)
        self.assertNotEqual(r.returncode, 0, "plan succeeded although git failed: " + r.stdout)

    # --- The check does not outlive the gate
    def slow_check(self, script, **settings):
        """Install `script` as scripts/check, then start a session and change the code."""
        self.write("scripts/check", "#!/bin/sh\n" + script)
        for name, value in settings.items():
            self.set_in_gate("%s = %r" % (name, value))
        self.commit()
        self.start()
        self.write("src/app.py", "x = 2\n")

    def check_with_a_child(self, **settings):
        """A check that waits for a child of its own. Returns the file that lists both pids."""
        pids = self.dir / "pids"
        self.addCleanup(kill_listed, pids)
        self.slow_check('sleep 60 &\necho "$$ $!" > "%s.tmp"\nmv "%s.tmp" "%s"\nwait\n' % (pids, pids, pids), **settings)
        return pids

    def assert_interrupting_the_hook_stops_the_check(self, signum):
        pids = self.check_with_a_child()
        hook = subprocess.Popen(
            [sys.executable, str(self.root / ".claude/hooks/gate.py"), "stop"], cwd=self.root, stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root),
                                                                           CLAUDE_GATE="on"),
            start_new_session=True,  # a group of its own, to be signalled as a whole
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))  # even if the tests run with it ignored
        self.addCleanup(hook.wait)
        self.addCleanup(hook.kill)
        hook.stdin.write(json.dumps({"session_id": "s", "cwd": str(self.root)}).encode())
        hook.stdin.close()
        self.assertTrue(wait_for(pids.exists, 30), "the check did not start")
        os.killpg(hook.pid, signum)
        started = [int(p) for p in pids.read_text().split()]
        wait_for(lambda: not any(map(alive, started)), 10)
        self.assertEqual([p for p in started if alive(p)], [], "the check or its child outlived the interrupted hook")
        self.assertTrue(wait_for(lambda: hook.poll() is not None, 10), "the interrupted hook did not end")

    def test_terminating_the_hook_stops_the_check(self):
        self.assert_interrupting_the_hook_stops_the_check(signal.SIGTERM)

    def test_interrupting_the_hook_stops_the_check(self):
        self.assert_interrupting_the_hook_stops_the_check(signal.SIGINT)

    def test_a_check_over_the_time_limit_is_killed_with_its_children(self):
        pids = self.check_with_a_child(CHECK_TIMEOUT=3)
        out = self.stop()
        self.assertEqual(out.get("decision"), "block", out)
        self.assertIn("did not finish", out["reason"])
        started = [int(p) for p in pids.read_text().split()]
        wait_for(lambda: not any(map(alive, started)), 10)
        self.assertEqual([p for p in started if alive(p)], [], "the check or its child survived the time limit")

    def test_a_detached_process_does_not_hold_the_gate_past_the_time_limit(self):
        pids, child = self.dir / "detached", self.dir / "child.py"
        self.addCleanup(kill_listed, pids)
        # In a session of its own, so that killing the group of the check misses it; it keeps the output open.
        child.write_text("import os, sys, time\n"
                         "os.setsid()\n"
                         "with open(sys.argv[1], 'w') as f:\n"
                         "    f.write(str(os.getpid()))\n"
                         "time.sleep(25)\n")
        self.slow_check('"%s" "%s" "%s" &\nexec sleep 60\n' % (sys.executable, child, pids), CHECK_TIMEOUT=3)
        began = time.monotonic()
        out = self.stop()
        elapsed = time.monotonic() - began
        self.assertTrue(pids.exists(), "the detached process never started: nothing was tested")
        self.assertLess(elapsed, 15, "the gate waited for a process that outlives the 3 second limit")
        self.assertEqual(out.get("decision"), "block", out)
        self.assertIn("did not finish", out["reason"])

    def signal_the_hook_while_it_starts_the_check(self, signum, pids):
        """Run Stop through DRIVER and return how it ended."""
        driver = self.dir / "driver.py"
        # The signal arrives when the check is running and `Popen` has not yet returned to the gate.
        driver.write_text(DRIVER)
        try:
            return subprocess.run(
                [sys.executable, str(driver), str(self.root / ".claude/hooks/gate.py"), str(pids), str(int(signum))],
                cwd=self.root, input=json.dumps({"session_id": "s", "cwd": str(self.root)}), capture_output=True,
                text=True, timeout=40, env=dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root), CLAUDE_GATE="on"))
        except subprocess.TimeoutExpired:
            self.fail("the signalled hook did not end")

    def assert_a_signal_while_the_check_is_being_started_stops_it(self, signum):
        pids = self.check_with_a_child()
        r = self.signal_the_hook_while_it_starts_the_check(signum, pids)
        self.assertTrue(pids.exists(), "the check did not start: " + r.stdout + r.stderr)
        started = [int(p) for p in pids.read_text().split()]
        wait_for(lambda: not any(map(alive, started)), 10)
        self.assertEqual([p for p in started if alive(p)], [], "the check or its child outlived the signalled hook")

    def test_terminating_the_hook_while_the_check_starts_stops_it(self):
        self.assert_a_signal_while_the_check_is_being_started_stops_it(signal.SIGTERM)

    def test_hanging_up_the_hook_while_the_check_starts_stops_it(self):
        self.assert_a_signal_while_the_check_is_being_started_stops_it(signal.SIGHUP)

    def test_interrupting_the_hook_while_the_check_starts_stops_it(self):
        self.assert_a_signal_while_the_check_is_being_started_stops_it(signal.SIGINT)

    def test_a_signal_while_a_check_that_cannot_start_is_being_started_ends_the_hook(self):
        self.slow_check("exit 0\n")
        (self.root / "scripts/check").chmod(0o644)  # starting it raises OSError
        r = self.signal_the_hook_while_it_starts_the_check(signal.SIGTERM, "")
        self.assertEqual(r.returncode, 128 + signal.SIGTERM, "the signal was lost: " + r.stdout + r.stderr)
        self.assertEqual(r.stdout, "")

    def assert_an_ignored_signal_leaves_the_check_running(self, signum):
        """The hook starts with `signum` ignored, as under nohup: the signal must change nothing."""
        pids, go, done = self.dir / "pids", self.dir / "go", self.dir / "done"
        self.addCleanup(kill_listed, pids)
        # The check waits for `go`, which is written after the signal is sent.
        self.slow_check('echo "$$" > "%s.tmp"\nmv "%s.tmp" "%s"\nwhile [ ! -f "%s" ]; do sleep 0.05; done\n'
                        'echo done > "%s"\n' % (pids, pids, pids, go, done), CHECK_TIMEOUT=30)
        hook = subprocess.Popen(
            [sys.executable, str(self.root / ".claude/hooks/gate.py"), "stop"], cwd=self.root, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
            env=dict(os.environ, CLAUDE_PROJECT_DIR=str(self.root), CLAUDE_GATE="on"),
            preexec_fn=lambda: signal.signal(signum, signal.SIG_IGN))
        self.addCleanup(hook.stdout.close)
        self.addCleanup(hook.wait)
        self.addCleanup(hook.kill)
        hook.stdin.write(json.dumps({"session_id": "s", "cwd": str(self.root)}).encode())
        hook.stdin.close()
        self.assertTrue(wait_for(pids.exists, 30), "the check did not start")
        os.killpg(hook.pid, signum)
        go.write_text("")
        self.assertTrue(wait_for(lambda: hook.poll() is not None, 40), "the hook did not end")
        self.assertTrue(done.exists(), "the check was stopped by an ignored signal (hook exit %d)" % hook.returncode)
        out = hook.stdout.read()
        self.assertEqual(hook.returncode, 0)
        self.assertIn("not been reviewed", json.loads(out).get("reason", ""))

    def test_a_hangup_ignored_by_the_caller_does_not_stop_the_check(self):
        self.assert_an_ignored_signal_leaves_the_check_running(signal.SIGHUP)

    def test_a_termination_ignored_by_the_caller_does_not_stop_the_check(self):
        self.assert_an_ignored_signal_leaves_the_check_running(signal.SIGTERM)

    # --- Guard
    def guard(self, tool, rel, agent=None, **tool_input):
        key = "notebook_path" if tool == "NotebookEdit" else "file_path"
        data = {"cwd": str(self.root), "tool_name": tool, "tool_input": {key: str(self.root / rel), **tool_input}}
        if agent:
            data["agent_type"] = agent
        return self.gate("guard", data=data).stdout

    def test_guard_denies_writing_a_secret(self):
        fields = {"Write": "content", "Edit": "new_string", "NotebookEdit": "new_source"}
        cases = [
            (None, "Write", "src/conf.py"), (None, "Write", "README.md"), (None, "Edit", "src/conf.py"),
            (None, "NotebookEdit", "nb/a.ipynb"), ("general-purpose", "Write", "src/conf.py"),
            ("bug-fixer", "Edit", "src/conf.py"), ("test-writer", "Write", "tests/test_app.py"),
            ("bug-investigator", "Write", ".specify/bugs/a/assessment.md"),
        ]
        for agent, tool, rel in cases:
            with self.subTest(agent=agent, tool=tool, rel=rel):
                out = self.guard(tool, rel, agent, **{fields[tool]: "a = 1\n%s\n" % AWS_LINE})
                self.assertIn("deny", out)
                self.assertIn("AWS access key", out)
                self.assertNotIn(AWS, out)

    def test_guard_denies_each_kind_without_printing_it(self):
        for kind, line, value in SECRETS:
            with self.subTest(kind=kind, value=value):
                out = self.guard("Write", "src/conf.txt", content=line + "\n")
                self.assertIn("deny", out)
                self.assertIn(kind, out)
                self.assertNotIn(value, out)

    def test_guard_allows_marked_removed_and_placeholder_secrets(self):
        self.assertIn("deny", self.guard("Write", "src/conf.py", content="x = 1%s\n%s\n" % (MARKER, AWS_LINE)))
        allowed = [
            ("Write", {"content": AWS_LINE + MARKER + "\n"}),
            ("Edit", {"old_string": AWS_LINE, "new_string": 'k = os.environ["K"]'}),
            ("Write", {"content": "\n".join(NOT_SECRETS)}),
            ("Write", {"content": ""}),
        ]
        for tool, tool_input in allowed:
            with self.subTest(tool=tool, tool_input=tool_input):
                self.assertNotIn("deny", self.guard(tool, "src/conf.py", **tool_input))

    def test_guard_allows_writing_a_file_git_ignores(self):
        self.write(".gitignore", ".claude/state/\n__pycache__/\n.env\n.env.*\n")
        for rel in (".env", ".env.local"):
            with self.subTest(rel=rel):
                self.assertNotIn("deny", self.guard("Write", rel, content=AWS_LINE + "\n"))

    def test_guard_allows_writing_outside_the_repository(self):
        for target in (self.dir / "outside.txt", "../outside.txt"):
            with self.subTest(target=target):
                self.assertNotIn("deny", self.guard("Write", target, content=AWS_LINE + "\n"))

    def test_guard_allows_an_edit_that_keeps_a_flagged_line(self):
        self.write("src/conf.py", AWS_LINE + "\n")
        self.commit()
        kept = AWS_LINE + "\nx = 2"
        self.assertNotIn("deny", self.guard("Edit", "src/conf.py", old_string=AWS_LINE, new_string=kept))
        out = self.guard("Edit", "src/conf.py", old_string=AWS_LINE, new_string=kept + "\n" + pem())
        self.assertIn("deny", out)
        self.assertIn("private key", out)

    def test_guard_allows_a_rewrite_that_keeps_a_flagged_line(self):
        self.write("src/conf.py", "a = 1\n%s\n" % AWS_LINE)
        self.commit()
        kept = "a = 1\n%s\nb = 1\n" % AWS_LINE
        self.assertNotIn("deny", self.guard("Write", "src/conf.py", content=kept))
        out = self.guard("Write", "src/conf.py", content=kept + pem() + "\n")
        self.assertIn("deny", out)
        self.assertIn("private key", out)

    def test_guard(self):
        cases = [
            ("bug-investigator", "src/app.py", True), ("bug-investigator", ".specify/bugs/a/assessment.md", False),
            ("test-writer", "src/app.py", True), ("test-writer", "tests/test_app.py", False),
            ("test-writer", "web/a.test.tsx", False), ("test-writer", "My.UnitTests/Foo.cs", False),
            ("test-writer", "specs/001/spec.md", True), ("test-writer", "src/latest/app.py", True),
            ("bug-fixer", "tests/test_app.py", True), ("bug-fixer", "src/app.py", False),
            ("bug-fixer", "scripts/check", True), ("bug-fixer", ".claude/hooks/gate.py", True),
            ("bug-fixer", "src/../tests/test_app.py", True),
            (None, "tests/test_app.py", False), ("general-purpose", "src/app.py", False),
        ]
        for agent, rel, denied in cases:
            with self.subTest(agent=agent, rel=rel):
                data = {"cwd": str(self.root), "tool_name": "Edit", "tool_input": {"file_path": str(self.root / rel)}}
                if agent:
                    data["agent_type"] = agent
                self.assertEqual("deny" in self.gate("guard", data=data).stdout, denied)


class ConfigTest(unittest.TestCase):
    """The names used in the instructions must exist, or delegation fails silently."""

    def test_agents_and_skills_exist(self):
        agents = {p.stem for p in (REPO / ".claude/agents").glob("*.md")}
        skills = {p.parent.name for p in (REPO / ".claude/skills").glob("*/SKILL.md")}
        for p in (REPO / ".claude/agents").glob("*.md"):
            text = p.read_text()
            self.assertRegex(text, r"(?m)^name: %s$" % p.stem)
            for s in re.findall(r"(?m)^  - ([\w-]+)$", text.split("---")[1]):
                self.assertIn(s, skills)
        table = re.findall(r"(?m)^\| `([\w-]+)` \|", (REPO / "CLAUDE.md").read_text())
        self.assertEqual(set(table), agents)
        for name in ("bugfix", "quality-gate"):  # project-setup is run once, and a project may then delete it
            self.assertIn(name, skills)

    def test_settings_and_size(self):
        json.loads((REPO / ".claude/settings.json").read_text())
        self.assertLess(len((REPO / "CLAUDE.md").read_text().splitlines()), 200)


if __name__ == "__main__":
    unittest.main()
