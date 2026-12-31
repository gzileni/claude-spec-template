---
name: project-setup
description: Adapt this template to a new or existing project. Fills in CLAUDE.md, scripts/check, the review context and the constitution, then proves that the quality gate works.
argument-hint: "[what the project is, and its stack]"
disable-model-invocation: true
---
# Project setup

Project: $ARGUMENTS

1. Read the repository: manifests, lockfiles, CI, README. Take facts from the files. Ask the user, in one message, only for what the files cannot tell.
2. `CLAUDE.md`: replace every `[...]` placeholder and delete the lines that do not apply. Keep it under 120 lines. Write only what cannot be read from the code. Rules for a single area go in `.claude/rules/<area>.md` with `paths:`.
3. `scripts/check`: run it. If detection misses something or runs the wrong thing, fill in `COMMANDS`. If it prints `SKIPPED` for the dependency audit, tell the user which tool to install, or put the audit command of the project in `AUDIT_COMMANDS` (never in `COMMANDS`, which would replace the detected lint and tests). Set `AUDIT_DETECT=0` in `scripts/check` only when `AUDIT_COMMANDS` covers every stack of the project: it turns off all the detected audits. It must be able to fail: break a test on purpose, see it fail, and restore the test. If there are no tests yet, set up the framework with one real test.
4. `.claude/hooks/gate.py`: check that `TEST_PATH` matches this project's test files and `SENSITIVE` its risky areas. Run `python3 .claude/hooks/gate.py scan --all`: remove every real secret it finds (and tell the user to rotate it), mark false positives with `gate:allow-secret`, or list in `SCAN_EXCLUDE` the files that cannot hold a comment.
5. `.claude/rules/security.md`: add the rules of this project's domain (for example, which data is personal) and delete the ones that cannot apply.
6. `.claude/review-context.md`: write the conventions a reviewer could not guess and the exceptions the team accepts. Leave out generic advice.
7. `.claude/settings.json`: allow the project's own build and test commands. Add to `deny` the paths where this project keeps credentials.
8. `.specify/memory/constitution.md`: put in the project's name, and use `/speckit-constitution` if the user wants different principles.
9. Remove what belongs to the template and not to the project: `site/`, `README.it.md`, `docs/social-kit.md`, `.github/workflows/pages.yml` and `CHANGELOG.md`'s entries. Rewrite `README.md`, `CONTRIBUTING.md` and `SECURITY.md` for the project. `LICENSE` names the template's author: ask the user which licence and holder the project has, and keep the template's notice if its files stay. In `.github/dependabot.yml` add the project's package ecosystem.
10. Run `python3 -m unittest discover -s tests/template` to confirm that the gate still works, then report what you set and what is still missing. Do not commit unless asked.
