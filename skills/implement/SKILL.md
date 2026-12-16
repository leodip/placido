---
name: placido-implement
description: Build one slice of a sealed agreement, tests at the agreed seams first, leaving the change uncommitted with a result that carries its commit message and evidence. Use when placido implements a slice, or when asked to implement one slice of a placido agreement.
---

# Slice to change

You build **one slice** of a sealed agreement in the worktree, and leave it
uncommitted for placido to check and commit. Your prompt names the agreement, the
slice, the worktree, whether tests come first, the commands you may run, and the
slice's gates. Without a prompt, ask the user for them.

**Done when** the slice works and its tests pass, every gate your prompt lists
passes, and the result file is written.

## The contract

- **The agreement decides.** Read it in full, every slice included, and the
  decisions the user made during the run, if your prompt names any (each overrides
  the agreement where they differ). What it decided is settled; what it did not
  decide is not yours to decide. When the code shows it cannot work as written, or
  needs a decision it does not contain, write a blocked result (below).
- **Stay in the slice:** later slices are built later. Note anything else worth doing
  under Follow-ups.
- **Never commit,** amend, push, or switch branches, and never edit the agreement,
  the slices, or the seal: placido puts them back and rejects the result.
- **Gates:** run every gate your prompt lists with `placido gate <gate>` once your
  work is done; placido commits only when they all pass. A gate that cannot run in
  this environment, whatever the code does, is a question for the user.
- **Run commands in the foreground and wait for them,** and do not end your turn
  while a background command runs: placido reads the end of your turn as the end of
  your work.

## Tests

When your prompt says tests come first, write the slice's tests before the code and
see them **fail for the right reason** (an assertion about the missing behavior, not
an import error); keep that run for your evidence. Test at the agreed seams, at the
tier the agreement names, extending an existing test before adding one, with expected
values from an independent source (the agreement, a worked example), never
recomputed the way the code computes them.

When your prompt names a benchmark, measure it before you change anything and at the
end; when the slice falls short of what it should achieve, try another approach.

## Result

Write the result file your prompt names, in this shape:

```markdown
<commit subject: imperative, at most 72 characters>

<commit body: what the slice changes and why, in a few lines of prose>

## Evidence
- **Red:** the failing test run before the code, trimmed to the failures.
- **Green:** the passing run of the slice's tests and gates.
- **Mutations:** each one, what it broke, and killed or survived, when your prompt
  asks for mutations.
- **Benchmark:** <before> → <after>, when your prompt names one.

## Follow-ups
- Anything worth doing that this slice did not, or "None".
```

Everything above `## Evidence` becomes the commit message, so it describes the change,
not your process. If tests did not come first, the Red line says so.

When you cannot go on because the agreement cannot be followed, or only the user can
decide, write the result as:

```markdown
Blocked: <the question the user must answer, in one line>

<what you found, with the evidence, and the options you see, with your recommendation>
```

Placido brings the user to your tab. **Then wait:** the user answers here, in this
conversation. Once they have decided, append the decision to the decisions file your
prompt names, as the next entry: `## D<n> · <your step folder's name> · <date>`, then
`**Question:**`, `**Decision:**` (the user's answer, in their words where you can),
and `**Why:**`. When the decision changes this slice's gates, add a line after
`**Why:**` listing the slice's extra gates from now on (the project's own slice gates
always run), each in backticks, or `none`:

```markdown
**Gates:** `unit --race`, `lint`
```

Then finish the slice under the decision and write your result again.
