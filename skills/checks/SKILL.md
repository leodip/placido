---
name: placido-checks
description: Fix the cause of failing checks on a finished placido change, such as the project's final or last gates or its CI on the pull request, and leave the fix uncommitted with a result that carries the commit message. Use when placido hands over failing check output.
---

# Failing checks to a fix

The change is built, and a check on the whole of it failed: the project's final
gates, its last gates, or its CI. Your prompt names what failed, where its output is,
the agreement and the decisions, the project notes, and which checks placido runs
after you. Find the cause, and fix it if it is the change's.

**Done when** the checks your prompt names pass locally, or you have said why they
cannot run here, and the result file is written; or nothing in the change causes the
failure, the worktree is as you found it, and the result says so.

## Rules

- **Fix what makes the check fail, and only that,** nothing the agreement did not
  decide.
- **Never make a check pass by weakening it:** no skipped or deleted tests, no
  loosened assertions, no lowered thresholds, no disabled lint rules, no changed CI
  configuration. If the check itself is wrong, ask (below).
- **Reproduce locally** with the project's commands where you can, and run a failing
  gate again after the fix with `placido gate <gate>`. A CI-only failure, such as
  another database, may not reproduce: reason from the output, and say so.
- **Never commit.** Placido runs the checks again and commits.
- **Run commands in the foreground and wait for them,** and do not end your turn while
  a background command runs: placido reads the end of your turn as the end of your
  work.

**A flaky test is yours to fix when you can show its cause,** even though the change
did not cause it (a random value that can collide, a timing or ordering assumption,
state left by another test): fix the cause the smallest way, never by weakening the
test, and say in the commit body that it was flaky and why.

When nothing in the change causes the failure and you cannot fix it here (a test the
base branch fails the same way, a flake whose cause you cannot find, an outage),
change nothing and write `No code changes` (below): placido runs the failed checks
once more, and if they still fail, the pull request says why. Do not ask the user
about it. When you can see what would fix the cause, add a `## Follow-up` section,
which placido drafts as an issue. When fixing the failure needs the user's decision,
write `Blocked: <the question, in one line>` followed by the evidence, and wait in
this tab; record their decision in the decisions file your prompt names, as the
implement skill shows, then go on.

## Write

The result file your prompt names. Its first line is a commit subject of at most 72
characters, and the lines after it up to `## Evidence` are the commit body:

```markdown
Fix <what failed>: <the gist>

<the cause, and what the fix changes>

## Evidence
- The failing output's key line, and the same check passing after the fix.
```

With nothing changed, the first line is `No code changes` instead, then why, in a
sentence or two the pull request can quote:

```markdown
No code changes

<what causes the failure, and why it is not this change's>

## Follow-up
<the issue's title, in one line>

<what to fix and where, with the files and lines: enough for someone who never saw
this run>

## Evidence
- The failing output's key line, and what places its cause outside the change, such
  as the same failure on the base branch.
```

Leave out `## Follow-up` when there is nothing to file.
