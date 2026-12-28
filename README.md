<div align="center">

[Italiano](README.it.md) · **English**

# claude-spec-template

**Whoever fixes the bug doesn't get to grade the fix.**

A repository template for [Claude Code](https://code.claude.com/docs) and [Spec Kit](https://github.com/github/spec-kit), with subagents dedicated to debugging, tests, fixes and review.

[![check](https://github.com/gzileni/claude-spec-template/actions/workflows/check.yml/badge.svg)](https://github.com/gzileni/claude-spec-template/actions/workflows/check.yml)
[![MIT licence](https://img.shields.io/badge/licence-MIT-black)](LICENSE)
[![Spec Kit 1.5.1](https://img.shields.io/badge/Spec%20Kit-1.5.1-00853f)](https://github.com/github/spec-kit)

[Site](https://gzileni.github.io/claude-spec-template/) · [Article](https://agentengineering.it/en/blog/chi-corregge-il-bug-claude-spec-template/) · [Use the template](https://github.com/gzileni/claude-spec-template/generate) · [Report a problem](https://github.com/gzileni/claude-spec-template/issues)

<a href="https://agentengineering.it/videos/claude-spec-template-en.mp4"><img src="site/video-play-en.jpg" alt="Watch the video: the path of a bug, from cause to red test, fix, checks, three reviewers in parallel, verification, done" width="820"></a>

[Watch the video](https://agentengineering.it/videos/claude-spec-template-en.mp4) (85 seconds, no audio)

</div>

## Contents

[The problem](#the-problem) · [The logic](#the-logic) · [Getting started](#getting-started) · [What starts by itself](#what-starts-by-itself) · [The subagents](#the-subagents) · [The path of a bug](#the-path-of-a-bug) · [The gate](#the-gate) · [The review](#the-review) · [Specifications](#specifications) · [Customising](#customising) · [Common problems](#common-problems) · [Limits](#limits) · [Structure](#structure)

## The problem

An agent that writes the fix, writes the test and then judges its own work tends to agree with itself. This template separates the roles, and gives a hook the part that must not depend on the model: running the tests.

Already tried on real projects.

## The logic

```mermaid
flowchart LR
  U([Your request]) --> C[CLAUDE.md<br/>chooses the path]
  C -- error --> B[bugfix<br/>cause, test, fix]
  C -- new feature --> S[Spec Kit<br/>specification, plan, code]
  C -- small change --> P[direct change]
  C -- question --> R([Answer])
  B & S & P --> G{Gate<br/>tests, then review}
  G -- something missing --> C
  G -- passes --> D([Done])
  G -. mistake that could happen again .-> M[(review-context.md)]
  M -.-> B & G
```

- **A sentence goes in**: `CLAUDE.md` routes the request.
- **Everyone in their place**: the procedures are in `.claude/skills/`, the roles and their limits in `.claude/agents/`.
- **One way out**: changed code goes through the gate, whichever path it took. `scripts/check` is the only definition of "passing".
- **A memory**: mistakes that could happen again end up in `.claude/review-context.md`, which the investigator and the reviewers read again.

## Getting started

You need `git`, `python3` 3.9 or later, the [GitHub CLI](https://cli.github.com) and Claude Code.

```bash
gh repo create my-project --template gzileni/claude-spec-template --private --clone
cd my-project
claude "/project-setup Orders API, FastAPI"
```

The first time you open it, accept the trust request for the folder, after reading `.claude/settings.json`. `/project-setup` fills in `CLAUDE.md`, configures `scripts/check`, removes this template's site and material, and verifies that the gate works.

**Existing project.** Copy `.claude/`, `.specify/`, `scripts/check`, `tests/template/` and `CLAUDE.md`. If you already have `CLAUDE.md` or `.claude/settings.json`, merge them by hand. Add `.claude/state/` to `.gitignore` and run `/project-setup`.

## What starts by itself

| You write | What starts |
|---|---|
| "Login returns 500 after a refresh" | `bugfix`: diagnosis, failing test, fix, verification, review |
| "Add a CSV export" | Spec Kit: specification, plan, tasks, then code with the tests written first |
| Any code change | The gate: `scripts/check`, then a review of that code |
| A question | An answer, with no flow |

The automation has two levels, with different guarantees:

1. **Instructions** (`CLAUDE.md`, descriptions of skills and agents). The model chooses the flow, so it can be wrong. You can always type `/bugfix` or `/quality-gate` yourself.
2. **Hooks** (`.claude/settings.json`). Claude Code runs them, whatever the model has decided.

## The subagents

| Agent | Task | May edit | Model |
|---|---|---|---|
| [`bug-investigator`](.claude/agents/bug-investigator.md) | Finds the cause and rules out hypotheses with evidence | `.specify/bugs/` | opus |
| [`test-writer`](.claude/agents/test-writer.md) | Writes the failing test, or covers a specification | Only tests | sonnet |
| [`bug-fixer`](.claude/agents/bug-fixer.md) | Applies the smallest fix | Everything except tests and gate | sonnet |
| [`test-runner`](.claude/agents/test-runner.md) | Runs the tests and summarises the failures | Nothing | haiku |
| [`code-reviewer`](.claude/agents/code-reviewer.md) | Reviews the diff without seeing the others | Nothing | various |
| [`review-aggregator`](.claude/agents/review-aggregator.md) | Checks every finding in the code | Nothing | opus |

A hook on Edit and Write enforces the limits of the first three. The others have no editing tools.

## The path of a bug

```mermaid
flowchart LR
  B([Report]) --> I[bug-investigator<br/>cause with evidence]
  I --> T[test-writer<br/>failing test]
  T -- "the test passes: wrong diagnosis" --> I
  T --> F[bug-fixer<br/>smallest fix]
  F -- "two failed attempts" --> I
  F --> V[test-runner<br/>scripts/check]
  V --> R1[opus reviewer] & R2[sonnet reviewer] & R3[haiku reviewer]
  R1 & R2 & R3 --> A[review-aggregator<br/>verifies in the code]
  A -- "confirmed defect" --> F
  A --> D([Done])
```

Every bug leaves three files in `.specify/bugs/<slug>/`: `assessment.md`, `fix.md` and `test.md`. If the mistake could happen again, a line goes into [`.claude/review-context.md`](.claude/review-context.md), which the investigator and the reviewers read every time.

For obvious errors, such as a typo or a missing import, there is a shortcut: a direct fix, then the gate.

## The gate

```mermaid
flowchart TD
  S([End of turn]) --> C{Code changed<br/>in this session?}
  C -- no --> OK([Closes])
  C -- yes --> K{Does scripts/check pass?}
  K -- no --> W[Claude receives the error and carries on]
  K -- yes --> R{Review recorded<br/>for this code?}
  R -- no --> Q[Claude runs quality-gate]
  R -- "yes, but with open defects" --> W
  R -- yes --> OK
  W & Q --> S
```

- **It does not trigger** for Markdown files and specifications, for changes that were already there when the session started, or while subagents are working.
- **The fingerprint** depends on the content of the files. A commit does not change it, an edit does.
- **No tests to run** does not count as success.
- **After 5 blocks** it gives up and warns you that the check has not passed.
- **If Claude has to ask you something** halfway through, it can defer the gate, and you see the reason.

```bash
python3 .claude/hooks/gate.py status   # where the current code stands
CLAUDE_GATE=off claude                 # one session without the gate
```

## The review

It follows GitHub's article [More agents, fewer blind spots](https://blog.github.com/ai-and-ml/github-copilot/more-agents-fewer-blind-spots-inside-github-copilot-code-review/): several independent reviewers, same prompt, different models. Then an aggregator that verifies the findings in the code, instead of counting votes.

| Tier | When | Reviewers |
|---|---|---|
| lite | up to 60 lines, nothing sensitive | opus, sonnet |
| balanced | over 60 lines, or sensitive files | opus, sonnet, haiku |
| max | over 800 lines, or over 200 with sensitive files | opus ×2, sonnet ×2, fable |

Sensitive paths are, for example, those about logins, secrets, payments, migrations and infrastructure. After a fix, only the difference is reviewed again.

**How it differs from the article.** GitHub combines models from different vendors, here they are all Claude and probably have more blind spots in common. The article only covers review: the flow of debugging, tests and fixes is a choice of this template. The thresholds are starting values, not measured.

## Specifications

[Spec Kit](https://github.com/github/spec-kit) 1.5.1 is included, with the `bug` extension:

`/speckit-specify` → `/speckit-clarify` → `/speckit-plan` → `/speckit-tasks` → `/speckit-analyze` → `/speckit-implement` → `/speckit-converge`

The [constitution](.specify/memory/constitution.md) starts with five principles: mandatory tests, cause before fix, independent verification, simplicity, honest reporting. In the original templates tests are optional, here they are not. To change it: `/speckit-constitution`.

To update Spec Kit, on a separate branch:

```bash
uvx --from git+https://github.com/github/spec-kit.git@<version> specify init --here --force --integration claude --script sh
```

Then check the diff, especially the constitution.

## Customising

| What | Where |
|---|---|
| Lint and test commands | `COMMANDS` in `scripts/check`. When empty it recognises Make, npm/pnpm/yarn, Python, .NET, Go and Rust |
| Thresholds, sensitive files, test paths | at the top of `.claude/hooks/gate.py` |
| Conventions, accepted exceptions, past mistakes | `.claude/review-context.md` |
| Rules for a single area | `.claude/rules/<area>.md` with `paths:` |
| An agent's model | `model:` in `.claude/agents/<name>.md`. For the reviewers, the table in `quality-gate` |
| Permissions | `.claude/settings.json` |

Keep `CLAUDE.md` short: the Claude Code documentation recommends fewer than 200 lines.

The repository also includes CI (`check.yml`), automatic assignment of issues and pull requests to the owner, Dependabot and the templates for issues and pull requests (in Italian).

## Common problems

**The gate does not start.** Check that you have accepted trust for the folder, that `python3` is in your `PATH` and that `/hooks` lists the hooks.

**"scripts/check found nothing to run".** No stack was recognised in the main folder: fill in `COMMANDS`.

**The tests are slow.** The run stops after 14 minutes (`CHECK_TIMEOUT`). Put a fast suite in `scripts/check`, and leave the full one to CI.

**It uses too many tokens.** Raise `LITE_LINES`, or use `CLAUDE_GATE=off` when you are experimenting.

**A reviewer insists on a deliberate choice.** Write it among the exceptions in `.claude/review-context.md`.

## Limits

- It has already been tried on real projects, but there are no published numbers on bugs found or time saved. The 23 tests cover the gate and the consistency of the files, not the behaviour of the agents.
- The hook verifies that a review was recorded for that code, with enough reviewers. It does not know whether it was done well.
- The editing limits do not apply to shell commands: they reduce mistakes, they are not a sandbox. See [SECURITY.md](SECURITY.md) (in Italian).
- For a real guarantee, make the `check` job required in the branch protection.

## Structure

```
CLAUDE.md                    rules and routing of the work
.claude/
  agents/                    the six subagents
  skills/                    bugfix, quality-gate, project-setup, speckit-*
  hooks/gate.py              the gate
  rules/testing.md           rules loaded only with test files
  review-context.md          conventions, exceptions, past mistakes
  settings.json              hooks and permissions
.specify/                    Spec Kit: constitution, templates, scripts, bugs/
.github/                     CI, assignment, templates, Dependabot
scripts/check                the only definition of "passing"
tests/template/              the gate's tests
site/, docs/social-kit.md    the site and the texts for sharing it
```

## Contributing and licence

Read [CONTRIBUTING.md](CONTRIBUTING.md) (in Italian). The template has an [MIT](LICENSE) licence. Spec Kit is by GitHub, MIT licence ([text](.specify/LICENSE-spec-kit)). The site's font is [Figtree](https://github.com/erikdkennedy/figtree), OFL licence.

Independent project, not affiliated with Anthropic or GitHub.
