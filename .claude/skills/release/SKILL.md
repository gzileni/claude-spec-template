---
name: release
description: Prepare a new version of the project, with the changelog and every version number, and stop before commit, tag and push.
argument-hint: "Version, for example 1.4.0 (optional)"
disable-model-invocation: true
---
# Prepare a release

Requested version: $ARGUMENTS

A tag usually publishes something that cannot be taken back: a package, an image, a release page. So this skill prepares the files and stops. The user commits, tags and pushes, or asks for it in plain words afterwards.

## Check first, and stop if one fails

1. `git status --porcelain` prints nothing. Otherwise list the files and stop.
2. The changelog has at least one entry that is not in a released version. Otherwise there is nothing to release: say so and stop.
3. The branch is not the default one. Otherwise propose `chore/release-X.Y.Z` and wait for a yes.

## Steps

1. **Old version:** find where the project keeps it (a manifest, a `VERSION` line, the last heading of the changelog). If two places disagree, say so and stop.
2. **New version:** the one requested. If none was given, propose one from the unreleased entries, say why, and wait for a yes. With Semantic Versioning, before 1.0.0 a breaking change raises the minor number. `git tag -l "vX.Y.Z"` must print nothing.
3. **Changelog:** give the unreleased entries the heading of the new version with today's date, in the form the file already uses, and leave an empty place for the next ones. If the file has comparison links at the bottom, update them.
4. **Version numbers:** search the old version in the manifests, the README and the documentation (`grep -rnF "<old version>"`, leaving out the changelog and lockfiles that a tool writes). Read each line and change those that name the current version. Leave those that tell history, such as an upgrade note. Search again and explain every line left.
5. **Check:** run `scripts/check`.
6. **Show** `git diff` and the result of the check.

## Stop here

Do not commit, tag or push. Give the user the next commands, with the version filled in:

```bash
git commit -am "chore: release X.Y.Z"
```

Only after the pull request is merged, on the merge commit. This is the step that publishes:

```bash
git switch <default branch> && git pull --ff-only && git tag vX.Y.Z && git push origin vX.Y.Z
```

Report: the old and the new version, every file changed, the lines you left on purpose, the result of the check.
