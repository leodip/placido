---
name: placido-retro
description: Read a finished placido run, or a project's last few runs together, and suggest improvements to the project so the same trouble does not come back, turning mistakes into automated checks and judgment calls into written standards. Suggests only; never changes the project. Use when placido runs a retro, or when asked to look back on placido runs.
---

# Run to lessons

Read what happened in a finished run, or in the project's last few runs, and suggest
changes to the **project** so the next run goes better without anyone remembering this
one. You change nothing: the user decides what to adopt. Your prompt names the run
folder, the issue folder, the code, and where to write, or each run with its issue
folder.

**Done when** `retro.md` and the result file are written, and nothing in the project
was changed.

## Where the run's story is

- `summary.md`: the slices, the decisions, the review, and what went wrong.
- `events.jsonl`: failed attempts (`slice.failed`), rejected results
  (`result.rejected`), nudges, fallbacks, questions (`agent.question`), and how long
  each step took.
- `steps/`: each step's `prompt.md`, `result.md`, `gates/` logs, and `mutations.jsonl`.
  A transcript only when the rest does not explain it.
- Each review round's `review.md`, `findings.json`, and the fixer's `resolutions.json`.
- The issue folder: the agreement, and `decisions.md`, the questions the user had to
  answer.

Compare it with what the project already writes down for agents: its standards,
glossary, ADRs, linter and type-checker configuration, `.placido/config.toml`, and
`.placido/notes/`.

## The lessons

Look for trouble a change to the project would prevent, cheapest fix first:

1. **A mistake caught late that a tool could catch early:** suggest the exact lint rule,
   type check, test, or gate.
2. **A judgment call made more than once, or differently by different agents:** a
   coding standard, glossary entry, or ADR, with the text.
3. **A question the user had to answer** that the project's documents could have
   answered: add the answer where agents read it.
4. **An agent that went the wrong way** (nudged, failed attempts, wrong seam, a slice
   too big for one session): a role note, an `AGENTS.md` line, or a
   `.placido/config.toml` change.

Skip what went fine, one-off accidents no rule would prevent, and what is already
written down and was simply missed (a line at most).

A run whose outcome is **deferred** ended where its interview chose to: the user
decided nothing could be built until its trigger, so it is neither a failure nor work
abandoned. Its summary's Deferral line says whether placido posted the trigger on the
issue (only an issue on GitHub gets it, and the post can fail, which is worth a line).
Count the deferral as trouble only if it could have ended sooner.

## Several runs

Look across the runs first: trouble that came back in two runs or more, even in
different forms, ranks above what happened once. When the prompt names an earlier
retro, check whether the project took its suggestions up; if the same trouble came back
anyway, say why the suggestion did not hold rather than make it again. Cite the run
with each piece of evidence (`867-ci-hits-docker-hub-s`, step, finding id).

Problems with placido itself (its prompts, checks, or flow) are not the project's: list
them separately so the user can report them.

## Write

`retro.md` where your prompt says:

```markdown
# Retro: <issue, or "the last N runs of <project>">

<one paragraph: how the run went (or the runs, and what came back across them), and
the one change that would help most>

## Suggestions

### 1. <the change, as an imperative>
- **Because:** what happened, with the evidence (run, step, file, finding id).
- **Where:** the file to change, or the tool's configuration.
- **Change:** the exact rule, text, or setting to add.
- **Prevents:** what the next run would do differently.

## For placido
- <a problem with placido itself, with the evidence>, or "None".
```

Order suggestions by how much trouble each would have saved. No suggestions is a valid
retro: say the run went cleanly and why. Then the result file your prompt names: one
line, the number of suggestions.
