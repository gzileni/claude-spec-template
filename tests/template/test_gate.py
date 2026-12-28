"""Tests for the quality gate. They use throwaway git repositories and no model."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class GateTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = self.dir / "repo"
        (self.root / ".claude/hooks").mkdir(parents=True)
        (self.root / "scripts").mkdir()
        shutil.copy(REPO / ".claude/hooks/gate.py", self.root / ".claude/hooks/gate.py")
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

    def check(self, code):
        self.write("scripts/check", "#!/bin/sh\necho ran >> .claude/state/ran\necho check-output\nexit %d\n" % code)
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
        r = self.gate("record-review", p["fingerprint"], "--reviewers", str(p["reviewers"]), "--open", str(open_findings))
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

    def test_markdown_and_specs_do_not_trigger(self):
        self.start()
        self.write("README.md", "hi\n")
        self.write("docs/deep/a.md", "hi\n")
        self.write("specs/001/contract.yaml", "a: 1\n")
        self.write(".specify/bugs/x/fix.txt", "a\n")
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

    # --- Guard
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
        for name in ("bugfix", "quality-gate", "project-setup"):
            self.assertIn(name, skills)

    def test_settings_and_size(self):
        json.loads((REPO / ".claude/settings.json").read_text())
        self.assertLess(len((REPO / "CLAUDE.md").read_text().splitlines()), 200)


if __name__ == "__main__":
    unittest.main()
