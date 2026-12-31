# [PROJECT_NAME] Constitution

## Core Principles

### I. Tests prove behaviour (NON-NEGOTIABLE)

Every change in behaviour MUST come with a test that fails without it. Test tasks are mandatory in every `tasks.md` and come before the code they cover. A test MUST NOT be deleted, skipped or loosened to obtain a pass.

### II. Root cause before fix

A bug MUST be reproduced and its cause shown with evidence before code is changed to fix it. Its regression test MUST fail before the fix and pass after it. If a bug cannot be reproduced automatically, the report MUST say why and name the check that replaces the test.

### III. Independent verification

Whoever writes the code does not decide alone that it is right. Code MUST pass `scripts/check` and a review by several independent reviewers, whose findings are verified against the code. Confirmed critical and moderate findings MUST be fixed, or accepted by a person.

### IV. Simplicity

Choose the simplest design that satisfies the specification. A new dependency, service or abstraction MUST be justified in `plan.md` by a present need.

### V. Honest reporting

A result that was not observed MUST NOT be reported as obtained. Skipped steps, partial checks and open doubts are stated plainly.

### VI. Secure by default

Input from outside the process is untrusted until validated. Access is denied unless a check allows it. Secrets MUST NOT appear in code, tests, logs or commits. A plan for a feature that handles untrusted input, personal data, credentials, money or permissions MUST state in its Constitution Check the data handled, the trust boundaries and the abuse cases; each abuse case becomes a test task. A new dependency MUST be justified, as in principle IV, and audited.

## Quality Gates

- `scripts/check` is the single definition of "passing", the same for people, agents and CI.
- Each user story passes the gate before the next one starts.
- The gate refuses a change that adds a secret, and a change to sensitive files without a security review.

## Governance

This constitution prevails over other practices in the repository. An amendment needs a reason, a version change (MAJOR for a removed or redefined principle, MINOR for an addition, PATCH for a clarification) and a person's approval. Plans and reviews verify compliance.

**Version**: 1.1.0 | **Ratified**: 2026-12-28 | **Last Amended**: 2026-12-31
