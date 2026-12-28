#!/usr/bin/env python3
"""Quality gate for Claude Code. Standard library only, Python 3.9+.

Hook entry points (JSON on stdin, wired in .claude/settings.json):
  session-start   remember what was already changed before the session
  stop            keep Claude working until checks pass and the diff is reviewed
  guard           limit which files each subagent may edit

Commands Claude runs:
  plan                                   print what to review, and how hard
  record-review FP --reviewers N --open N   store the outcome of a review
  defer "reason"                         let the turn end without the gate; shown to the user
  status                                 print the state of the current diff
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# --- Tune these for your project -------------------------------------------
MAX_BLOCKS = 5  # then give up and tell the user, instead of looping
CHECK_TIMEOUT = 840  # seconds; keep it below the Stop hook timeout in settings.json
REVIEWERS = {"lite": 2, "balanced": 3, "max": 5}
LITE_LINES = 60  # up to here, and nothing sensitive: lite
MAX_LINES = 800  # above here: max
MAX_LINES_SENSITIVE = 200  # above here, when a sensitive file changed: max
SENSITIVE = re.compile(
    r"auth|login|session|token|crypt|secret|password|permission|payment|billing"
    r"|migrat|\.sql$|dockerfile|\.github/workflows|terraform|\.tf$|\.bicep$",
    re.I,
)
TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|e2e|[^/]+\.(Unit|Integration)?Tests?)/"
    r"|(^|/)(test_[^/]+|conftest)\.py$|_test\.(py|go)$"
    r"|\.(test|spec)\.[cm]?[jt]sx?$|Tests?\.(cs|java|kt|swift)$"
)
# Changes only to these never trigger the gate.
EXCLUDE = ["*.md", "specs/**", ".specify/**", ".claude/state/**", "LICENSE*"]
# ---------------------------------------------------------------------------

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
PATHSPEC = ["--", "."] + [":(exclude,glob)**/" + p if "/" not in p else ":(exclude,glob)" + p for p in EXCLUDE]


def git(root, *args, env=None, check=True):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, env=env)
    if check and r.returncode:
        raise RuntimeError("git %s: %s" % (args[0], r.stderr.strip()))
    return r.stdout.strip() if r.returncode == 0 else ""


def find_root(cwd=None):
    """The checkout being worked on: a worktree of this project if cwd is in one."""
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2]).resolve()
    if cwd and Path(cwd).is_dir():
        top = git(cwd, "rev-parse", "--show-toplevel", check=False)
        if top:
            def common(p):
                return git(p, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
            if common(top) == common(project):
                return Path(top).resolve()
    return project


# --- State ------------------------------------------------------------------
def load(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


def receipts_path(root):
    return root / ".claude/state/receipts.json"


def update_receipt(root, fp, **fields):
    data = load(receipts_path(root))
    entry = data.pop(fp, {})
    entry.update(fields, at=time.time())
    data[fp] = entry
    save(receipts_path(root), dict(list(data.items())[-50:]))


def session_path(root, sid):
    return root / ".claude/state/sessions" / (re.sub(r"[^\w-]", "_", sid or "none") + ".json")


# --- The diff ---------------------------------------------------------------
def base_commit(root):
    """Where this work started: the fork point from the remote default branch."""
    for ref in ("origin/HEAD", "origin/main", "origin/master"):
        base = git(root, "merge-base", ref, "HEAD", check=False)
        if base:
            return base
    return None


def snapshot(root, base):
    """Fingerprint the working tree (untracked files included) against base.

    Built from blob hashes, so committing the same content does not change it.
    The user's index is not touched.
    """
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, "index"))
        if git(root, "rev-parse", "--verify", "-q", "HEAD", check=False):
            git(root, "read-tree", "HEAD", env=env)
        git(root, "add", "-A", env=env)
        tree = git(root, "write-tree", env=env)
    raw = git(root, "diff-tree", "-r", "--no-renames", base, tree, *PATHSPEC)
    if not raw:
        return None, tree
    r = subprocess.run(["git", "-C", str(root), "hash-object", "--stdin"], input=raw, capture_output=True, text=True)
    return r.stdout.strip()[:16], tree


def current(root, sid=None):
    base = base_commit(root)
    if not base:  # no remote: count from where the session started
        latest = load(root / ".claude/state/latest-session.json")
        base = load(session_path(root, sid)).get("head") if sid else latest.get("head")
        base = base or git(root, "rev-parse", "--verify", "-q", "HEAD", check=False) or EMPTY_TREE
    fp, tree = snapshot(root, base)
    return base, fp, tree


def measure(root, old, new):
    files, lines = [], 0
    for row in git(root, "diff-tree", "-r", "--no-renames", "--numstat", old, new, *PATHSPEC).splitlines():
        added, removed, path = row.split("\t", 2)
        files.append(path)
        lines += sum(int(n) for n in (added, removed) if n.isdigit())
    return files, lines


def pick_tier(files, lines):
    sensitive = any(SENSITIVE.search(f) for f in files)
    if lines > MAX_LINES or (sensitive and lines > MAX_LINES_SENSITIVE):
        return "max"
    return "balanced" if sensitive or lines > LITE_LINES else "lite"


# --- Commands ---------------------------------------------------------------
def cmd_plan(root):
    base, fp, tree = current(root)
    if not fp:
        print(json.dumps({"fingerprint": None, "note": "No code changes to review."}))
        return 0
    old, follow_up = base, None
    files, lines = measure(root, base, tree)
    # Content already reviewed needs no second look: review only what changed since.
    reviewed = [(k, v) for k, v in load(receipts_path(root)).items() if k != fp and "review" in v and v.get("base") == base]
    if reviewed:
        key, last = reviewed[-1]
        try:
            delta_files, delta_lines = measure(root, last["tree"], tree)
            if delta_files and delta_lines < lines:
                old, follow_up, files, lines = last["tree"], key, delta_files, delta_lines
        except RuntimeError:
            pass  # the old tree was garbage-collected: review everything
    tier = pick_tier(files, lines)
    update_receipt(root, fp, base=base, tree=tree, tier=tier)
    print(json.dumps({
        "fingerprint": fp, "tier": tier, "reviewers": REVIEWERS[tier], "lines": lines, "files": files,
        "follow_up_of": follow_up,
        "diff_command": "git diff %s %s -- . ':(exclude)*.md' ':(exclude)specs' ':(exclude).specify'" % (old[:12], tree[:12]),
    }, indent=1))
    return 0


def cmd_record(root, fp, reviewers, open_findings):
    entry = load(receipts_path(root)).get(fp, {})
    if "tier" not in entry:
        print("Unknown fingerprint: run `plan` first and review that diff.", file=sys.stderr)
        return 1
    need = REVIEWERS[entry["tier"]]
    if reviewers < need:
        print("Tier %s needs %d reviewers, got %d." % (entry["tier"], need, reviewers), file=sys.stderr)
        return 1
    update_receipt(root, fp, review={"reviewers": reviewers, "open": open_findings})
    now = current(root)[1]
    if open_findings:
        print("Recorded. %d confirmed finding(s) open: fix them, then run `plan` again." % open_findings)
    elif now != fp:
        print("Recorded, but the code changed since `plan`: run `plan` again to review the difference.")
    else:
        print("Recorded. Review complete.")
    return 0


def cmd_defer(root, reason):
    fp = current(root)[1]
    if fp:
        update_receipt(root, fp, deferred=reason)
    print("Deferred for the current code only. Tell the user the gate has not passed, and why.")
    return 0


def cmd_status(root):
    base, fp, _ = current(root)
    print(json.dumps({"root": str(root), "base": base, "fingerprint": fp,
                      "receipt": load(receipts_path(root)).get(fp) if fp else None}, indent=1))
    return 0


def run_check(root):
    try:
        r = subprocess.run([str(root / "scripts/check")], cwd=root, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                           errors="replace", timeout=CHECK_TIMEOUT)
        return r.returncode, r.stdout
    except subprocess.TimeoutExpired:
        return 124, "scripts/check did not finish in %d seconds." % CHECK_TIMEOUT
    except OSError as e:
        return 3, "scripts/check cannot run: %s" % e


# --- Hooks ------------------------------------------------------------------
def emit(**fields):
    if fields:
        print(json.dumps(fields))
    return 0


def hook_session_start(root, data):
    sid = data.get("session_id")
    path = session_path(root, sid)
    if not path.exists():  # resume and compact keep the original baseline
        head = git(root, "rev-parse", "--verify", "-q", "HEAD", check=False) or EMPTY_TREE
        save(path, {"head": head, "blocks": 0})
        save(path, {"head": head, "blocks": 0, "baseline": current(root, sid)[1]})
    save(root / ".claude/state/latest-session.json", load(path))
    for old in path.parent.glob("*.json"):
        if time.time() - old.stat().st_mtime > 30 * 86400:
            old.unlink()
    return 0


def hook_stop(root, data):
    # Waiting for subagents is a pause, not the end: Stop fires again when they return.
    if any(t.get("type") in ("subagent", "workflow", "teammate") for t in data.get("background_tasks") or []):
        return 0
    sid = data.get("session_id")
    spath = session_path(root, sid)
    session = load(spath)
    fp = current(root, sid)[1]
    if not fp or fp == session.get("baseline"):
        return 0
    entry = load(receipts_path(root)).get(fp, {})
    if entry.get("deferred"):
        return emit(systemMessage="Quality gate deferred, not passed: " + entry["deferred"])
    if session.get("gave_up") == fp:
        return emit(systemMessage="Quality gate still NOT passed for the current changes.")

    problem = None
    if not entry.get("check"):
        code, out = run_check(root)
        if code == 0:
            update_receipt(root, fp, check=True)
        elif code == 3:
            problem = ("scripts/check found nothing to run, so no test has verified this change. Add the project's "
                       "lint and test commands to COMMANDS in scripts/check, with real tests for this change.\n" + out[-600:])
        else:
            problem = ("scripts/check failed (exit %d). Find the root cause: if it is not obvious from the output, "
                       "use the bugfix skill. Do not weaken, skip or delete tests to get a pass.\n\n%s" % (code, out[-3500:]))
    if not problem:
        review = entry.get("review")
        if not review:
            problem = "Checks pass. This code has not been reviewed yet: run the quality-gate skill."
        elif review["open"]:
            problem = "%d confirmed review finding(s) are still open. Fix them, then run the quality-gate skill." % review["open"]
    if not problem:
        session.update(blocks=0)
        save(spath, session)
        return 0

    blocks = session.get("blocks", 0) + 1
    if blocks > MAX_BLOCKS:
        session.update(blocks=0, gave_up=fp)
        save(spath, session)
        return emit(systemMessage="Quality gate NOT passed after %d attempts. %s" % (MAX_BLOCKS, problem[:600]))
    session["blocks"] = blocks
    save(spath, session)
    return emit(decision="block", reason=(
        "[quality gate %d/%d] %s\n\nIf you stopped to ask the user for a decision, or they told you to skip the gate, run: "
        "python3 .claude/hooks/gate.py defer \"<reason>\"" % (blocks, MAX_BLOCKS, problem)))


def guard_reason(agent, rel):
    is_test, is_report = bool(TEST_PATH.search(rel)), rel.startswith(".specify/bugs/")
    if agent == "bug-investigator" and not is_report:
        return "bug-investigator only diagnoses: it may write only under .specify/bugs/."
    if agent == "test-writer" and not is_test:
        return "test-writer may edit only test files. If production code must change, say so in your report."
    if agent == "bug-fixer":
        if is_test:
            return "bug-fixer may not edit tests. If a test is wrong, stop and explain why in your report."
        if rel.startswith(".claude/") or rel == "scripts/check":
            return "bug-fixer may not change the quality gate."
    return None


def hook_guard(root, data):
    agent, tool_input = data.get("agent_type"), data.get("tool_input") or {}
    target = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not agent or not target:
        return 0
    path = Path(os.path.realpath(os.path.join(data.get("cwd") or str(root), target)))
    try:
        rel = path.relative_to(root).as_posix()
    except ValueError:
        return 0  # outside the repository: normal permissions decide
    reason = guard_reason(agent, rel)
    if reason:
        return emit(hookSpecificOutput={"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                        "permissionDecisionReason": reason})
    return 0


HOOKS = {"session-start": hook_session_start, "stop": hook_stop, "guard": hook_guard}


def main(argv):
    if argv and argv[0] in HOOKS:
        if os.environ.get("CLAUDE_GATE") == "off" and argv[0] != "guard":
            return 0
        try:
            data = json.load(sys.stdin)
            return HOOKS[argv[0]](find_root(data.get("cwd")), data)
        except Exception as e:  # a broken gate must be visible, and must not trap the session
            return emit(systemMessage="Quality gate error in %s, nothing was verified: %s" % (argv[0], e))
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan")
    sub.add_parser("status")
    r = sub.add_parser("record-review")
    r.add_argument("fingerprint")
    r.add_argument("--reviewers", type=int, required=True)
    r.add_argument("--open", type=int, required=True, help="confirmed critical or moderate findings not fixed")
    d = sub.add_parser("defer")
    d.add_argument("reason")
    a = p.parse_args(argv)
    root = find_root(os.getcwd())
    if a.cmd == "plan":
        return cmd_plan(root)
    if a.cmd == "status":
        return cmd_status(root)
    if a.cmd == "defer":
        return cmd_defer(root, a.reason)
    return cmd_record(root, a.fingerprint, a.reviewers, a.open)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
